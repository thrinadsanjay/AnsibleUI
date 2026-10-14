"""
Playbook Executor Module.
Handles safe execution of Ansible playbooks using subprocess.
"""

import asyncio
import json
import os
import shutil
import signal
import subprocess
import shlex
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Any, Set
from dataclasses import dataclass, field
from enum import Enum
from .logging_utils import (
    app_logger, error_logger,
    get_execution_log_path, get_execution_files_dir,
    write_status_entry, parse_play_recap, LOG_DIR,
)
from .redaction import REDACTED, make_output_scrubber, redact_command, redact_vars, redact_text
from .streaming import LineBuffer, STDOUT, STDERR, SYSTEM
from . import ansible_env

# Seconds between SIGTERM and SIGKILL when a run is cancelled
CANCEL_GRACE_SECONDS = 10
# Finished executions whose live buffers stay in memory for late viewers
MAX_FINISHED_STREAMS = 30
ACTIVE_REGISTRY_PATH = os.path.join(LOG_DIR, 'active_executions.json')


def _scrub_values(text: str, values: List[str]) -> str:
    """Mask *values* (also in their JSON-escaped form, as they appear in --extra-vars)."""
    for v in sorted({str(x) for x in values if x and len(str(x)) >= 4}, key=len, reverse=True):
        for form in (v, json.dumps(v)[1:-1]):
            text = text.replace(form, REDACTED)
    return text


class ExecutionStatus(str, Enum):
    """Execution status enumeration."""
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class ExecutionResult:
    """Represents the result of a playbook execution."""
    execution_id: str
    playbook_name: str
    status: ExecutionStatus
    started_at: datetime
    finished_at: Optional[datetime] = None
    stdout: str = ""
    stderr: str = ""
    return_code: Optional[int] = None
    hosts: List[str] = field(default_factory=list)
    extra_vars: Dict[str, Any] = field(default_factory=dict)
    # List of {name, original_path, size} dicts for files generated during the run
    generated_files: List[Dict] = field(default_factory=list)
    # Run-parameter fields — stored so callers can replay the exact same execution
    playbook_file: str = "main.yml"
    check_mode: bool = False
    verbose: int = 0
    use_master_inventory: bool = False
    group: Optional[str] = None
    tags: List[str] = field(default_factory=list)
    skip_tags: List[str] = field(default_factory=list)
    # Who started the run, what it targeted and why it ended early (if it did)
    user: Optional[str] = None
    inventory: str = ""
    log_file: str = ""
    termination_reason: Optional[str] = None   # "cancelled" | "timeout" | "server_restart"

    def to_dict(self) -> Dict:
        """Convert to dictionary for JSON serialization."""
        return {
            "execution_id": self.execution_id,
            "playbook_name": self.playbook_name,
            "status": self.status.value,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "return_code": self.return_code,
            "hosts": self.hosts,
            "extra_vars": redact_vars(self.extra_vars),
            "duration": self._calculate_duration(),
            "generated_files": self.generated_files,
            # run-replay fields
            "playbook_file": self.playbook_file,
            "check_mode": self.check_mode,
            "verbose": self.verbose,
            "use_master_inventory": self.use_master_inventory,
            "group": self.group,
            "tags": self.tags,
            "skip_tags": self.skip_tags,
            "user": self.user,
            "inventory": self.inventory,
            "termination_reason": self.termination_reason,
        }

    def _calculate_duration(self) -> Optional[float]:
        """Calculate execution duration in seconds."""
        if self.finished_at and self.started_at:
            return (self.finished_at - self.started_at).total_seconds()
        return None


# ---------------------------------------------------------------------------
# File-change detection helpers
# ---------------------------------------------------------------------------

# Extensions that belong to Ansible source / config — never collected
_SKIP_EXTS: frozenset = frozenset({
    '.yml', '.yaml', '.j2', '.py', '.sh', '.bash',
    '.cfg', '.ini', '.md', '.rst', '.gitignore',
})
# Filenames that belong to Ansible source / config — never collected
_SKIP_NAMES: frozenset = frozenset({
    'inventory', 'hosts', '.gitignore', '.gitkeep',
    'requirements.txt', 'readme.md', 'ansible.cfg',
})
# Maximum size of a single captured file (100 MB)
_MAX_FILE_BYTES: int = 100 * 1024 * 1024


