"""
Saved Connections API endpoints.
Manage saved SSH/Ansible server connections with status checking.
"""

import socket
import asyncio
from typing import Dict, Any, List, Optional
import io
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, Field
from datetime import datetime

from ..auth.middleware import get_current_user
from ..auth.models import SavedConnection, SavedProxy, SessionLocal

router = APIRouter(prefix="/api/connections", tags=["connections"])


# ─── Request/Response Models ───────────────────────────────────────────────────

class ConnectionCreateRequest(BaseModel):
    """Create a new saved connection."""
    name: str = Field(..., min_length=1, max_length=100)
    description: Optional[str] = None
    host: str = Field(..., min_length=1)
    port: int = Field(default=22, ge=1, le=65535)
    username: str = Field(..., min_length=1)
    auth_type: str = Field(default="key", pattern="^(key|password)$")
    key_path: Optional[str] = None
    key_content: Optional[str] = None
    password: Optional[str] = None
    proxy_id: Optional[int] = None
    use_jump_host: bool = False
    jump_host: Optional[str] = None
    jump_port: int = Field(default=22, ge=1, le=65535)
    jump_user: Optional[str] = None
    jump_auth_type: str = Field(default="key", pattern="^(key|password)$")
    jump_key_path: Optional[str] = None
    jump_key_content: Optional[str] = None
    jump_password: Optional[str] = None
    base_path: str = Field(default="/opt/ansible")
    playbooks_dir: str = Field(default="playbooks")
    roles_dir: str = Field(default="roles")
    inventory_file: str = Field(default="inventory/inventory.ini")
    group_vars_file: str = Field(default="vars/group_vars.yml")
    is_default: bool = False


class ConnectionUpdateRequest(BaseModel):
    """Update an existing connection."""
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    description: Optional[str] = None
    host: Optional[str] = None
    port: Optional[int] = Field(None, ge=1, le=65535)
    username: Optional[str] = None
    auth_type: Optional[str] = Field(None, pattern="^(key|password)$")
    key_path: Optional[str] = None
    key_content: Optional[str] = None
    password: Optional[str] = None
    proxy_id: Optional[int] = None
    use_jump_host: Optional[bool] = None
    jump_host: Optional[str] = None
    jump_port: Optional[int] = Field(None, ge=1, le=65535)
    jump_user: Optional[str] = None
    jump_auth_type: Optional[str] = Field(None, pattern="^(key|password)$")
    jump_key_path: Optional[str] = None
    jump_key_content: Optional[str] = None
    jump_password: Optional[str] = None
    base_path: Optional[str] = None
    playbooks_dir: Optional[str] = None
    roles_dir: Optional[str] = None
    inventory_file: Optional[str] = None
    group_vars_file: Optional[str] = None
    is_default: Optional[bool] = None


# ─── Helper Functions ──────────────────────────────────────────────────────────

def check_host_status(host: str, port: int, timeout: float = 3.0) -> Dict[str, Any]:
    """
    Check if a host is reachable via TCP connection.
    Returns status info including online state and latency.
    """
    try:
        start_time = datetime.now()
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        result = sock.connect_ex((host, port))
        sock.close()
        
        latency_ms = (datetime.now() - start_time).total_seconds() * 1000
        
        if result == 0:
            return {
                "online": True,
                "latency_ms": round(latency_ms, 1),
                "message": "Connection successful"
            }
        else:
            return {
                "online": False,
                "latency_ms": None,
                "message": f"Connection refused (error code: {result})"
            }
    except socket.timeout:
        return {
            "online": False,
            "latency_ms": None,
            "message": "Connection timed out"
        }
    except socket.gaierror as e:
        return {
            "online": False,
            "latency_ms": None,
            "message": f"DNS resolution failed: {str(e)}"
        }
    except Exception as e:
        return {
            "online": False,
            "latency_ms": None,
            "message": f"Error: {str(e)}"
        }


