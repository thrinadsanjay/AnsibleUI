"""
Executor API endpoints.
Handles playbook execution and history retrieval.
"""

import asyncio
import os
import re
import time
from datetime import datetime
from typing import List, Dict, Any, Optional, Tuple
from fastapi import APIRouter, HTTPException, Depends, BackgroundTasks, Request, Query
from fastapi.responses import StreamingResponse, PlainTextResponse
from pydantic import BaseModel, Field

from ..auth.middleware import get_current_user, require_non_guest
from ..auth.access import can_view_execution, can_control_execution
from ..core.licensing import require_feature, is_feature_enabled
from ..core.logging_utils import read_status_log, LOG_DIR
from ..core.redaction import redact_text
from ..core.streaming import (
    LineBuffer, STDOUT, STDERR, SYSTEM, SSE_HEADERS, parse_last_event_id, sse_stream,
)

router = APIRouter(prefix="/api/execute", tags=["executor"])

# Executor instance will be set by main app
executor = None


def set_executor(e):
    """Set the executor instance from main app."""
    global executor
    executor = e


EXECUTION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
IDEMPOTENCY_WINDOW_SECONDS = 600
SNAPSHOT_MAX_BYTES = 4 * 1024 * 1024

# (user, client_request_id) -> (execution_id, submitted_at)
_recent_submissions: Dict[Tuple[str, str], Tuple[str, float]] = {}
# Background execution tasks; asyncio only keeps weak references to tasks
_background_tasks: set = set()
# Live buffers synthesised for executors without native streaming (remote mode)
_fallback_streams: Dict[str, LineBuffer] = {}


def _remember_submission(user: str, request_id: str, execution_id: str) -> None:
    now = time.time()
    for key in [k for k, (_, ts) in _recent_submissions.items() if now - ts > IDEMPOTENCY_WINDOW_SECONDS]:
        _recent_submissions.pop(key, None)
    _recent_submissions[(user, request_id)] = (execution_id, now)


def _inventory_kwargs(request) -> Dict[str, Any]:
    """
    Pass the chosen inventory file only to executors that support it (local
    mode). An unknown file is rejected here — Ansible would otherwise fall back
    to the implicit localhost.
    """
    import inspect
    if not request.inventory_file or "inventory_file" not in inspect.signature(executor.execute).parameters:
        return {}
    from ..config import get_settings
    from ..core.inventory_sources import resolve
    settings = get_settings()
    source = "master" if request.use_master_inventory else "playbook"
    if resolve(settings.playbooks_path / request.playbook_name, settings.inventory_path, source, request.inventory_file) is None:
        raise HTTPException(status_code=400, detail=f"Inventory file '{request.inventory_file}' is not available for this playbook")
    return {"inventory_file": request.inventory_file}


async def _secret_kwargs(request, merged_vars: Dict[str, Any]) -> Dict[str, Any]:
    """
    Resolve ``request.secret_refs`` on the server: plain values go into
    *merged_vars*, keys asked for as files go to the executor as ``secret_files``.
    The field's type in ui_schema.yml decides what a reference must contain.
    """
    refs = request.secret_refs or {}
    if not refs:
        return {}
    if len(refs) > 20:
        raise HTTPException(status_code=400, detail="Too many secret fields")
    import inspect
    if "secret_files" not in inspect.signature(executor.execute).parameters:
        raise HTTPException(status_code=400, detail="Saved keys and vault passwords are not supported by this executor")
    from ..core import secret_refs as sr
    kinds: Dict[str, str] = {}
    formats: Dict[str, str] = {}
    try:
        from . import playbooks as _pb
        pb = _pb.scanner.get_playbook(request.playbook_name) if _pb.scanner else None
        for f in (pb.fields if pb else []):
            if f.field_type in ("public_key", "private_key", "password"):
                kinds[f.name] = f.field_type
                if getattr(f, "key_format", None):
                    formats[f.name] = f.key_format
    except Exception:
        pass
    refs = {k: {**v, **({"as": formats[k]} if k in formats else {})} for k, v in refs.items()}
    try:
        values, files, secret = await asyncio.to_thread(sr.resolve, refs, kinds)
    except sr.SecretRefError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    for k in files:
        merged_vars.pop(k, None)
    merged_vars.update(values)
    return {"secret_files": files, "secret_var_names": secret}


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