def _snapshot_dir(directory: Path) -> Dict[str, tuple]:
    """
    Return ``{relative_path_str: (size, mtime)}`` for every file under *directory*.
    Hidden directories and ``.git`` are skipped.
    """
    snapshot: Dict[str, tuple] = {}
    try:
        for p in directory.rglob('*'):
            if not p.is_file():
                continue
            parts = p.parts
            if any(part.startswith('.') for part in parts[len(directory.parts):]):
                continue  # skip hidden paths
            try:
                st = p.stat()
                rel = str(p.relative_to(directory))
                snapshot[rel] = (st.st_size, st.st_mtime)
            except OSError:
                pass
    except Exception:
        pass
    return snapshot


def _collect_generated_files(
    playbook_dir: Path,
    snapshot_before: Dict[str, tuple],
    execution_id: str,
    playbook_name: str,
) -> List[Dict]:
    """
    Compare current state of *playbook_dir* against *snapshot_before*.
    New or changed non-source files are copied to the per-execution files directory.
    Returns a list of ``{"name", "original_path", "size"}`` dicts.
    """
    collected: List[Dict] = []
    files_dir: Optional[Path] = None

    try:
        for p in playbook_dir.rglob('*'):
            if not p.is_file():
                continue
            # Skip hidden paths
            parts = p.parts
            if any(part.startswith('.') for part in parts[len(playbook_dir.parts):]):
                continue

            rel = str(p.relative_to(playbook_dir))
            ext  = p.suffix.lower()
            name = p.name.lower()

            # Never collect source / config files
            if ext in _SKIP_EXTS:
                continue
            if name in _SKIP_NAMES:
                continue

            # Size guard
            try:
                size = p.stat().st_size
            except OSError:
                continue
            if size > _MAX_FILE_BYTES:
                continue

            # Determine if new or modified
            before_info = snapshot_before.get(rel)
            if before_info is not None:
                before_size, before_mtime = before_info
                try:
                    st = p.stat()
                    if st.st_mtime == before_mtime and st.st_size == before_size:
                        continue  # unchanged
                except OSError:
                    continue

            # Create the per-execution files directory on first match
            if files_dir is None:
                files_dir = Path(get_execution_files_dir(playbook_name, execution_id))
                files_dir.mkdir(parents=True, exist_ok=True)

            # Flatten relative path into a single filename (slashes → __)
            dest_name = rel.replace('/', '__').replace('\\', '__')
            dest = files_dir / dest_name
            try:
                shutil.copy2(str(p), str(dest))
                collected.append({
                    "name":          dest_name,
                    "original_path": rel,
                    "size":          size,
                })
            except Exception:
                pass

    except Exception as exc:
        error_logger.warning("File collection error for execution %s: %s", execution_id, exc)

    return collected


