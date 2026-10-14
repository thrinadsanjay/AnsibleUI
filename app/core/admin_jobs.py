"""
Background jobs for environment administration (pip, ansible-galaxy).

* Commands are always argv lists executed without a shell.
* One job per *kind* runs at a time (a second request gets a ``JobBusy``
  error instead of racing the first one inside the same site-packages or
  collections directory).
* Output is streamed line by line into a ``LineBuffer`` so the UI can follow
  it live over SSE; finished jobs are appended to a JSON-lines history file in
  the persistent data directory so results survive a restart.
"""

import asyncio
import json
import os
import signal
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

from .logging_utils import app_logger, error_logger
from .streaming import STDOUT, SYSTEM, LineBuffer

JOB_HISTORY_TAIL_LINES = 200
MAX_JOBS_IN_MEMORY = 50


class JobBusy(RuntimeError):
    """Another job of the same kind is already running."""


@dataclass
class AdminJob:
    id: str
    kind: str                  # "pip" | "galaxy"
    action: str                # e.g. "install", "uninstall", "upgrade"
    target: str                # human readable target, e.g. "oci==2.160.0"
    user: str
    command: List[str]         # argv actually executed (never contains secrets)
    status: str = "queued"     # queued | running | success | failed | cancelled | timeout
    created_at: datetime = field(default_factory=datetime.now)
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    return_code: Optional[int] = None
    error: str = ""
    buffer: LineBuffer = field(default_factory=lambda: LineBuffer(max_items=5000, max_bytes=2 * 1024 * 1024))
    _process: Any = None

    @property
    def active(self) -> bool:
        return self.status in ("queued", "running")

    def to_dict(self, include_output: bool = False) -> Dict[str, Any]:
        data = {
            "id": self.id,
            "kind": self.kind,
            "action": self.action,
            "target": self.target,
            "user": self.user,
            "command": self.command,
            "status": self.status,
            "created_at": self.created_at.isoformat(),
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "duration": (
                round((self.finished_at - self.started_at).total_seconds(), 2)
                if self.finished_at and self.started_at else None
            ),
            "return_code": self.return_code,
            "error": self.error,
        }
        if include_output:
            data["output"] = self.buffer.text()
        return data