class ExecuteRequest(BaseModel):
    """Playbook execution request model."""
    playbook_name: str = Field(..., description="Name of the playbook to execute")
    playbook_file: str = Field(default="main.yml", description="Specific playbook file")
    hosts: Optional[List[str]] = Field(default=None, description="Specific hosts to target")
    group: Optional[str] = Field(default=None, description="Group to target")
    extra_vars: Dict[str, Any] = Field(default={}, description="Extra variables for the playbook")
    check_mode: bool = Field(default=False, description="Run in check/dry-run mode")
    verbose: int = Field(default=0, ge=0, le=4, description="Verbosity level (0-4)")
    use_master_inventory: bool = Field(default=False, description="Override playbook inventory with master")
    tags: Optional[List[str]] = Field(default=None, description="Only run tasks with these tags")
    skip_tags: Optional[List[str]] = Field(default=None, description="Skip tasks with these tags")
    inventory_file: Optional[str] = Field(
        default=None, max_length=300,
        description="Inventory file (relative to the playbook directory, or to the master inventory directory "
                    "when use_master_inventory) — must be one of the discovered inventory files",
    )
    client_request_id: Optional[str] = Field(
        default=None, max_length=64, pattern=r"^[A-Za-z0-9_-]+$",
        description="Idempotency key: repeated submissions with the same key return the first execution",
    )
    secret_refs: Optional[Dict[str, Dict[str, Any]]] = Field(
        default=None,
        description="Key / password fields given as references (saved key, pasted key, vault entry) — "
                    "resolved on the server, see core/secret_refs.py",
    )


class ExecutionSummary(BaseModel):
    """Execution summary response model."""
    execution_id: str
    playbook_name: str
    status: str
    started_at: str
    finished_at: Optional[str] = None
    duration: Optional[float] = None
    hosts: List[str] = []


class ExecutionResult(BaseModel):
    """Full execution result response model."""
    execution_id: str
    playbook_name: str
    status: str
    started_at: str
    finished_at: Optional[str] = None
    stdout: str = ""
    stderr: str = ""
    return_code: Optional[int] = None
    hosts: List[str] = []
    extra_vars: Dict[str, Any] = {}
    duration: Optional[float] = None
    generated_files: List[Dict[str, Any]] = []
    # run-replay fields
    playbook_file: str = "main.yml"
    check_mode: bool = False
    verbose: int = 0
    use_master_inventory: bool = False
    group: Optional[str] = None
    tags: List[str] = []
    skip_tags: List[str] = []
    user: Optional[str] = None
    inventory: str = ""
    termination_reason: Optional[str] = None


class ExecutionStartResponse(BaseModel):
    execution_id: str
    playbook_name: str
    status: str
    started_at: str
    stdout: str = ""