class PlaybookExecutor:
    """
    Executes Ansible playbooks safely using subprocess.
    
    Features:
    - Async execution support
    - Execution history tracking
    - Safe argument handling
    - Timeout support
    """
    
    def __init__(
        self,
        playbooks_dir: Path,
        inventory_path: Path,
        timeout: int = 300
    ):
        self.playbooks_dir = playbooks_dir
        self.inventory_path = inventory_path
        self.timeout = timeout
        self.executions: Dict[str, ExecutionResult] = {}
        self._running_processes: Dict[str, asyncio.subprocess.Process] = {}
        self.streams: Dict[str, LineBuffer] = {}
    
    def _build_command(
        self,
        playbook_path: Path,
        hosts: Optional[List[str]] = None,
        group: Optional[str] = None,
        extra_vars: Optional[Dict[str, Any]] = None,
        check_mode: bool = False,
        verbose: int = 0,
        inventory_override: Optional[Path] = None,
        tags: Optional[List[str]] = None,
        skip_tags: Optional[List[str]] = None,
        ssh_key_file: Optional[str] = None,
    ) -> List[str]:
        """Build the ansible-playbook command."""
        inventory_to_use = inventory_override if inventory_override else self.inventory_path

        cmd = [
            "ansible-playbook",
            "-i", str(inventory_to_use),
            str(playbook_path)
        ]
        app_logger.info(f"Building ansible-playbook command: {' '.join(cmd)}")

        if hosts:
            cmd.extend(["--limit", ",".join(hosts)])
        elif group:
            cmd.extend(["--limit", group])

        if extra_vars:
            # Strip internal markers before passing to ansible
            filtered_vars = {
                k: v for k, v in extra_vars.items()
                if v is not None and v != "" and not k.startswith("__")
            }
            if filtered_vars:
                cmd.extend(["--extra-vars", json.dumps(filtered_vars)])

        if check_mode:
            cmd.append("--check")

        if verbose > 0:
            cmd.append("-" + "v" * min(verbose, 4))

        if tags:
            cmd.extend(["--tags", ",".join(tags)])

        if skip_tags:
            cmd.extend(["--skip-tags", ",".join(skip_tags)])

        if ssh_key_file:
            cmd.extend(["--private-key", ssh_key_file])

        return cmd
    
    def get_stream(self, execution_id: str) -> Optional[LineBuffer]:
        """Live output buffer for an execution (None once evicted or never started here)."""
        return self.streams.get(execution_id)

    def _open_stream(self, execution_id: str) -> LineBuffer:
        buf = LineBuffer()
        self.streams[execution_id] = buf
        finished = [k for k, b in self.streams.items() if b.closed]
        for k in finished[: max(0, len(finished) - MAX_FINISHED_STREAMS)]:
            self.streams.pop(k, None)
        return buf

    async def execute(
        self,
        playbook_name: str,
        playbook_file: str = "main.yml",
        hosts: Optional[List[str]] = None,
        group: Optional[str] = None,
        extra_vars: Optional[Dict[str, Any]] = None,
        check_mode: bool = False,
        verbose: int = 0,
        use_master_inventory: bool = False,
        user: str = None,
        tags: Optional[List[str]] = None,
        skip_tags: Optional[List[str]] = None,
        execution_id: Optional[str] = None,
        inventory_file: Optional[str] = None,
        secret_files: Optional[Dict[str, str]] = None,
        secret_var_names: Optional[Set[str]] = None,
    ) -> ExecutionResult:
        """
        Execute an Ansible playbook asynchronously.

        ``secret_files`` (variable → content) are written to 0600 files in a
        private temp directory for the run; the variable receives the file path
        and the directory is removed afterwards. ``secret_var_names`` are always
        masked in history, status logs and output, whatever their names
        (see core/secret_refs.py).

        ``inventory_file`` (relative path) picks one of the inventory files
        discovered for the chosen source (playbook directory, or the master
        inventory directory when ``use_master_inventory``); see
        core/inventory_sources.py.

        Output is written to the per-execution log file and published line by
        line to ``self.streams[execution_id]`` for live viewers.

        Args:
            playbook_name: Name of the playbook directory
            playbook_file: Specific playbook file to run (default: main.yml)
            hosts: List of specific hosts to target
            group: Group name to target (alternative to hosts)
            extra_vars: Extra variables to pass to the playbook
            check_mode: Run in check/dry-run mode
            verbose: Verbosity level (0-4)
            use_master_inventory: If True, use master inventory; otherwise use playbook's local inventory if exists

        Returns:
            ExecutionResult with execution details
        """
        execution_id = execution_id or str(uuid.uuid4())[:8]
        secret_files = dict(secret_files or {})
        secret_var_names = set(secret_var_names or ()) - set(secret_files)

        def _masked(ev: Optional[Dict[str, Any]]) -> Dict[str, Any]:
            """extra_vars for history / logs: resolved secrets masked whatever their names."""
            ev = dict(ev or {})
            for name in secret_var_names:
                if ev.get(name) not in (None, ""):
                    ev[name] = REDACTED
            return redact_vars(ev)

        exec_start    = datetime.now()
        exec_log_path = _unique_log_path(get_execution_log_path(playbook_name, exec_start), execution_id)
        stream        = self._open_stream(execution_id)

        # ── Validate playbook path ────────────────────────────────────────────
        playbook_dir  = self.playbooks_dir / playbook_name
        playbook_path = playbook_dir / playbook_file

        early_error = None
        if not playbook_path.exists():
            early_error = f"Playbook file not found: {playbook_path}"
        elif inventory_file:
            from .inventory_sources import resolve as _resolve_inventory
            _chosen_inventory = _resolve_inventory(
                playbook_dir, self.inventory_path, "master" if use_master_inventory else "playbook", inventory_file)
            if _chosen_inventory is None:
                early_error = f"Inventory file not available for this playbook: {inventory_file}"

        if early_error:
            result = ExecutionResult(
                execution_id=execution_id,
                playbook_name=playbook_name,
                status=ExecutionStatus.FAILED,
                started_at=exec_start,
                finished_at=datetime.now(),
                stderr=early_error,
                return_code=-1,
                hosts=hosts or [],
                extra_vars={**(extra_vars or {}), **{n: REDACTED for n in secret_var_names if (extra_vars or {}).get(n) not in (None, '')}},
                user=user,
                log_file=exec_log_path,
            )
            self.executions[execution_id] = result
            msg = early_error
            error_logger.error(msg)
            with open(exec_log_path, 'w', encoding='utf-8') as lf:
                lf.write(f"[{exec_start.isoformat()}] ERROR: {msg}\n")
            write_status_entry({
                "execution_id": execution_id,
                "playbook":     playbook_name,
                "user":         user,
                "started_at":   exec_start.isoformat(),
                "finished_at":  result.finished_at.isoformat(),
                "status":       result.status.value,
                "return_code":  result.return_code,
                "duration":     0,
                "hosts":        hosts or [],
                "extra_vars":   _masked(extra_vars),
                "recap":        {},
                "log_file":     exec_log_path,
            })
            stream.append(STDERR, f"ERROR: {msg}\n")
            stream.close(_final_summary(result, {}))
            return result

        # ── Determine inventory ───────────────────────────────────────────────
        inventory_override = None
        if inventory_file:
            inventory_override = _chosen_inventory      # validated above
        if inventory_override is None and not use_master_inventory:
            for inv_candidate in [
                playbook_dir / "inventory.ini",
                playbook_dir / "inventory.yml",
                playbook_dir / "inventory.yaml",
                playbook_dir / "hosts",
                playbook_dir / "inventory",
            ]:
                if inv_candidate.exists():
                    inventory_override = inv_candidate
                    break

        # ── SSH private key injection ─────────────────────────────────────────
        # If the caller passed __ssh_private_key_content, write it to a temp
        # file (chmod 600), pass --private-key to ansible, and clean up after.
        _ssh_key_tmp: Optional[str] = None
        ssh_key_content = (extra_vars or {}).get("__ssh_private_key_content")
        if ssh_key_content:
            import tempfile, stat as _stat
            fd, _ssh_key_tmp = tempfile.mkstemp(prefix="ansible_key_", suffix=".pem")
            try:
                os.write(fd, ssh_key_content.encode("utf-8"))
            finally:
                os.close(fd)
            os.chmod(_ssh_key_tmp, _stat.S_IRUSR | _stat.S_IWUSR)   # 0600
            app_logger.info("SSH private key written to temp file for execution %s", execution_id)

        # ── Key / secret files requested by the run form (core/secret_refs.py) ──
        _secret_dir: Optional[str] = None
        _resolved_secrets: List[str] = [str((extra_vars or {}).get(n)) for n in secret_var_names
                                        if (extra_vars or {}).get(n) not in (None, "")]
        if secret_files:
            import tempfile
            _secret_dir = tempfile.mkdtemp(prefix="ansibleui_secrets_")        # 0700
            extra_vars = dict(extra_vars or {})
            for var, content in secret_files.items():
                fpath = os.path.join(_secret_dir, var)
                fd = os.open(fpath, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                try:
                    os.write(fd, content.encode("utf-8"))
                finally:
                    os.close(fd)
                extra_vars[var] = fpath
                if "PRIVATE KEY" in content or var in (secret_var_names | set(secret_files)):
                    _resolved_secrets.append(content)

        # ── Build command ─────────────────────────────────────────────────────
        cmd = self._build_command(
            playbook_path=playbook_path,
            hosts=hosts,
            group=group,
            extra_vars=extra_vars,
            check_mode=check_mode,
            verbose=verbose,
            inventory_override=inventory_override,
            tags=tags,
            skip_tags=skip_tags,
            ssh_key_file=_ssh_key_tmp,
        )

        # ── Create execution result placeholder ───────────────────────────────
        result = ExecutionResult(
            execution_id=execution_id,
            playbook_name=playbook_name,
            status=ExecutionStatus.RUNNING,
            started_at=exec_start,
            hosts=hosts or ([group] if group else []),
            extra_vars={**(extra_vars or {}), **{n: REDACTED for n in secret_var_names if (extra_vars or {}).get(n) not in (None, '')}},
            # Store run params for replay
            playbook_file=playbook_file,
            check_mode=check_mode,
            verbose=verbose,
            use_master_inventory=use_master_inventory,
            group=group,
            tags=tags or [],
            skip_tags=skip_tags or [],
            user=user,
            inventory=str(inventory_override or self.inventory_path),
            log_file=exec_log_path,
        )
        self.executions[execution_id] = result
        _register_active(result)

        # ── Snapshot the playbook directory BEFORE execution ──────────────────
        # Used to detect files generated by the playbook.
        _before_snapshot = _snapshot_dir(playbook_dir)

        header_msg = (
            f"[{exec_start.isoformat()}] START  playbook={playbook_name}"
            f"  user={user}  id={execution_id}\n"
            f"Command: {_scrub_values(' '.join(redact_command(cmd)), _resolved_secrets)}\n"
            f"{'=' * 72}\n"
        )
        app_logger.info(
            f"Executing playbook: {playbook_name} by user: {user} | id: {execution_id}"
        )

        scrub = make_output_scrubber({**(extra_vars or {}), "__resolved_secrets": _resolved_secrets})
        process = None
        try:
            with open(exec_log_path, 'w', encoding='utf-8') as lf:
                lf.write(header_msg)

            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(playbook_dir),
                env=ansible_env.build_ansible_env(playbook_dir),
                start_new_session=True,   # own process group so cancel reaches every child
                limit=4 * 1024 * 1024,    # tolerate very long lines (-vvv JSON results)
            )
            self._running_processes[execution_id] = process
            _register_active(result, pid=process.pid)

            try:
                with open(exec_log_path, 'a', encoding='utf-8') as lf:
                    async def _consume_stream(reader, target_attr: str, stream_id: str, header: str = ""):
                        first_chunk = True
                        while True:
                            chunk = await reader.readline()
                            if not chunk:
                                break
                            text = scrub(chunk.decode("utf-8", errors="replace"))
                            current = getattr(result, target_attr)
                            setattr(result, target_attr, current + text)
                            stream.append(stream_id, text)
                            if header and first_chunk:
                                lf.write(header)
                                first_chunk = False
                            lf.write(text)
                            lf.flush()

                    await asyncio.wait_for(
                        asyncio.gather(
                            _consume_stream(process.stdout, "stdout", STDOUT),
                            _consume_stream(process.stderr, "stderr", STDERR, f"\n{'-' * 72}\nSTDERR\n{'-' * 72}\n"),
                            process.wait(),
                        ),
                        timeout=self.timeout,
                    )
                result.return_code = process.returncode

                if result.status == ExecutionStatus.CANCELLED:
                    result.stderr += "\n\n*** Execution cancelled by user ***"
                    stream.append(SYSTEM, "\n*** Execution cancelled by user ***\n")
                else:
                    result.status = (
                        ExecutionStatus.SUCCESS if process.returncode == 0
                        else ExecutionStatus.FAILED
                    )

            except asyncio.TimeoutError:
                _signal_group(process, signal.SIGKILL)
                await process.wait()
                result.status     = ExecutionStatus.FAILED
                result.termination_reason = "timeout"
                result.stderr     = f"Execution timed out after {self.timeout} seconds"
                result.return_code = -1
                stream.append(SYSTEM, f"\n[TIMEOUT] Execution exceeded the {self.timeout}s limit and was terminated\n")
                error_logger.error(
                    f"Timeout executing {playbook_name} (user={user}, id={execution_id})"
                )
                with open(exec_log_path, 'a', encoding='utf-8') as lf:
                    lf.write(f"\n[TIMEOUT] Exceeded {self.timeout}s limit\n")

        except asyncio.CancelledError:
            # The server is shutting down: stop the run instead of orphaning it, and
            # record it as terminated (CancelledError is not an Exception subclass).
            if process is not None and process.returncode is None:
                _signal_group(process, signal.SIGTERM)
            result.status     = ExecutionStatus.FAILED
            result.termination_reason = "server_restart"
            result.return_code = -1
            stream.append(SYSTEM, "\n[TERMINATED] The server is shutting down; the run was stopped\n")
            with open(exec_log_path, 'a', encoding='utf-8') as lf:
                lf.write("\n[TERMINATED] server shutdown\n")
            raise

        except Exception as exc:
            result.status     = ExecutionStatus.FAILED
            result.stderr     = f"Execution error: {exc}"
            result.return_code = -1
            stream.append(SYSTEM, f"\n[ERROR] Execution error: {exc}\n")
            error_logger.error(
                f"Execution error for {playbook_name} (user={user}, id={execution_id}): {exc}"
            )
            with open(exec_log_path, 'a', encoding='utf-8') as lf:
                lf.write(f"\n[EXCEPTION] {exc}\n")

        finally:
            result.finished_at = datetime.now()
            if execution_id in self._running_processes:
                del self._running_processes[execution_id]

            # ── Clean up secret temp files ────────────────────────────────────
            if _secret_dir:
                shutil.rmtree(_secret_dir, ignore_errors=True)

            # ── Clean up SSH temp key file ────────────────────────────────────
            if _ssh_key_tmp:
                try:
                    Path(_ssh_key_tmp).unlink(missing_ok=True)
                    app_logger.info("SSH temp key file deleted for execution %s", execution_id)
                except Exception as _kex:
                    error_logger.warning("Could not delete SSH temp key: %s", _kex)

            duration = (result.finished_at - exec_start).total_seconds()
            recap    = parse_play_recap(result.stdout)

            # ── Collect files generated by the playbook ───────────────────────
            result.generated_files = _collect_generated_files(
                playbook_dir, _before_snapshot, execution_id, playbook_name
            )

            # Append summary footer to per-execution log
            with open(exec_log_path, 'a', encoding='utf-8') as lf:
                lf.write(
                    f"\n{'=' * 72}\n"
                    f"[{result.finished_at.isoformat()}] END  "
                    f"status={result.status.value}  rc={result.return_code}  "
                    f"duration={duration:.1f}s\n"
                    f"RECAP totals: {recap.get('_totals', {})}\n"
                )
                if result.generated_files:
                    lf.write(
                        f"Generated files ({len(result.generated_files)}): "
                        + ", ".join(f["original_path"] for f in result.generated_files)
                        + "\n"
                    )

            # Write one JSON line to playbook_status.log
            write_status_entry({
                "execution_id": execution_id,
                "playbook":     playbook_name,
                "user":         user,
                "started_at":   exec_start.isoformat(),
                "finished_at":  result.finished_at.isoformat(),
                "status":       result.status.value,
                "return_code":  result.return_code,
                "duration":     round(duration, 2),
                "hosts":        result.hosts,
                "extra_vars":   _masked(extra_vars),
                "tags":         tags or [],
                "skip_tags":    skip_tags or [],
                "recap":        recap,
                "log_file":     exec_log_path,
                "generated_files": result.generated_files,
                "termination_reason": result.termination_reason,
                # run-replay fields
                "playbook_file":        playbook_file,
                "check_mode":           check_mode,
                "verbose":              verbose,
                "use_master_inventory": use_master_inventory,
                "group":                group,
            })
            _unregister_active(execution_id)
            stream.close(_final_summary(result, recap))

            app_logger.info(
                f"Finished {playbook_name} (user={user}, id={execution_id}): "
                f"status={result.status.value}  rc={result.return_code}  {duration:.1f}s"
                + (f"  files={len(result.generated_files)}" if result.generated_files else "")
            )

        return result

    def cancel_execution(self, execution_id: str) -> bool:
        """
        Cancel a running execution.

        Sends SIGTERM to the whole ansible-playbook process group (forks,
        ssh connections, module processes) and escalates to SIGKILL after
        ``CANCEL_GRACE_SECONDS``.

        Args:
            execution_id: ID of the execution to cancel

        Returns:
            True if cancellation was successful, False otherwise
        """
        if execution_id not in self._running_processes:
            return False

        process = self._running_processes[execution_id]

        # Update status
        if execution_id in self.executions:
            self.executions[execution_id].status = ExecutionStatus.CANCELLED
            self.executions[execution_id].termination_reason = "cancelled"
        stream = self.streams.get(execution_id)
        if stream and not stream.closed:
            stream.append(SYSTEM, "\n[CANCEL] Cancellation requested — stopping ansible-playbook...\n")

        if not _signal_group(process, signal.SIGTERM):
            return False

        async def _escalate():
            await asyncio.sleep(CANCEL_GRACE_SECONDS)
            if process.returncode is None:
                _signal_group(process, signal.SIGKILL)

        try:
            asyncio.get_running_loop().create_task(_escalate())
        except RuntimeError:
            pass
        return True

    def get_running_executions(self) -> List[str]:
        """Get list of currently running execution IDs."""
        return list(self._running_processes.keys())

    def execute_sync(
        self,
        playbook_name: str,
        playbook_file: str = "main.yml",
        hosts: Optional[List[str]] = None,
        group: Optional[str] = None,
        extra_vars: Optional[Dict[str, Any]] = None,
        check_mode: bool = False,
        verbose: int = 0
    ) -> ExecutionResult:
        """
        Execute an Ansible playbook synchronously.
        
        This is a blocking operation - use execute() for async execution.
        """
        execution_id = str(uuid.uuid4())[:8]
        
        # Validate playbook path
        playbook_dir = self.playbooks_dir / playbook_name
        playbook_path = playbook_dir / playbook_file
        
        if not playbook_path.exists():
            result = ExecutionResult(
                execution_id=execution_id,
                playbook_name=playbook_name,
                status=ExecutionStatus.FAILED,
                started_at=datetime.now(),
                finished_at=datetime.now(),
                stderr=f"Playbook file not found: {playbook_path}",
                return_code=-1,
                hosts=hosts or [],
                extra_vars=extra_vars or {}
            )
            self.executions[execution_id] = result
            return result
        
        # Build command
        cmd = self._build_command(
            playbook_path=playbook_path,
            hosts=hosts,
            group=group,
            extra_vars=extra_vars,
            check_mode=check_mode,
            verbose=verbose
        )
        
        # Create execution result
        result = ExecutionResult(
            execution_id=execution_id,
            playbook_name=playbook_name,
            status=ExecutionStatus.RUNNING,
            started_at=datetime.now(),
            hosts=hosts or ([group] if group else []),
            extra_vars=extra_vars or {}
        )
        self.executions[execution_id] = result
        
        try:
            process = subprocess.run(
                cmd,
                capture_output=True,
                timeout=self.timeout,
                cwd=str(playbook_dir)
            )
            
            result.stdout = process.stdout.decode("utf-8", errors="replace")
            result.stderr = process.stderr.decode("utf-8", errors="replace")
            result.return_code = process.returncode
            result.status = (
                ExecutionStatus.SUCCESS if process.returncode == 0 
                else ExecutionStatus.FAILED
            )
            
        except subprocess.TimeoutExpired:
            result.status = ExecutionStatus.FAILED
            result.stderr = f"Execution timed out after {self.timeout} seconds"
            result.return_code = -1
            
        except Exception as e:
            result.status = ExecutionStatus.FAILED
            result.stderr = f"Execution error: {str(e)}"
            result.return_code = -1
        
        finally:
            result.finished_at = datetime.now()
        
        return result
    
    def get_execution(self, execution_id: str) -> Optional[ExecutionResult]:
        """Get execution result by ID."""
        return self.executions.get(execution_id)
    
    def get_execution_history(self, limit: int = 50) -> List[Dict]:
        """Get recent execution history."""
        sorted_executions = sorted(
            self.executions.values(),
            key=lambda x: x.started_at,
            reverse=True
        )[:limit]
        
        return [ex.to_dict() for ex in sorted_executions]
    
    def clear_history(self) -> None:
        """Clear execution history."""
        self.executions.clear()


