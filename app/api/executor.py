"""
Executor API endpoints.
Handles playbook execution and history retrieval.
"""

from typing import List, Dict, Any, Optional
from fastapi import APIRouter, HTTPException, Depends, BackgroundTasks
from pydantic import BaseModel, Field

from ..auth.middleware import get_current_user, require_non_guest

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
    
    # Validate that either hosts or group is specified
    if not request.hosts and not request.group:
        # Allow running against all hosts
        pass
    
    try:
        result = await executor.execute(
            playbook_name=request.playbook_name,
            playbook_file=request.playbook_file,
            hosts=request.hosts,
            group=request.group,
            extra_vars=request.extra_vars,
            check_mode=request.check_mode,
            verbose=request.verbose,
            use_master_inventory=request.use_master_inventory
        )
        
        return result.to_dict()
        
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Execution failed: {str(e)}"
        )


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