def check_host_status_via_jump(
    target_host: str,
    target_port: int,
    jump_host: str,
    jump_port: int,
    jump_user: str,
    jump_auth_type: str,
    jump_key_path: Optional[str] = None,
    jump_key_content: Optional[str] = None,
    jump_password: Optional[str] = None,
    timeout: float = 6.0,
) -> Dict[str, Any]:
    """Check host reachability through SSH jump host (direct-tcpip tunnel)."""
    try:
        import paramiko

        start_time = datetime.now()

        jump_client = paramiko.SSHClient()
        jump_client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

        connect_kwargs = {
            "hostname": jump_host,
            "port": jump_port,
            "username": jump_user,
            "timeout": timeout,
        }

        if jump_auth_type == "key":
            if jump_key_path:
                connect_kwargs["key_filename"] = jump_key_path
            elif jump_key_content:
                key_file = io.StringIO(jump_key_content)
                connect_kwargs["pkey"] = paramiko.RSAKey.from_private_key(key_file)
        elif jump_password:
            connect_kwargs["password"] = jump_password

        jump_client.connect(**connect_kwargs)
        jump_transport = jump_client.get_transport()
        if not jump_transport:
            jump_client.close()
            return {
                "online": False,
                "latency_ms": None,
                "message": "Jump host transport unavailable",
            }

        channel = jump_transport.open_channel(
            "direct-tcpip",
            (target_host, target_port),
            ("127.0.0.1", 0),
            timeout=timeout,
        )
        channel.close()
        jump_client.close()

        latency_ms = (datetime.now() - start_time).total_seconds() * 1000
        return {
            "online": True,
            "latency_ms": round(latency_ms, 1),
            "message": "Connection successful via jump host",
        }
    except ImportError:
        return {
            "online": False,
            "latency_ms": None,
            "message": "paramiko not installed",
        }
    except Exception as e:
        return {
            "online": False,
            "latency_ms": None,
            "message": f"Via jump host failed: {str(e)}",
        }


def check_saved_connection_status(conn: SavedConnection, timeout: float = 3.0) -> Dict[str, Any]:
    """Check connection status, routing through proxy/jump host when configured."""
    if conn.proxy_id and conn.proxy:
        proxy = conn.proxy
        return check_host_status_via_jump(
            target_host=conn.host,
            target_port=conn.port,
            jump_host=proxy.host,
            jump_port=proxy.port or 22,
            jump_user=proxy.username or conn.username,
            jump_auth_type=proxy.auth_type or "key",
            jump_key_path=proxy.key_path,
            jump_key_content=proxy.key_content,
            jump_password=proxy.password,
            timeout=timeout,
        )

    if conn.use_jump_host and conn.jump_host:
        return check_host_status_via_jump(
            target_host=conn.host,
            target_port=conn.port,
            jump_host=conn.jump_host,
            jump_port=conn.jump_port or 22,
            jump_user=conn.jump_user or conn.username,
            jump_auth_type=conn.jump_auth_type or "key",
            jump_key_path=conn.jump_key_path,
            jump_key_content=conn.jump_key_content,
            jump_password=conn.jump_password,
            timeout=timeout,
        )

    return check_host_status(conn.host, conn.port, timeout)


async def check_host_status_async(host: str, port: int, timeout: float = 3.0) -> Dict[str, Any]:
    """Async wrapper for host status check."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, check_host_status, host, port, timeout)


async def check_connection_status_async(conn: SavedConnection, timeout: float = 3.0) -> Dict[str, Any]:
    """Async wrapper for per-connection status check (proxy-aware)."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, check_saved_connection_status, conn, timeout)


# ─── API Endpoints ─────────────────────────────────────────────────────────────

@router.get("")
async def list_connections(user: str = Depends(get_current_user)) -> List[Dict[str, Any]]:
    """List all saved connections."""
    with SessionLocal() as session:
        connections = session.query(SavedConnection).order_by(
            SavedConnection.is_default.desc(),
            SavedConnection.name
        ).all()
        return [conn.to_dict() for conn in connections]


@router.get("/with-status")
async def list_connections_with_status(user: str = Depends(get_current_user)) -> List[Dict[str, Any]]:
    """List all saved connections with online/offline status."""
    with SessionLocal() as session:
        connections = session.query(SavedConnection).order_by(
            SavedConnection.is_default.desc(),
            SavedConnection.name
        ).all()
        
        results = []
        # Check status for each connection concurrently
        status_tasks = [
            check_connection_status_async(conn)
            for conn in connections
        ]
        statuses = await asyncio.gather(*status_tasks)
        
        for conn, status in zip(connections, statuses):
            data = conn.to_dict()
            data['status'] = status
            results.append(data)
        
        return results


@router.get("/{connection_id}")
async def get_connection(
    connection_id: int,
    user: str = Depends(get_current_user)
) -> Dict[str, Any]:
    """Get a specific saved connection by ID."""
    with SessionLocal() as session:
        conn = session.query(SavedConnection).filter_by(id=connection_id).first()
        if not conn:
            raise HTTPException(status_code=404, detail="Connection not found")
        return conn.to_dict(include_sensitive=True)


@router.get("/{connection_id}/status")
async def check_connection_status(
    connection_id: int,
    user: str = Depends(get_current_user)
) -> Dict[str, Any]:
    """Check if a saved connection's host is online."""
    with SessionLocal() as session:
        conn = session.query(SavedConnection).filter_by(id=connection_id).first()
        if not conn:
            raise HTTPException(status_code=404, detail="Connection not found")
        
        status = await check_connection_status_async(conn)
        return {
            "id": conn.id,
            "name": conn.name,
            "host": conn.host,
            "port": conn.port,
            **status
        }