# ---------------------------------------------------------------------------
# Execution lifecycle helpers
# ---------------------------------------------------------------------------

def _unique_log_path(path: str, execution_id: str) -> str:
    """Two runs of one playbook within the same second must not share a log file."""
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    return f"{root}_{execution_id}{ext}"


def _signal_group(process, sig) -> bool:
    """Signal the process group of *process*; fall back to the process itself."""
    try:
        os.killpg(os.getpgid(process.pid), sig)
        return True
    except (ProcessLookupError, PermissionError, OSError):
        try:
            process.send_signal(sig)
            return True
        except ProcessLookupError:
            return False


def _final_summary(result: "ExecutionResult", recap: Dict) -> Dict[str, Any]:
    return {
        "execution_id": result.execution_id,
        "status": result.status.value,
        "return_code": result.return_code,
        "duration": result._calculate_duration(),
        "finished_at": result.finished_at.isoformat() if result.finished_at else None,
        "termination_reason": result.termination_reason,
        "recap": recap,
        "generated_files": result.generated_files,
    }


def _read_active_registry() -> Dict[str, Dict]:
    try:
        with open(ACTIVE_REGISTRY_PATH, 'r', encoding='utf-8') as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_active_registry(data: Dict[str, Dict]) -> None:
    tmp = ACTIVE_REGISTRY_PATH + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(data, fh)
        os.replace(tmp, ACTIVE_REGISTRY_PATH)
    except OSError as exc:
        error_logger.warning("Could not update active execution registry: %s", exc)