@router.post("", response_model=ExecutionResult)
async def execute_playbook(
    request: ExecuteRequest,
    user: str = Depends(require_non_guest)  # Block guest users
):
    """
    Execute an Ansible playbook.
    
    This endpoint runs the playbook synchronously and returns the result.
    For large playbooks, consider using the async endpoint.
    Guest users cannot execute playbooks.
    """
    if executor is None:
        raise HTTPException(status_code=500, detail="Executor not initialized")

    # ── License feature guards ────────────────────────────────────────────────
    if request.tags or request.skip_tags:
        if not is_feature_enabled("tag_execution"):
            raise HTTPException(
                status_code=403,
                detail="Tag-based execution is a Pro feature. Upgrade your license."
            )

    # ── Approval check ────────────────────────────────────────────────────────
    try:
        from ..api.insights import get_insights
        insights = await get_insights(request.playbook_name, user)
        if insights.get("require_approval"):
            from ..api.approvals import submit_approval_request, ApprovalRequest as AR
            approval = AR(
                playbook=request.playbook_name,
                playbook_file=request.playbook_file,
                user=user,
                hosts=request.hosts,
                group=request.group,
                extra_vars=request.extra_vars,
                check_mode=request.check_mode,
                verbose=request.verbose,
                use_master_inventory=request.use_master_inventory,
                tags=request.tags,
                skip_tags=request.skip_tags,
            )
            saved = await submit_approval_request(approval, user)
            # Return a synthetic "pending" result so the UI knows
            return {
                "execution_id":  saved.id,
                "playbook_name": request.playbook_name,
                "status":        "pending_approval",
                "started_at":    saved.submitted_at,
                "finished_at":   None,
                "stdout":        f"Execution queued for approval (request id: {saved.id}).\nAn admin must approve before this playbook will run.",
                "stderr":        "",
                "return_code":   None,
                "hosts":         request.hosts or [],
                "extra_vars":    request.extra_vars,
                "duration":      None,
            }
    except Exception:
        pass  # If insights fails, proceed with normal execution

    try:
        # Auto-inject target_hosts into extra_vars so playbooks using
        # hosts: "{{ target_hosts }}" receive the correct value automatically.
        # The value mirrors the --limit that will be applied (hosts list or group).
        merged_vars = dict(request.extra_vars or {})
        if 'target_hosts' not in merged_vars:
            if request.hosts:
                merged_vars['target_hosts'] = ','.join(request.hosts)
            elif request.group:
                merged_vars['target_hosts'] = request.group

        # When localhost is targeted, force local connection so Ansible doesn't
        # try to SSH to 127.0.0.1 (which fails if sshd isn't listening locally).
        _localhost_names = {'localhost', '127.0.0.1', '::1'}
        _targets_localhost = (
            (request.hosts and any(h in _localhost_names for h in request.hosts))
            or (request.group in _localhost_names)
            or (str(merged_vars.get('target_hosts', '')) in _localhost_names)
        )
        if _targets_localhost and 'ansible_connection' not in merged_vars:
            merged_vars['ansible_connection'] = 'local'
        secret_kwargs = await _secret_kwargs(request, merged_vars)

        result = await executor.execute(
            playbook_name=request.playbook_name,
            playbook_file=request.playbook_file,
            hosts=request.hosts,
            group=request.group,
            extra_vars=merged_vars,
            check_mode=request.check_mode,
            verbose=request.verbose,
            use_master_inventory=request.use_master_inventory,
            tags=request.tags,
            skip_tags=request.skip_tags,
            user=user,
            **_inventory_kwargs(request),
            **secret_kwargs,
        )

        # --- Notification logic ---
        try:
            from ..api.notification import send_notification, NotificationMessage
            status = result.status
            subject = f"[AnsibleUI] Playbook '{request.playbook_name}' {status.capitalize()}"
            body = f"Playbook: {request.playbook_name}\nStatus: {status}\nStarted: {result.started_at}\nFinished: {result.finished_at}\nReturn code: {result.return_code}\n\nStdout:\n{result.stdout[:500]}\n\nStderr:\n{result.stderr[:500]}"
            # Email notification
            msg = NotificationMessage(subject=subject, body=body)
            await send_notification(msg)
        except Exception as notify_exc:
            # Log but do not block execution result
            print(f"[WARN] Notification failed: {notify_exc}")

        return result.to_dict()

    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Execution failed: {str(e)}"
        )


