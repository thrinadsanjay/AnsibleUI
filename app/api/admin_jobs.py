"""
Background job API shared by the package and Galaxy managers.
"""

import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from ..auth.access import client_ip
from ..auth.utils import require_admin
from ..core.admin_jobs import job_manager
from ..core.audit import audit
from ..core.streaming import SSE_HEADERS, parse_last_event_id, sse_stream

router = APIRouter(prefix="/api/admin/jobs", tags=["admin-jobs"])

_JOB_ID_RE = re.compile(r"^[a-f0-9]{12}$")


def _get_job(job_id: str):
    if not _JOB_ID_RE.match(job_id or ""):
        raise HTTPException(status_code=400, detail="Invalid job id")
    job = job_manager.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.get("")
async def list_jobs(
    kind: Optional[str] = Query(default=None, pattern="^(pip|galaxy)$"),
    limit: int = Query(default=20, ge=1, le=50),
    user: str = Depends(require_admin),
):
    jobs = job_manager.list(kind=kind, limit=limit)
    running = job_manager.running(kind) if kind else None
    return {"jobs": [j.to_dict() for j in jobs], "running": running.to_dict() if running else None}


@router.get("/{job_id}")
async def get_job(job_id: str, user: str = Depends(require_admin)):
    return _get_job(job_id).to_dict(include_output=True)


@router.get("/{job_id}/stream")
async def stream_job(
    job_id: str,
    request: Request,
    after: Optional[int] = Query(default=None, ge=0),
    user: str = Depends(require_admin),
):
    """SSE stream of a job's output (same event format as execution streams)."""
    job = _get_job(job_id)
    start_after = parse_last_event_id(request.headers.get("last-event-id"), after)
    return StreamingResponse(
        sse_stream(job.buffer, start_after, request.is_disconnected, hello=job.to_dict()),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.post("/{job_id}/cancel")
async def cancel_job(job_id: str, request: Request, user: str = Depends(require_admin)):
    job = _get_job(job_id)
    if not job_manager.cancel(job.id):
        raise HTTPException(status_code=409, detail="Job is not running")
    audit(user, f"{job.kind}.cancel", job.target, {"job_id": job.id}, client_ip(request))
    return {"status": "cancelling", "id": job.id}