def _register_active(result: "ExecutionResult", pid: Optional[int] = None) -> None:
    data = _read_active_registry()
    data[result.execution_id] = {
        "playbook": result.playbook_name,
        "user": result.user,
        "started_at": result.started_at.isoformat(),
        "log_file": result.log_file,
        "hosts": result.hosts,
        "playbook_file": result.playbook_file,
        "pid": pid,
    }
    _write_active_registry(data)


def _unregister_active(execution_id: str) -> None:
    data = _read_active_registry()
    if data.pop(execution_id, None) is not None:
        _write_active_registry(data)


def recover_interrupted_executions() -> int:
    """
    Called at startup: runs that were active when the server stopped can no
    longer be followed. Record them as terminated so history stays consistent.
    """
    data = _read_active_registry()
    if not data:
        return 0
    now = datetime.now()
    for execution_id, info in data.items():
        try:
            started = datetime.fromisoformat(info.get("started_at"))
        except (TypeError, ValueError):
            started = now
        log_file = info.get("log_file") or ""
        if log_file and os.path.isfile(log_file):
            try:
                with open(log_file, 'a', encoding='utf-8') as lf:
                    lf.write(f"\n[{now.isoformat()}] TERMINATED  the server restarted while this run was active\n")
            except OSError:
                pass
        write_status_entry({
            "execution_id": execution_id,
            "playbook": info.get("playbook"),
            "user": info.get("user"),
            "started_at": started.isoformat(),
            "finished_at": now.isoformat(),
            "status": ExecutionStatus.FAILED.value,
            "return_code": -1,
            "duration": round((now - started).total_seconds(), 2),
            "hosts": info.get("hosts") or [],
            "extra_vars": {},
            "recap": {},
            "log_file": log_file,
            "termination_reason": "server_restart",
            "playbook_file": info.get("playbook_file", "main.yml"),
        })
    _write_active_registry({})
    app_logger.warning("Marked %d interrupted execution(s) as terminated after restart", len(data))
    return len(data)
