"""
Executor API endpoints.
Handles playbook execution and history retrieval.
"""

import asyncio
import uuid
from datetime import datetime
from typing import List, Dict, Any, Optional, Tuple
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, Field

from ..auth.middleware import get_current_user, require_non_guest
from ..core.licensing import require_feature, is_feature_enabled

router = APIRouter(prefix="/api/execute", tags=["executor"])

# Executor instance will be set by main app
executor = None


def set_executor(e):
    """Set the executor instance from main app."""
    global executor
    executor = e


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


class AsyncExecutionAccepted(BaseModel):
    execution_id: str
    playbook_name: str
    status: str
    started_at: str
    hosts: List[str] = []
    message: Optional[str] = None


async def _send_execution_notification(playbook_name: str, result) -> None:
    """Send completion notification without impacting execution flow."""
    try:
        from ..api.notification import send_notification, NotificationMessage
        status = result.status.value if hasattr(result.status, "value") else str(result.status)
        subject = f"[AnsibleUI] Playbook '{playbook_name}' {status.capitalize()}"
        body = (
            f"Playbook: {playbook_name}\n"
            f"Status: {status}\n"
            f"Started: {result.started_at}\n"
            f"Finished: {result.finished_at}\n"
            f"Return code: {result.return_code}\n\n"
            f"Stdout:\n{(result.stdout or '')[:500]}\n\n"
            f"Stderr:\n{(result.stderr or '')[:500]}"
        )
        msg = NotificationMessage(subject=subject, body=body)
        await send_notification(msg)
    except Exception as notify_exc:
        print(f"[WARN] Notification failed: {notify_exc}")


async def _prepare_execution_payload(request: ExecuteRequest, user: str) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """
    Returns (pending_approval_response, merged_extra_vars).
    pending_approval_response is not None when approval is required.
    """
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
            }, {}
    except Exception:
        pass  # If insights fails, proceed with normal execution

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

    return None, merged_vars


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
    pending_response, merged_vars = await _prepare_execution_payload(request, user)
    if pending_response is not None:
        return pending_response

    try:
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
        )

        await _send_execution_notification(request.playbook_name, result)

        return result.to_dict()

    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Execution failed: {str(e)}"
        )


@router.post("/async", response_model=AsyncExecutionAccepted)
async def execute_playbook_async(
    request: ExecuteRequest,
    user: str = Depends(require_non_guest)
):
    """
    Start playbook execution in the background and return immediately.
    UI can poll /api/execute/history/{execution_id} for live output.
    """
    if executor is None:
        raise HTTPException(status_code=500, detail="Executor not initialized")

    pending_response, merged_vars = await _prepare_execution_payload(request, user)
    if pending_response is not None:
        return {
            "execution_id": pending_response["execution_id"],
            "playbook_name": pending_response["playbook_name"],
            "status": "pending_approval",
            "started_at": pending_response["started_at"],
            "hosts": pending_response.get("hosts", []),
            "message": pending_response.get("stdout", "Queued for approval."),
        }

    async def _run_in_background():
        try:
            result = await executor.execute(
                playbook_name=request.playbook_name,
                playbook_file=request.playbook_file,
                execution_id=execution_id,
                hosts=request.hosts,
                group=request.group,
                extra_vars=merged_vars,
                check_mode=request.check_mode,
                verbose=request.verbose,
                use_master_inventory=request.use_master_inventory,
                tags=request.tags,
                skip_tags=request.skip_tags,
                user=user,
            )
            await _send_execution_notification(request.playbook_name, result)
        except Exception as exc:
            print(f"[ERROR] Background execution failed for {request.playbook_name}: {exc}")

    execution_id = str(uuid.uuid4())[:8]
    started_at = None
    asyncio.create_task(_run_in_background())
    for _ in range(20):
        ex = executor.get_execution(execution_id) if hasattr(executor, "get_execution") else None
        if ex is not None:
            started_at = ex.started_at.isoformat()
            break
        await asyncio.sleep(0.05)

    if started_at is None:
        started_at = datetime.utcnow().isoformat()

    return {
        "execution_id": execution_id,
        "playbook_name": request.playbook_name,
        "status": "running",
        "started_at": started_at,
        "hosts": request.hosts or ([request.group] if request.group else []),
        "message": "Execution started",
    }


@router.post("/cancel/{execution_id}")
async def cancel_execution(
    execution_id: str,
    user: str = Depends(require_non_guest)
):
    """
    Cancel a running playbook execution.
    """
    if executor is None:
        raise HTTPException(status_code=500, detail="Executor not initialized")
    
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