@router.post("/async", response_model=ExecutionStartResponse)
async def execute_playbook_async(
    request: ExecuteRequest,
    user: str = Depends(require_non_guest)
):
    """Start a playbook asynchronously so the UI can poll live output."""
    if executor is None:
        raise HTTPException(status_code=500, detail="Executor not initialized")

    try:
        from ..api.insights import get_insights
        insights = await get_insights(request.playbook_name, user)
        if insights.get("require_approval"):
            from ..api.approvals import submit_approval_request, ApprovalRequest as AR
            approval = AR(
                playbook=request.playbook_name,
                playbook_file=request.playbook_file,
                user=user,
                hosts=request.hosts,
                group=request.group,
                extra_vars=request.extra_vars,
                check_mode=request.check_mode,
                verbose=request.verbose,
                use_master_inventory=request.use_master_inventory,
                tags=request.tags,
                skip_tags=request.skip_tags,
            )
            saved = await submit_approval_request(approval, user)
            return {
                "execution_id": saved.id,
                "playbook_name": request.playbook_name,
                "status": "pending_approval",
                "started_at": saved.submitted_at,
                "stdout": f"Execution queued for approval (request id: {saved.id}).\nAn admin must approve before this playbook will run.",
            }
    except Exception:
        pass

    if request.client_request_id:
        previous = _recent_submissions.get((user, request.client_request_id))
        if previous and time.time() - previous[1] < IDEMPOTENCY_WINDOW_SECONDS:
            existing = executor.get_execution(previous[0])
            return {
                "execution_id": previous[0],
                "playbook_name": request.playbook_name,
                "status": existing.status.value if existing else "running",
                "started_at": existing.started_at.isoformat() if existing else datetime.now().isoformat(),
                "stdout": "",
            }

    execution_id = __import__("uuid").uuid4().hex[:8]
    if request.client_request_id:
        _remember_submission(user, request.client_request_id, execution_id)
    merged_vars = dict(request.extra_vars or {})
    if 'target_hosts' not in merged_vars:
        if request.hosts:
            merged_vars['target_hosts'] = ','.join(request.hosts)
        elif request.group:
            merged_vars['target_hosts'] = request.group

    _localhost_names = {'localhost', '127.0.0.1', '::1'}
    _targets_localhost = (
        (request.hosts and any(h in _localhost_names for h in request.hosts))
        or (request.group in _localhost_names)
        or (str(merged_vars.get('target_hosts', '')) in _localhost_names)
    )
    if _targets_localhost and 'ansible_connection' not in merged_vars:
        merged_vars['ansible_connection'] = 'local'
    secret_kwargs = await _secret_kwargs(request, merged_vars)

    _spawn(
        executor.execute(
            playbook_name=request.playbook_name,
            playbook_file=request.playbook_file,
            hosts=request.hosts,
            group=request.group,
            extra_vars=merged_vars,
            check_mode=request.check_mode,
            verbose=request.verbose,
            use_master_inventory=request.use_master_inventory,
            tags=request.tags,
            skip_tags=request.skip_tags,
            user=user,
            execution_id=execution_id,
            **_inventory_kwargs(request),
            **secret_kwargs,
        )
    )

    return {
        "execution_id": execution_id,
        "playbook_name": request.playbook_name,
        "status": "running",
        "started_at": datetime.now().isoformat(),
        "stdout": "",
    }


@router.post("/cancel/{execution_id}")
async def cancel_execution(
    execution_id: str,
    user: str = Depends(require_non_guest)
):
    """
    Cancel a running playbook execution (owner or administrator only).
    """
    if executor is None:
        raise HTTPException(status_code=500, detail="Executor not initialized")

    result = executor.get_execution(execution_id)
    if result is not None and not await can_control_execution(user, getattr(result, "user", None)):
        raise HTTPException(status_code=403, detail="Only the user who started this run or an administrator can cancel it")
    if not hasattr(executor, "cancel_execution"):
        raise HTTPException(status_code=501, detail="Cancellation is not supported in remote execution mode")

    success = executor.cancel_execution(execution_id)
    
    if success:
        return {"status": "cancelled", "execution_id": execution_id, "message": "Execution cancelled"}
    else:
        raise HTTPException(
            status_code=404,
            detail=f"Execution '{execution_id}' not found or already completed"
        )


@router.get("/running")
async def get_running_executions(user: str = Depends(get_current_user)):
    """
    Get list of currently running executions.
    """
    if executor is None:
        raise HTTPException(status_code=500, detail="Executor not initialized")
    
    return {"running": executor.get_running_executions()}


@router.get("/history", response_model=List[ExecutionSummary])
async def get_execution_history(
    limit: int = 50,
    user: str = Depends(get_current_user)
):
    """
    Get recent execution history.
    """
    if executor is None:
        raise HTTPException(status_code=500, detail="Executor not initialized")
    
    history = executor.get_execution_history(limit=limit)
    if not await can_view_execution(user, None):
        # Users without history/log permissions only see their own runs
        history = [h for h in history if h.get("user") == user]

    # Return summaries without full stdout/stderr
    return [
        {
            "execution_id": h["execution_id"],
            "playbook_name": h["playbook_name"],
            "status": h["status"],
            "started_at": h["started_at"],
            "finished_at": h["finished_at"],
            "duration": h["duration"],
            "hosts": h["hosts"]
        }
        for h in history
    ]


