"""
Settings → Network & DNS: the resolver configuration of the container the app
runs in. Admin only; every change is audited and backed up (see core/dns_config).
"""

import asyncio
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..auth.access import client_ip
from ..auth.utils import require_admin
from ..core import dns_config as dns
from ..core.audit import audit

router = APIRouter(prefix="/api/admin/network", tags=["admin-network"])


class DnsTestRequest(BaseModel):
    nameservers: List[str] = Field(..., max_length=dns.MAX_NAMESERVERS + 2)
    name: str = Field("pypi.org", max_length=253)


class DnsUpdateRequest(BaseModel):
    nameservers: List[str] = Field(..., max_length=dns.MAX_NAMESERVERS + 2)
    search: List[str] = Field(default_factory=list, max_length=dns.MAX_SEARCH + 2)
    options: List[str] = Field(default_factory=list, max_length=12)
    keep_after_restart: Optional[bool] = None
    test_name: str = Field("pypi.org", max_length=253)
    # apply even though none of the servers answered the test lookup
    confirm_unreachable: bool = False


class DnsRestoreRequest(BaseModel):
    backup_id: str = Field(..., max_length=40)


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


@router.get("/dns")
async def get_dns(user: str = Depends(require_admin)):
    try:
        return await asyncio.to_thread(dns.read)
    except dns.DnsError as exc:
        raise _bad(exc)


@router.post("/dns/test")
async def test_dns(req: DnsTestRequest, user: str = Depends(require_admin)):
    try:
        servers = await asyncio.to_thread(dns.test_servers, req.nameservers, req.name)
        system = await asyncio.to_thread(dns.system_lookup, req.name)
    except dns.DnsError as exc:
        raise _bad(exc)
    return {"name": req.name, "servers": servers, "system": system}


@router.put("/dns")
async def update_dns(req: DnsUpdateRequest, request: Request, user: str = Depends(require_admin)):
    try:
        cfg = dns.validate(req.nameservers, req.search, req.options)
        results = await asyncio.to_thread(dns.test_servers, cfg["nameservers"], req.test_name)
    except dns.DnsError as exc:
        raise _bad(exc)
    if not any(r["ok"] for r in results) and not req.confirm_unreachable:
        raise HTTPException(status_code=409, detail={
            "message": f"None of the DNS servers resolved {req.test_name}. Applying would likely break name "
                       "resolution for playbook runs, package installs and Galaxy.",
            "results": results})
    before = dns.read()
    try:
        out = await asyncio.to_thread(dns.apply, cfg["nameservers"], cfg["search"], cfg["options"], user,
                                      req.keep_after_restart)
    except dns.DnsError as exc:
        raise _bad(exc)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not write the resolver configuration: {exc.strerror or exc}")
    audit(user, "network.dns.update", str(dns.resolv_path()), {
        "before": {"nameservers": before["nameservers"], "search": before["search"], "options": before["options"]},
        "after": out["config"], "keep_after_restart": req.keep_after_restart,
        "forced": bool(req.confirm_unreachable and not any(r["ok"] for r in results))}, client_ip(request))
    system = await asyncio.to_thread(dns.system_lookup, req.test_name)
    return {"status": "success", "backup": out["backup"], "tests": results, "system": system, **dns.read()}


@router.post("/dns/restore")
async def restore_dns(req: DnsRestoreRequest, request: Request, user: str = Depends(require_admin)):
    try:
        out = await asyncio.to_thread(dns.restore, req.backup_id, user)
    except dns.DnsError as exc:
        raise _bad(exc)
    audit(user, "network.dns.restore", str(dns.resolv_path()), {"backup": req.backup_id, "after": out["config"]},
          client_ip(request))
    return {"status": "success", **dns.read()}
