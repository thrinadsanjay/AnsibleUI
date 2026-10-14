"""
Python package management API (Settings → Python Packages).

All endpoints require an administrator. Mutating operations run as background
jobs (see ``/api/admin/jobs``) and are recorded in the audit log.
"""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..auth.access import client_ip
from ..auth.utils import require_admin
from ..core import package_manager as pm
from ..core.admin_jobs import JobBusy
from ..core.audit import audit

router = APIRouter(prefix="/api/admin/packages", tags=["admin-packages"])


class InstallRequest(BaseModel):
    env: str = Field(default="ansible", max_length=32)
    name: str = Field(..., max_length=200, description="Package name, optionally with a specifier (oci==2.160.0)")
    version: Optional[str] = Field(default=None, max_length=64)
    operator: str = Field(default="==", max_length=2)
    upgrade: bool = False


class UninstallRequest(BaseModel):
    env: str = Field(default="ansible", max_length=32)
    name: str = Field(..., max_length=100)
    force: bool = False


def _bad_request(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


@router.get("/environments")
async def list_environments(user: str = Depends(require_admin)):
    """The Ansible controller interpreter and (if different) the system interpreter."""
    return {"environments": [await pm.describe_environment(env_id) for env_id in pm.environments()]}


@router.get("")
async def list_installed(env: str = Query("ansible", max_length=32), user: str = Depends(require_admin)):
    try:
        return {"env": env, "packages": await pm.list_packages(env)}
    except pm.PackageError as exc:
        raise _bad_request(exc)


@router.get("/outdated")
async def list_outdated(
    env: str = Query("ansible", max_length=32),
    refresh: bool = False,
    user: str = Depends(require_admin),
):
    try:
        return {"env": env, **await pm.list_outdated(env, refresh=refresh)}
    except pm.PackageError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/install", status_code=202)
async def install_package(req: InstallRequest, request: Request, user: str = Depends(require_admin)):
    try:
        requirement = pm.build_requirement(req.name, req.version, req.operator)
        job = await pm.install(req.env, requirement, user, upgrade=req.upgrade)
    except JobBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except pm.PackageError as exc:
        raise _bad_request(exc)
    audit(user, "package.upgrade" if req.upgrade else "package.install", requirement,
          {"env": req.env, "job_id": job.id}, client_ip(request))
    return job.to_dict()


@router.post("/uninstall", status_code=202)
async def uninstall_package(req: UninstallRequest, request: Request, user: str = Depends(require_admin)):
    try:
        job = await pm.uninstall(req.env, req.name, user, force=req.force)
    except JobBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except pm.PackageError as exc:
        raise _bad_request(exc)
    audit(user, "package.uninstall", req.name, {"env": req.env, "force": req.force, "job_id": job.id},
          client_ip(request))
    return job.to_dict()