@router.get("/history/{execution_id}", response_model=ExecutionResult)
async def get_execution_detail(
    execution_id: str,
    user: str = Depends(get_current_user)
):
    """
    Get details of a specific execution.
    """
    if executor is None:
        raise HTTPException(status_code=500, detail="Executor not initialized")
    
    result = executor.get_execution(execution_id)
    
    if result is None:
        raise HTTPException(
            status_code=404,
            detail=f"Execution '{execution_id}' not found"
        )
    if not await can_view_execution(user, getattr(result, "user", None)):
        raise HTTPException(status_code=403, detail="You are not allowed to view this execution")
    
    return result.to_dict()


@router.delete("/history")
async def clear_execution_history(user: str = Depends(require_non_guest)):
    """
    Clear all execution history.
    Guest users cannot clear history.
    """
    if executor is None:
        raise HTTPException(status_code=500, detail="Executor not initialized")
    
    executor.clear_history()
    
    return {"message": "Execution history cleared"}


@router.get("/status")
async def get_executor_status(user: str = Depends(get_current_user)):
    """
    Get executor status (local or remote).
    """
    if executor is None:
        raise HTTPException(status_code=500, detail="Executor not initialized")
    
    # Check if it's a remote executor
    executor_type = type(executor).__name__
    
    status = {
        "executor_type": executor_type,
        "is_remote": executor_type == "RemoteExecutor"
    }
    
    if hasattr(executor, "test_connection"):
        # Remote executor - get connection status
        status["remote_status"] = executor.test_connection()
    else:
        # Local executor
        status["playbooks_dir"] = str(executor.playbooks_dir)
        status["inventory_path"] = str(executor.inventory_path)
    
    return status

# ── SSH Test Connection ────────────────────────────────────────────────────────

class SshTestRequest(BaseModel):
    ansible_user: Optional[str] = None
    ansible_password: Optional[str] = None
    ansible_become_password: Optional[str] = None
    # Private key passed as content (executor writes to temp file)
    __ssh_private_key_content: Optional[str] = None
    # Target host used for the test — uses first inventory host if omitted
    target_host: Optional[str] = None


@router.post("/test-ssh")
async def test_ssh_connection(req: SshTestRequest, user: str = Depends(require_non_guest)):
    """
    Run a quick SSH connectivity test using the provided credentials.
    Uses ansible -m ping against the target host (or 'localhost' as fallback).
    Credentials are NEVER logged.
    """
    import subprocess, tempfile, os, stat as _stat

    target = req.target_host or "localhost"
    extra: dict = {}
    if req.ansible_user:     extra["ansible_user"]             = req.ansible_user
    if req.ansible_password: extra["ansible_password"]         = req.ansible_password
    if req.ansible_become_password:
        extra["ansible_become_password"] = req.ansible_become_password

    key_tmp = None
    cmd = ["ansible", target, "-m", "ping"]

    key_content = getattr(req, "__ssh_private_key_content", None)
    if key_content:
        fd, key_tmp = tempfile.mkstemp(prefix="ansible_sshtest_", suffix=".pem")
        try:
            os.write(fd, key_content.encode())
        finally:
            os.close(fd)
        os.chmod(key_tmp, _stat.S_IRUSR | _stat.S_IWUSR)
        cmd.extend(["--private-key", key_tmp])

    if extra:
        import json
        cmd.extend(["--extra-vars", json.dumps(extra)])

    try:
        result = subprocess.run(cmd, capture_output=True, timeout=15)
        ok = result.returncode == 0
        return {"status": "ok" if ok else "failed",
                "detail": result.stdout.decode(errors="replace") if ok
                          else result.stderr.decode(errors="replace")}
    except subprocess.TimeoutExpired:
        return {"status": "failed", "detail": "Connection timed out"}
    except Exception as e:
        return {"status": "failed", "detail": str(e)}
    finally:
        if key_tmp:
            try:
                os.unlink(key_tmp)
            except OSError:
                pass


# ── Live streaming, active runs and log download ──────────────────────────────

def _validate_execution_id(execution_id: str) -> str:
    if not EXECUTION_ID_RE.match(execution_id or ""):
        raise HTTPException(status_code=400, detail="Invalid execution id")
    return execution_id


def _find_status_entry(execution_id: str) -> Optional[Dict[str, Any]]:
    for entry in read_status_log(limit=1000):
        if entry.get("execution_id") == execution_id:
            return entry
    return None


def _safe_log_path(path: Optional[str]) -> Optional[str]:
    """Only serve log files that live under the application's log directory."""
    if not path:
        return None
    real = os.path.realpath(path)
    root = os.path.realpath(LOG_DIR)
    if os.path.commonpath([real, root]) != root or not os.path.isfile(real):
        return None
    return real


