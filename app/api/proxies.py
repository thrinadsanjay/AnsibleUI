"""
Saved Proxies API endpoints.
Manage saved SSH jump/proxy host profiles.
"""

from datetime import datetime
from typing import Dict, Any, List, Optional
import asyncio
import socket

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..auth.middleware import get_current_user
from ..auth.models import SavedProxy, SessionLocal

router = APIRouter(prefix="/api/proxies", tags=["proxies"])


class ProxyCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    description: Optional[str] = None
    host: str = Field(..., min_length=1)
    port: int = Field(default=22, ge=1, le=65535)
    username: str = Field(..., min_length=1)
    auth_type: str = Field(default="key", pattern="^(key|password)$")
    key_path: Optional[str] = None
    key_content: Optional[str] = None
    password: Optional[str] = None
    is_default: bool = False


class ProxyUpdateRequest(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    description: Optional[str] = None
    host: Optional[str] = None
    port: Optional[int] = Field(None, ge=1, le=65535)
    username: Optional[str] = None
    auth_type: Optional[str] = Field(None, pattern="^(key|password)$")
    key_path: Optional[str] = None
    key_content: Optional[str] = None
    password: Optional[str] = None
    is_default: Optional[bool] = None


@router.get("/with-status")
async def list_proxies_with_status(user: str = Depends(get_current_user)) -> List[Dict[str, Any]]:
    """List all saved proxies with online/offline status."""
    with SessionLocal() as session:
        proxies = session.query(SavedProxy).order_by(
            SavedProxy.is_default.desc(),
            SavedProxy.name,
        ).all()

        async def _check(host: str, port: int, timeout: float = 3.0) -> Dict[str, Any]:
            def _tcp():
                try:
                    import time
                    t0 = time.monotonic()
                    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    s.settimeout(timeout)
                    err = s.connect_ex((host, port))
                    s.close()
                    latency = round((time.monotonic() - t0) * 1000, 1)
                    return {"online": err == 0, "latency_ms": latency if err == 0 else None}
                except Exception:
                    return {"online": False, "latency_ms": None}
            loop = asyncio.get_event_loop()
            return await loop.run_in_executor(None, _tcp)

        statuses = await asyncio.gather(*[_check(p.host, p.port) for p in proxies])
        results = []
        for proxy, status in zip(proxies, statuses):
            data = proxy.to_dict()
            data["status"] = status
            results.append(data)
        return results


@router.get("")
async def list_proxies(user: str = Depends(get_current_user)) -> List[Dict[str, Any]]:
    with SessionLocal() as session:
        proxies = session.query(SavedProxy).order_by(
            SavedProxy.is_default.desc(),
            SavedProxy.name,
        ).all()
        return [p.to_dict() for p in proxies]


@router.get("/{proxy_id}")
async def get_proxy(proxy_id: int, user: str = Depends(get_current_user)) -> Dict[str, Any]:
    with SessionLocal() as session:
        proxy = session.query(SavedProxy).filter_by(id=proxy_id).first()
        if not proxy:
            raise HTTPException(status_code=404, detail="Proxy not found")
        return proxy.to_dict(include_sensitive=True)


@router.post("")
async def create_proxy(request: ProxyCreateRequest, user: str = Depends(get_current_user)) -> Dict[str, Any]:
    with SessionLocal() as session:
        existing = session.query(SavedProxy).filter_by(name=request.name).first()
        if existing:
            raise HTTPException(status_code=400, detail="Proxy with this name already exists")

        if request.is_default:
            session.query(SavedProxy).filter_by(is_default=True).update({"is_default": False})

        proxy = SavedProxy(
            name=request.name,
            description=request.description,
            host=request.host,
            port=request.port,
            username=request.username,
            auth_type=request.auth_type,
            key_path=request.key_path,
            key_content=request.key_content,
            password=request.password,
            is_default=request.is_default,
            created_by=user,
        )
        session.add(proxy)
        session.commit()
        session.refresh(proxy)

        return {"message": "Proxy saved successfully", "proxy": proxy.to_dict()}


@router.put("/{proxy_id}")
async def update_proxy(
    proxy_id: int,
    request: ProxyUpdateRequest,
    user: str = Depends(get_current_user),
) -> Dict[str, Any]:
    with SessionLocal() as session:
        proxy = session.query(SavedProxy).filter_by(id=proxy_id).first()
        if not proxy:
            raise HTTPException(status_code=404, detail="Proxy not found")

        if request.name and request.name != proxy.name:
            existing = session.query(SavedProxy).filter_by(name=request.name).first()
            if existing:
                raise HTTPException(status_code=400, detail="Proxy with this name already exists")

        if request.is_default:
            session.query(SavedProxy).filter(
                SavedProxy.id != proxy_id,
                SavedProxy.is_default == True,
            ).update({"is_default": False})

        update_data = request.model_dump(exclude_unset=True)
        for field, value in update_data.items():
            setattr(proxy, field, value)

        proxy.updated_at = datetime.utcnow()
        session.commit()
        session.refresh(proxy)

        return {"message": "Proxy updated successfully", "proxy": proxy.to_dict()}


@router.delete("/{proxy_id}")
async def delete_proxy(proxy_id: int, user: str = Depends(get_current_user)) -> Dict[str, Any]:
    with SessionLocal() as session:
        proxy = session.query(SavedProxy).filter_by(id=proxy_id).first()
        if not proxy:
            raise HTTPException(status_code=404, detail="Proxy not found")

        name = proxy.name
        session.delete(proxy)
        session.commit()

        return {"message": f"Proxy '{name}' deleted successfully"}