class AdminJobManager:
    def __init__(self, history_file: Path):
        self.history_file = Path(history_file)
        self.jobs: Dict[str, AdminJob] = {}
        self._running_kind: Dict[str, str] = {}   # kind -> job id
        self._tasks: Dict[str, asyncio.Task] = {}
        self._history_loaded = False

    # ── Queries ───────────────────────────────────────────────────────────────

    def get(self, job_id: str) -> Optional[AdminJob]:
        self._load_history()
        return self.jobs.get(job_id)

    def list(self, kind: Optional[str] = None, limit: int = 20) -> List[AdminJob]:
        self._load_history()
        jobs = [j for j in self.jobs.values() if kind is None or j.kind == kind]
        jobs.sort(key=lambda j: j.created_at, reverse=True)
        return jobs[:limit]

    def running(self, kind: str) -> Optional[AdminJob]:
        job_id = self._running_kind.get(kind)
        return self.jobs.get(job_id) if job_id else None

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def start(
        self,
        kind: str,
        action: str,
        target: str,
        command: List[str],
        user: str,
        timeout: int,
        env: Optional[Dict[str, str]] = None,
        cwd: Optional[str] = None,
        on_finish: Optional[Callable[[AdminJob], Awaitable[None]]] = None,
    ) -> AdminJob:
        """Register and launch a job. Raises ``JobBusy`` if one of this kind is active."""
        current = self.running(kind)
        if current and current.active:
            raise JobBusy(f"Another {kind} operation is in progress ({current.action} {current.target})")
        if not command or not all(isinstance(a, str) for a in command):
            raise ValueError("command must be a non-empty argv list")

        job = AdminJob(
            id=uuid.uuid4().hex[:12], kind=kind, action=action, target=target,
            user=user, command=list(command),
        )
        self.jobs[job.id] = job
        self._running_kind[kind] = job.id
        self._prune()
        self._tasks[job.id] = asyncio.create_task(self._run(job, timeout, env, cwd, on_finish))
        app_logger.info("Admin job %s started by %s: %s %s %s", job.id, user, kind, action, target)
        return job

    def cancel(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if not job or not job.active or job._process is None:
            return False
        job.status = "cancelled"
        _kill_group(job._process, signal.SIGTERM)
        return True

    async def _run(self, job, timeout, env, cwd, on_finish) -> None:
        buf = job.buffer
        job.status = "running"
        job.started_at = datetime.now()
        buf.append(SYSTEM, "$ " + " ".join(job.command) + "\n")
        interrupted = False
        try:
            proc = await asyncio.create_subprocess_exec(
                *job.command,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,   # keep pip/galaxy messages in order
                env=env,
                cwd=cwd,
                start_new_session=True,              # own process group → clean cancel
                limit=1024 * 1024,
            )
            job._process = proc

            async def _pump():
                while True:
                    line = await proc.stdout.readline()
                    if not line:
                        break
                    buf.append(STDOUT, line.decode("utf-8", "replace"))
                await proc.wait()

            try:
                await asyncio.wait_for(_pump(), timeout=timeout)
            except asyncio.TimeoutError:
                job.status = "timeout"
                job.error = f"Timed out after {timeout}s"
                _kill_group(proc, signal.SIGKILL)
                await proc.wait()
            job.return_code = proc.returncode
            if job.status == "running":
                job.status = "success" if proc.returncode == 0 else "failed"
                if proc.returncode != 0:
                    job.error = f"Command exited with code {proc.returncode}"
        except asyncio.CancelledError:
            # Server shutdown: stop pip/galaxy rather than leave it running unmanaged.
            interrupted = True
            if job._process is not None and job._process.returncode is None:
                _kill_group(job._process, signal.SIGTERM)
            job.status, job.error = "failed", "Interrupted by server shutdown"
            raise
        except FileNotFoundError as exc:
            job.status, job.error = "failed", f"Executable not found: {exc.filename}"
        except PermissionError as exc:
            job.status, job.error = "failed", f"Permission denied: {exc}"
        except Exception as exc:  # pragma: no cover - defensive
            job.status, job.error = "failed", f"{type(exc).__name__}: {exc}"
            error_logger.error("Admin job %s crashed: %s", job.id, exc)
        finally:
            job.finished_at = datetime.now()
            job._process = None
            if on_finish and not interrupted:
                try:
                    await on_finish(job)
                except Exception as exc:  # pragma: no cover - defensive
                    error_logger.error("Admin job %s on_finish failed: %s", job.id, exc)
            if job.error:
                buf.append(SYSTEM, f"\n[{job.status.upper()}] {job.error}\n")
            else:
                buf.append(SYSTEM, f"\n[{job.status.upper()}] completed in {job.to_dict()['duration']}s\n")
            buf.close(job.to_dict())
            if self._running_kind.get(job.kind) == job.id:
                self._running_kind.pop(job.kind, None)
            self._tasks.pop(job.id, None)
            self._persist(job)
            app_logger.info("Admin job %s finished: %s rc=%s", job.id, job.status, job.return_code)

    # ── Persistence ───────────────────────────────────────────────────────────

    def _persist(self, job: AdminJob) -> None:
        record = job.to_dict()
        record["output_tail"] = job.buffer.text().splitlines(keepends=True)[-JOB_HISTORY_TAIL_LINES:]
        try:
            self.history_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self.history_file, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, default=str) + "\n")
        except OSError as exc:
            error_logger.error("Could not persist admin job %s: %s", job.id, exc)

    def _load_history(self) -> None:
        if self._history_loaded:
            return
        self._history_loaded = True
        if not self.history_file.is_file():
            return
        try:
            with open(self.history_file, "r", encoding="utf-8") as fh:
                rows = fh.readlines()[-MAX_JOBS_IN_MEMORY:]
        except OSError:
            return
        for raw in rows:
            try:
                rec = json.loads(raw)
                if rec.get("id") in self.jobs:
                    continue
                job = AdminJob(
                    id=rec["id"], kind=rec["kind"], action=rec["action"], target=rec["target"],
                    user=rec.get("user", ""), command=rec.get("command", []),
                    status=rec.get("status", "failed"),
                    created_at=datetime.fromisoformat(rec["created_at"]),
                    started_at=datetime.fromisoformat(rec["started_at"]) if rec.get("started_at") else None,
                    finished_at=datetime.fromisoformat(rec["finished_at"]) if rec.get("finished_at") else None,
                    return_code=rec.get("return_code"), error=rec.get("error", ""),
                )
                for line in rec.get("output_tail", []):
                    job.buffer.append(STDOUT, line)
                job.buffer.close(job.to_dict())
                self.jobs[job.id] = job
            except (ValueError, KeyError, TypeError):
                continue

    def _prune(self) -> None:
        if len(self.jobs) <= MAX_JOBS_IN_MEMORY:
            return
        finished = sorted((j for j in self.jobs.values() if not j.active), key=lambda j: j.created_at)
        for job in finished[: len(self.jobs) - MAX_JOBS_IN_MEMORY]:
            self.jobs.pop(job.id, None)


def _kill_group(proc, sig) -> None:
    try:
        os.killpg(os.getpgid(proc.pid), sig)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.send_signal(sig)
        except ProcessLookupError:
            pass


def _default_history_file() -> Path:
    return Path(os.environ.get("DB_DIR", "./data")) / "admin_jobs.log"


job_manager = AdminJobManager(_default_history_file())