def _read_log_tail(path: str) -> Tuple[str, bool]:
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        if size > SNAPSHOT_MAX_BYTES:
            fh.seek(size - SNAPSHOT_MAX_BYTES)
            fh.readline()  # drop the partial first line
        data = fh.read()
    return redact_text(data.decode("utf-8", "replace")), size > SNAPSHOT_MAX_BYTES


def _meta_from_result(result) -> Dict[str, Any]:
    d = result.to_dict()
    for key in ("stdout", "stderr", "extra_vars"):
        d.pop(key, None)
    d["live"] = d.get("status") == "running"
    return d


def _meta_from_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "execution_id": entry.get("execution_id"),
        "playbook_name": entry.get("playbook"),
        "playbook_file": entry.get("playbook_file", "main.yml"),
        "status": entry.get("status"),
        "started_at": entry.get("started_at"),
        "finished_at": entry.get("finished_at"),
        "duration": entry.get("duration"),
        "return_code": entry.get("return_code"),
        "hosts": entry.get("hosts") or [],
        "group": entry.get("group"),
        "check_mode": entry.get("check_mode", False),
        "tags": entry.get("tags") or [],
        "user": entry.get("user"),
        "termination_reason": entry.get("termination_reason"),
        "generated_files": entry.get("generated_files") or [],
        "live": False,
    }


def _snapshot_buffer(log_path: Optional[str], final: Dict[str, Any]) -> LineBuffer:
    """Closed buffer replaying a finished run from its log file (deterministic seq numbers)."""
    buf = LineBuffer(max_items=200000, max_bytes=SNAPSHOT_MAX_BYTES + 1024)
    if log_path:
        text, truncated = _read_log_tail(log_path)
        if truncated:
            buf.append(SYSTEM, f"[showing the last {SNAPSHOT_MAX_BYTES // (1024 * 1024)} MiB of the log — download it for the full output]\n")
        for line in text.splitlines(keepends=True):
            buf.append(STDOUT, line)
    else:
        buf.append(SYSTEM, "[the log file for this run is no longer available]\n")
    buf.close(final)
    return buf


def _fallback_buffer(result) -> LineBuffer:
    """
    For executors that only expose ``result.stdout``/``stderr`` (remote mode),
    mirror their growth into a LineBuffer from a single background task.
    """
    buf = _fallback_streams.get(result.execution_id)
    if buf is not None:
        return buf
    buf = LineBuffer()
    _fallback_streams[result.execution_id] = buf

    async def _mirror():
        sent_out = sent_err = 0
        while True:
            out, err = result.stdout or "", result.stderr or ""
            if len(out) > sent_out:
                buf.append(STDOUT, redact_text(out[sent_out:]))
                sent_out = len(out)
            if len(err) > sent_err:
                buf.append(STDERR, redact_text(err[sent_err:]))
                sent_err = len(err)
            status = getattr(result.status, "value", result.status)
            if status not in ("running", "pending"):
                from ..core.logging_utils import parse_play_recap
                buf.close({
                    "execution_id": result.execution_id,
                    "status": status,
                    "return_code": result.return_code,
                    "duration": result._calculate_duration(),
                    "termination_reason": getattr(result, "termination_reason", None),
                    "recap": parse_play_recap(out),
                    "generated_files": getattr(result, "generated_files", []),
                })
                await asyncio.sleep(600)
                _fallback_streams.pop(result.execution_id, None)
                return
            await asyncio.sleep(0.5)

    _spawn(_mirror())
    return buf


