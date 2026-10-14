"""
Ansible Galaxy roles & collections API (Settings → Roles & Collections).
All endpoints require an administrator; installs run as background jobs.
"""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..auth.access import client_ip
from ..auth.utils import require_admin
from ..core import ansible_env
from ..core import galaxy_manager as gm
from ..core.admin_jobs import JobBusy
from ..core.audit import audit
from ..core.settings_manager import settings_manager

router = APIRouter(prefix="/api/admin/galaxy", tags=["admin-galaxy"])


class RoleInstallRequest(BaseModel):
    name: str = Field(..., max_length=170)
    version: Optional[str] = Field(default=None, max_length=64)
    force: bool = False


class CollectionInstallRequest(BaseModel):
    name: str = Field(..., max_length=130)
    version: Optional[str] = Field(default=None, max_length=64)
    operator: str = Field(default="==", max_length=2)
    force: bool = False


class RemoveRequest(BaseModel):
    name: str = Field(..., max_length=170)


class TargetUpdate(BaseModel):
    scope: str = Field(..., pattern="^(shared|user)$")
    shared_dir: Optional[str] = Field(default=None, max_length=120)


def _handle(exc: Exception) -> HTTPException:
    if isinstance(exc, JobBusy):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


@router.get("/overview")
async def galaxy_overview(user: str = Depends(require_admin)):
    return gm.overview()


@router.put("/target")
async def update_target(req: TargetUpdate, request: Request, user: str = Depends(require_admin)):
    updates = {"galaxy_install_scope": req.scope}
    if req.shared_dir is not None:
        try:
            updates["galaxy_shared_dir"] = ansible_env.validate_shared_dir(req.shared_dir)
        except ansible_env.InvalidGalaxyDir as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    settings_manager.update(updates, updated_by=user)
    audit(user, "galaxy.target", req.scope, updates, client_ip(request))
    return gm.overview()


@router.get("/roles")
async def list_roles(user: str = Depends(require_admin)):
    return {"roles": gm.list_roles()}


@router.post("/roles/install", status_code=202)
async def install_role(req: RoleInstallRequest, request: Request, user: str = Depends(require_admin)):
    try:
        job = await gm.install_role(req.name, req.version or "", user, force=req.force)
    except (gm.GalaxyError, JobBusy) as exc:
        raise _handle(exc)
    audit(user, "galaxy.role.install", job.target, {"job_id": job.id, "force": req.force}, client_ip(request))
    return job.to_dict()


@router.post("/roles/remove", status_code=202)
async def remove_role(req: RemoveRequest, request: Request, user: str = Depends(require_admin)):
    try:
        job = await gm.remove_role(req.name, user)
    except (gm.GalaxyError, JobBusy) as exc:
        raise _handle(exc)
    audit(user, "galaxy.role.remove", req.name, {"job_id": job.id}, client_ip(request))
    return job.to_dict()


@router.get("/collections")
async def list_collections(user: str = Depends(require_admin)):
    try:
        return {"collections": await gm.list_collections()}
    except gm.GalaxyError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/collections/install", status_code=202)
async def install_collection(req: CollectionInstallRequest, request: Request, user: str = Depends(require_admin)):
    try:
        job = await gm.install_collection(req.name, req.version or "", req.operator, user, force=req.force)
    except (gm.GalaxyError, JobBusy) as exc:
        raise _handle(exc)
    audit(user, "galaxy.collection.install", job.target, {"job_id": job.id, "force": req.force}, client_ip(request))
    return job.to_dict()


@router.post("/collections/remove")
async def remove_collection(req: RemoveRequest, request: Request, user: str = Depends(require_admin)):
    running = gm.job_manager.running("galaxy")
    if running and running.active:
        raise HTTPException(status_code=409, detail="A Galaxy operation is in progress; try again when it finishes")
    try:
        result = gm.remove_collection(req.name)
    except gm.GalaxyError as exc:
        raise _handle(exc)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not remove the collection: {exc.strerror}")
    audit(user, "galaxy.collection.remove", req.name, {"removed": len(result["removed"])}, client_ip(request))
    return result
