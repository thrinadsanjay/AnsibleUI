"""
Approval Workflow API.

When a playbook's ui_schema.yml contains `require_approval: true`,
the execute endpoint creates an approval request here instead of
running immediately.  An admin can then approve (→ executes) or reject.

Storage: approvals.json in the project root (file-based, no extra DB).
"""

import asyncio
import json
import os
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Depends, Body
from pydantic import BaseModel
from ..auth.middleware import get_current_user
from ..core.licensing import require_feature
from ..core.logging_utils import app_logger

# Count endpoint is unguarded (used for nav badge), full listing is Pro
_approvals_feature_dep = Depends(require_feature("approvals"))

router = APIRouter(prefix="/api/approvals", tags=["approvals"])

APPROVALS_FILE = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "../../approvals.json")
)

# Executor injected by main.py at startup
_executor = None


def set_executor(e) -> None:
    global _executor
    _executor = e


# ── Models ────────────────────────────────────────────────────────────────────

class ApprovalRequest(BaseModel):
    id: str = ""
    playbook: str
    playbook_file: str = "main.yml"
    user: str = ""
    hosts: Optional[List[str]] = None
    group: Optional[str] = None
    extra_vars: Optional[Dict[str, Any]] = None
    check_mode: bool = False
    verbose: int = 0
    use_master_inventory: bool = False
    tags: Optional[List[str]] = None
    skip_tags: Optional[List[str]] = None
    status: str = "pending"          # pending | approved | rejected
    submitted_at: str = ""
    reviewed_at: Optional[str] = None
    reviewed_by: Optional[str] = None
    reason: Optional[str] = None


# ── Storage helpers ───────────────────────────────────────────────────────────

def _load() -> List[Dict]:
    if not os.path.isfile(APPROVALS_FILE):
        return []
    with open(APPROVALS_FILE, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _save(data: List[Dict]) -> None:
    with open(APPROVALS_FILE, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, default=str)


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("", response_model=List[ApprovalRequest], dependencies=[_approvals_feature_dep])
async def list_approvals(
    status: Optional[str] = None,
    user: str = Depends(get_current_user),
):
    """List approval requests.  Pass ?status=pending to filter."""
    data = _load()
    if status:
        data = [r for r in data if r.get("status") == status]
    # Newest first
    data.sort(key=lambda r: r.get("submitted_at", ""), reverse=True)
    return data


@router.post("", response_model=ApprovalRequest, dependencies=[_approvals_feature_dep])
async def submit_approval_request(
    req: ApprovalRequest = Body(...),
    user: str = Depends(get_current_user),
):
    """Submit a new execution approval request (called by the execute endpoint)."""
    data = _load()
    req.id = str(uuid.uuid4())[:8]
    req.user = user
    req.submitted_at = datetime.now().isoformat()
    req.status = "pending"
    data.append(req.dict())
    _save(data)
    app_logger.info(
        f"Approval submitted: id={req.id}  playbook={req.playbook}  user={user}"
    )
    return req


@router.get("/count")
async def pending_count(user: str = Depends(get_current_user)):
    """Return count of pending approval requests (for badge in nav)."""
    data = _load()
    return {"pending": sum(1 for r in data if r.get("status") == "pending")}


@router.post("/{approval_id}/approve", dependencies=[_approvals_feature_dep])
async def approve_request(
    approval_id: str,
    reason: str = Body(default="", embed=True),
    user: str = Depends(get_current_user),
):
    """Approve and trigger execution of the queued request."""
    data = _load()
    req = next((r for r in data if r["id"] == approval_id), None)
    if not req:
        raise HTTPException(status_code=404, detail="Approval request not found")
    if req["status"] != "pending":
        raise HTTPException(status_code=400, detail=f"Request is already {req['status']}")

    req["status"] = "approved"
    req["reviewed_at"] = datetime.now().isoformat()
    req["reviewed_by"] = user
    req["reason"] = reason
    _save(data)
    app_logger.info(f"Approval approved: id={approval_id}  by={user}")

    if _executor:
        asyncio.create_task(
            _executor.execute(
                playbook_name=req["playbook"],
                playbook_file=req.get("playbook_file", "main.yml"),
                hosts=req.get("hosts"),
                group=req.get("group"),
                extra_vars=req.get("extra_vars") or {},
                check_mode=req.get("check_mode", False),
                verbose=req.get("verbose", 0),
                use_master_inventory=req.get("use_master_inventory", False),
                tags=req.get("tags"),
                skip_tags=req.get("skip_tags"),
                user=f"approved-by:{user}",
            )
        )
        return {"message": "Approved — execution started", "id": approval_id}

    return {"message": "Approved (executor not available)", "id": approval_id}


@router.post("/{approval_id}/reject", dependencies=[_approvals_feature_dep])
async def reject_request(
    approval_id: str,
    reason: str = Body(default="", embed=True),
    user: str = Depends(get_current_user),
):
    """Reject an approval request."""
    data = _load()
    req = next((r for r in data if r["id"] == approval_id), None)
    if not req:
        raise HTTPException(status_code=404, detail="Approval request not found")
    if req["status"] != "pending":
        raise HTTPException(status_code=400, detail=f"Request is already {req['status']}")

    req["status"] = "rejected"
    req["reviewed_at"] = datetime.now().isoformat()
    req["reviewed_by"] = user
    req["reason"] = reason
    _save(data)
    app_logger.info(f"Approval rejected: id={approval_id}  by={user}")
    return {"message": "Rejected", "id": approval_id}


@router.delete("/{approval_id}", dependencies=[_approvals_feature_dep])
async def delete_approval(
    approval_id: str,
    user: str = Depends(get_current_user),
):
    """Remove a completed approval record."""
    data = [r for r in _load() if r["id"] != approval_id]
    _save(data)
    return {"message": "Deleted"}