@router.get("/stream/{execution_id}")
async def stream_execution(
    execution_id: str,
    request: Request,
    after: Optional[int] = Query(default=None, ge=0),
    user: str = Depends(get_current_user),
):
    """
    Server-Sent Events stream of an execution's output.

    Events: ``hello`` (metadata), ``chunk`` (``[[stream, text], ...]`` where
    stream is ``o`` stdout / ``e`` stderr / ``s`` system), ``gap`` (lines no
    longer held in memory), ``end`` (final status, return code, recap).
    Reconnects resume from the ``Last-Event-ID`` header automatically.
    """
    if executor is None:
        raise HTTPException(status_code=500, detail="Executor not initialized")
    _validate_execution_id(execution_id)
    start_after = parse_last_event_id(request.headers.get("last-event-id"), after)

    result = executor.get_execution(execution_id)
    if result is not None:
        if not await can_view_execution(user, getattr(result, "user", None)):
            raise HTTPException(status_code=403, detail="You are not allowed to view this execution")
        buf = executor.get_stream(execution_id) if hasattr(executor, "get_stream") else None
        if buf is None:
            status = result.status.value
            if status == "running":
                buf = _fallback_buffer(result)
            else:
                from ..core.logging_utils import parse_play_recap
                buf = _snapshot_buffer(_safe_log_path(getattr(result, "log_file", "")), {
                    **_meta_from_result(result), "recap": parse_play_recap(result.stdout or ""),
                })
        hello = _meta_from_result(result)
    else:
        entry = _find_status_entry(execution_id)
        if entry is None:
            raise HTTPException(status_code=404, detail=f"Execution '{execution_id}' not found")
        if not await can_view_execution(user, entry.get("user")):
            raise HTTPException(status_code=403, detail="You are not allowed to view this execution")
        hello = _meta_from_entry(entry)
        buf = _snapshot_buffer(_safe_log_path(entry.get("log_file")), {**hello, "recap": entry.get("recap") or {}})

    return StreamingResponse(
        sse_stream(buf, start_after, request.is_disconnected, hello=hello),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.get("/active")
async def get_active_executions(user: str = Depends(get_current_user)):
    """Running executions the current user may view (used to re-attach consoles after a refresh)."""
    if executor is None:
        raise HTTPException(status_code=500, detail="Executor not initialized")
    out = []
    for result in list(getattr(executor, "executions", {}).values()):
        if result.status.value != "running":
            continue
        if await can_view_execution(user, getattr(result, "user", None)):
            out.append(_meta_from_result(result))
    out.sort(key=lambda m: m.get("started_at") or "", reverse=True)
    return {"executions": out}


@router.get("/meta/{execution_id}")
async def get_execution_meta(execution_id: str, user: str = Depends(get_current_user)):
    """Execution metadata without the (potentially large) output."""
    if executor is None:
        raise HTTPException(status_code=500, detail="Executor not initialized")
    _validate_execution_id(execution_id)
    result = executor.get_execution(execution_id)
    if result is not None:
        owner, meta = getattr(result, "user", None), _meta_from_result(result)
    else:
        entry = _find_status_entry(execution_id)
        if entry is None:
            raise HTTPException(status_code=404, detail=f"Execution '{execution_id}' not found")
        owner, meta = entry.get("user"), _meta_from_entry(entry)
    if not await can_view_execution(user, owner):
        raise HTTPException(status_code=403, detail="You are not allowed to view this execution")
    meta["can_cancel"] = meta.get("status") == "running" and await can_control_execution(user, owner)
    return meta


@router.get("/log/{execution_id}/download")
async def download_execution_log(execution_id: str, user: str = Depends(get_current_user)):
    """Download the full (redacted) log of an execution as a text file."""
    if executor is None:
        raise HTTPException(status_code=500, detail="Executor not initialized")
    _validate_execution_id(execution_id)
    result = executor.get_execution(execution_id)
    if result is not None:
        owner, name, log_file = getattr(result, "user", None), result.playbook_name, getattr(result, "log_file", "")
    else:
        entry = _find_status_entry(execution_id)
        if entry is None:
            raise HTTPException(status_code=404, detail=f"Execution '{execution_id}' not found")
        owner, name, log_file = entry.get("user"), entry.get("playbook") or "playbook", entry.get("log_file")
    if not await can_view_execution(user, owner):
        raise HTTPException(status_code=403, detail="You are not allowed to download this log")

    path = _safe_log_path(log_file)
    if path:
        with open(path, "rb") as fh:
            text = redact_text(fh.read().decode("utf-8", "replace"))
    elif result is not None:
        text = redact_text((result.stdout or "") + ("\n--- STDERR ---\n" + result.stderr if result.stderr else ""))
    else:
        raise HTTPException(status_code=404, detail="Log file not available")
    safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", name)
    return PlainTextResponse(
        text,
        headers={"Content-Disposition": f'attachment; filename="{safe_name}-{execution_id}.log"'},
    )