@router.post("")
async def create_connection(
    request: ConnectionCreateRequest,
    user: str = Depends(get_current_user)
) -> Dict[str, Any]:
    """Create a new saved connection."""
    with SessionLocal() as session:
        # Check for duplicate name
        existing = session.query(SavedConnection).filter_by(name=request.name).first()
        if existing:
            raise HTTPException(status_code=400, detail="Connection with this name already exists")
        
        # If this is set as default, unset other defaults
        if request.is_default:
            session.query(SavedConnection).filter_by(is_default=True).update({"is_default": False})

        if request.proxy_id is not None:
            proxy = session.query(SavedProxy).filter_by(id=request.proxy_id).first()
            if not proxy:
                raise HTTPException(status_code=400, detail="Selected proxy does not exist")
        
        conn = SavedConnection(
            name=request.name,
            description=request.description,
            host=request.host,
            port=request.port,
            username=request.username,
            auth_type=request.auth_type,
            key_path=request.key_path,
            key_content=request.key_content,
            password=request.password,
            proxy_id=request.proxy_id,
            use_jump_host=request.use_jump_host,
            jump_host=request.jump_host,
            jump_port=request.jump_port,
            jump_user=request.jump_user,
            jump_auth_type=request.jump_auth_type,
            jump_key_path=request.jump_key_path,
            jump_key_content=request.jump_key_content,
            jump_password=request.jump_password,
            base_path=request.base_path,
            playbooks_dir=request.playbooks_dir,
            roles_dir=request.roles_dir,
            inventory_file=request.inventory_file,
            group_vars_file=request.group_vars_file,
            is_default=request.is_default,
            created_by=user
        )
        session.add(conn)
        session.commit()
        session.refresh(conn)
        
        return {"message": "Connection saved successfully", "connection": conn.to_dict()}


@router.put("/{connection_id}")
async def update_connection(
    connection_id: int,
    request: ConnectionUpdateRequest,
    user: str = Depends(get_current_user)
) -> Dict[str, Any]:
    """Update an existing saved connection."""
    with SessionLocal() as session:
        conn = session.query(SavedConnection).filter_by(id=connection_id).first()
        if not conn:
            raise HTTPException(status_code=404, detail="Connection not found")
        
        # Check for duplicate name (if name is being changed)
        if request.name and request.name != conn.name:
            existing = session.query(SavedConnection).filter_by(name=request.name).first()
            if existing:
                raise HTTPException(status_code=400, detail="Connection with this name already exists")
        
        # If setting as default, unset other defaults
        if request.is_default:
            session.query(SavedConnection).filter(
                SavedConnection.id != connection_id,
                SavedConnection.is_default == True
            ).update({"is_default": False})

        if request.proxy_id is not None:
            proxy = session.query(SavedProxy).filter_by(id=request.proxy_id).first()
            if not proxy:
                raise HTTPException(status_code=400, detail="Selected proxy does not exist")
        
        # Update fields
        update_data = request.model_dump(exclude_unset=True)
        for field, value in update_data.items():
            setattr(conn, field, value)
        
        conn.updated_at = datetime.utcnow()
        session.commit()
        session.refresh(conn)
        
        return {"message": "Connection updated successfully", "connection": conn.to_dict()}


@router.delete("/{connection_id}")
async def delete_connection(
    connection_id: int,
    user: str = Depends(get_current_user)
) -> Dict[str, Any]:
    """Delete a saved connection."""
    with SessionLocal() as session:
        conn = session.query(SavedConnection).filter_by(id=connection_id).first()
        if not conn:
            raise HTTPException(status_code=404, detail="Connection not found")
        
        name = conn.name
        session.delete(conn)
        session.commit()
        
        return {"message": f"Connection '{name}' deleted successfully"}


@router.post("/{connection_id}/set-default")
async def set_default_connection(
    connection_id: int,
    user: str = Depends(get_current_user)
) -> Dict[str, Any]:
    """Set a connection as the default."""
    with SessionLocal() as session:
        conn = session.query(SavedConnection).filter_by(id=connection_id).first()
        if not conn:
            raise HTTPException(status_code=404, detail="Connection not found")
        
        # Unset all defaults
        session.query(SavedConnection).filter_by(is_default=True).update({"is_default": False})
        
        # Set this one as default
        conn.is_default = True
        session.commit()
        
        return {"message": f"'{conn.name}' is now the default connection"}


@router.post("/check-status")
async def check_adhoc_status(
    host: str,
    port: int = 22,
    user: str = Depends(get_current_user)
) -> Dict[str, Any]:
    """Check status of an arbitrary host (not saved)."""
    status = await check_host_status_async(host, port)
    return {
        "host": host,
        "port": port,
        **status
    }
