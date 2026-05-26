"""
Settings API endpoints.
Handles reading and writing application settings.
"""

from typing import Dict, Any, Optional
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, Field

from ..auth.middleware import get_current_user
from ..auth.models import SavedConnection, SavedProxy, SessionLocal
from ..core.settings_manager import settings_manager, AnsibleSettings

router = APIRouter(prefix="/api/settings", tags=["settings"])


def _sync_remote_from_saved_connection(ui_settings: AnsibleSettings, updated_by: str) -> AnsibleSettings:
    """If a saved connection is selected, sync its fields into remote settings."""
    if ui_settings.execution_mode != "remote" or not ui_settings.remote_connection_id:
        return ui_settings

    with SessionLocal() as session:
        conn = session.query(SavedConnection).filter_by(id=ui_settings.remote_connection_id).first()
        if not conn:
            return ui_settings

        proxy = None
        if conn.proxy_id:
            proxy = session.query(SavedProxy).filter_by(id=conn.proxy_id).first()

        manual_jump_host = (conn.jump_host or "").strip()
        jump_host = manual_jump_host or (proxy.host if proxy else "")
        jump_port = conn.jump_port or (proxy.port if proxy else 22) or 22
        jump_user = conn.jump_user or (proxy.username if proxy else "") or ""
        jump_auth_type = conn.jump_auth_type or (proxy.auth_type if proxy else "key") or "key"
        jump_key_path = conn.jump_key_path or (proxy.key_path if proxy else "") or ""
        jump_key_content = conn.jump_key_content or (proxy.key_content if proxy else "") or ""
        jump_password = conn.jump_password or (proxy.password if proxy else "") or ""
        use_jump_host = bool(conn.use_jump_host or jump_host)

        updates = {
            "remote_host": conn.host,
            "remote_port": conn.port,
            "remote_user": conn.username,
            "remote_auth_type": conn.auth_type,
            "remote_key_path": conn.key_path or "",
            "remote_key_content": conn.key_content or "",
            "remote_password": conn.password or "",
            "remote_proxy_id": conn.proxy_id,
            "remote_use_jump_host": use_jump_host,
            "remote_jump_host": jump_host,
            "remote_jump_port": jump_port,
            "remote_jump_user": jump_user,
            "remote_jump_auth_type": jump_auth_type,
            "remote_jump_key_path": jump_key_path,
            "remote_jump_key_content": jump_key_content,
            "remote_jump_password": jump_password,
            "remote_base_path": conn.base_path or "/opt/ansible",
            "remote_playbooks_dir": conn.playbooks_dir or "playbooks",
            "remote_roles_dir": conn.roles_dir or "roles",
            "remote_inventory_file": conn.inventory_file or "inventory/inventory.ini",
            "remote_group_vars_file": conn.group_vars_file or "vars/group_vars.yml",
        }
        return settings_manager.update(updates, updated_by=updated_by)


class SettingsUpdateRequest(BaseModel):
    """Settings update request model."""
    # Execution mode
    execution_mode: Optional[str] = Field(None, description="'local' or 'remote'")
    
    # Local settings
    local_base_path: Optional[str] = None
    local_playbooks_dir: Optional[str] = None
    local_inventory_file: Optional[str] = None
    local_group_vars_file: Optional[str] = None
    
    # Remote settings
    remote_host: Optional[str] = None
    remote_port: Optional[int] = None
    remote_user: Optional[str] = None
    remote_auth_type: Optional[str] = Field(None, description="'key' or 'password'")
    remote_key_path: Optional[str] = None
    remote_key_content: Optional[str] = None
    remote_password: Optional[str] = None
    remote_connection_id: Optional[int] = None
    remote_proxy_id: Optional[int] = None
    remote_use_jump_host: Optional[bool] = None
    remote_jump_host: Optional[str] = None
    remote_jump_port: Optional[int] = None
    remote_jump_user: Optional[str] = None
    remote_jump_auth_type: Optional[str] = Field(None, description="'key' or 'password'")
    remote_jump_key_path: Optional[str] = None
    remote_jump_key_content: Optional[str] = None
    remote_jump_password: Optional[str] = None
    remote_base_path: Optional[str] = None
    remote_playbooks_dir: Optional[str] = None
    remote_roles_dir: Optional[str] = None
    remote_inventory_file: Optional[str] = None
    remote_group_vars_file: Optional[str] = None
    
    # Execution settings
    ansible_timeout: Optional[int] = None

    # OAuth/OIDC SSO settings
    oauth_enabled: Optional[bool] = None
    oauth_server_url: Optional[str] = None
    oauth_realm: Optional[str] = None
    oauth_client_id: Optional[str] = None
    oauth_client_secret: Optional[str] = None
    oauth_admin_username: Optional[str] = None
    oauth_admin_password: Optional[str] = None
    oauth_verify_ssl: Optional[bool] = None


class SettingsResponse(BaseModel):
    """Settings response model."""
    execution_mode: str
    local_base_path: str
    local_playbooks_dir: str
    local_inventory_file: str
    local_group_vars_file: str
    remote_host: str
    remote_port: int
    remote_user: str
    remote_auth_type: str
    remote_key_path: str
    remote_key_content: str
    remote_password: str
    remote_proxy_id: Optional[int] = None
    remote_use_jump_host: bool
    remote_jump_host: str
    remote_jump_port: int
    remote_jump_user: str
    remote_jump_auth_type: str
    remote_jump_key_path: str
    remote_jump_key_content: str
    remote_jump_password: str
    remote_base_path: str
    ansible_timeout: int
    last_updated: str
    updated_by: str


@router.get("")
async def get_settings(user: str = Depends(get_current_user)) -> Dict[str, Any]:
    """
    Get current application settings.
    Sensitive data (passwords, keys) are masked.
    """
    settings = settings_manager.load()
    return settings.to_dict()


@router.put("")
async def update_settings(
    request: SettingsUpdateRequest,
    user: str = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Update application settings.
    Only provided fields will be updated.
    """
    # Convert request to dict, filtering out None values
    updates = {k: v for k, v in request.model_dump().items() if v is not None}
    
    if not updates:
        raise HTTPException(status_code=400, detail="No settings to update")
    
    # Validate execution_mode
    if "execution_mode" in updates:
        if updates["execution_mode"] not in ["local", "remote"]:
            raise HTTPException(
                status_code=400, 
                detail="execution_mode must be 'local' or 'remote'"
            )
    
    # Validate remote_auth_type
    if "remote_auth_type" in updates:
        if updates["remote_auth_type"] not in ["key", "password"]:
            raise HTTPException(
                status_code=400,
                detail="remote_auth_type must be 'key' or 'password'"
            )

    if "remote_jump_auth_type" in updates:
        if updates["remote_jump_auth_type"] not in ["key", "password"]:
            raise HTTPException(
                status_code=400,
                detail="remote_jump_auth_type must be 'key' or 'password'"
            )
    
    # Don't overwrite passwords/keys with masked values
    if updates.get("remote_password") == "********":
        del updates["remote_password"]
    if updates.get("remote_key_content") == "********":
        del updates["remote_key_content"]
    if updates.get("remote_jump_password") == "********":
        del updates["remote_jump_password"]
    if updates.get("remote_jump_key_content") == "********":
        del updates["remote_jump_key_content"]
    # Don't overwrite OAuth secrets with masked values
    if updates.get("oauth_client_secret") == "********":
        del updates["oauth_client_secret"]
    if updates.get("oauth_admin_password") == "********":
        del updates["oauth_admin_password"]
    
    settings = settings_manager.update(updates, updated_by=user)
    
    return {
        "message": "Settings updated successfully",
        "settings": settings.to_dict()
    }


@router.post("/test-connection")
async def test_connection(user: str = Depends(get_current_user)) -> Dict[str, Any]:
    """
    Test connection to remote Ansible server.
    """
    ui_settings = settings_manager.get()
    ui_settings = _sync_remote_from_saved_connection(ui_settings, updated_by=user)
    result = settings_manager.test_remote_connection()
    return result


@router.post("/scan")
async def scan_data(user: str = Depends(get_current_user)) -> Dict[str, Any]:
    """
    Force-rescan playbooks, roles, and inventory without restarting the app.
    """
    from ..api.playbooks import scanner as playbook_scanner
    from ..api.roles import scanner as role_scanner
    from ..api.inventory import parser as inventory_parser
    from ..api.inventory import set_parser
    from ..core.inventory_parser import InventoryParser
    from ..core.playbook_mapping_sync import sync_scanned_playbook_mappings
    from ..config import get_settings

    if playbook_scanner is None or role_scanner is None:
        raise HTTPException(status_code=500, detail="Scanners are not initialized")

    try:
        # Refresh playbooks and roles in-place.
        playbook_scanner.refresh()
        role_scanner.refresh()
        mapping_sync = sync_scanned_playbook_mappings(playbook_scanner)

        # Recreate inventory parser so hosts/groups are refreshed in both local and remote modes.
        env_settings = get_settings()
        remote_exec = getattr(playbook_scanner, "remote_executor", None)
        refreshed_parser = InventoryParser(env_settings.inventory_path, remote_executor=remote_exec)
        set_parser(refreshed_parser)

        ui_settings = settings_manager.get()
        mode = ui_settings.execution_mode if ui_settings.execution_mode else "local"

        return {
            "success": True,
            "message": "Scan completed",
            "mode": mode,
            "playbooks_found": len(playbook_scanner.playbooks),
            "roles_found": len(role_scanner.roles),
            "hosts_found": len(refreshed_parser.hosts),
            "groups_found": len(refreshed_parser.groups),
            "mapping_sync": mapping_sync,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Scan failed: {str(e)}")


@router.post("/reset")
async def reset_settings(user: str = Depends(get_current_user)) -> Dict[str, Any]:
    """
    Reset settings to defaults.
    """
    settings = settings_manager.reset_to_defaults(updated_by=user)
    return {
        "message": "Settings reset to defaults",
        "settings": settings.to_dict()
    }


@router.post("/apply")
async def apply_settings(user: str = Depends(get_current_user)) -> Dict[str, Any]:
    """
    Apply current settings and reinitialize executor/scanners.
    This endpoint triggers a reconfiguration based on saved settings.
    """
    from ..core.playbook_scanner import PlaybookScanner
    from ..core.role_scanner import RoleScanner
    from ..core.inventory_parser import InventoryParser
    from ..core.executor import PlaybookExecutor
    from ..core.remote_executor import RemoteExecutor
    from ..config import get_settings
    from ..api.playbooks import set_scanner
    from ..api.roles import set_scanner as set_role_scanner
    from ..api.inventory import set_parser
    from ..api.executor import set_executor
    
    ui_settings = settings_manager.get()
    ui_settings = _sync_remote_from_saved_connection(ui_settings, updated_by=user)
    env_settings = get_settings()
    
    remote_exec = None
    executor = None
    
    try:
        # Check if remote mode is requested
        is_remote = ui_settings.execution_mode == "remote" and ui_settings.remote_host
        
        if is_remote:
            print(f"[Settings] Applying REMOTE mode: {ui_settings.remote_host}")
            # Use remote-specific dirs if set, otherwise fall back to local settings
            playbooks_dir = ui_settings.remote_playbooks_dir or ui_settings.local_playbooks_dir or "playbooks"
            roles_dir = ui_settings.remote_roles_dir or ui_settings.local_roles_dir or "roles"
            inventory_file = ui_settings.remote_inventory_file or ui_settings.local_inventory_file or "inventory/inventory.ini"
            group_vars_file = ui_settings.remote_group_vars_file or ui_settings.local_group_vars_file or "vars/group_vars.yml"
            
            print(f"[Settings] Remote paths: base={ui_settings.remote_base_path}, playbooks={playbooks_dir}, inventory={inventory_file}")
            
            remote_exec = RemoteExecutor(
                host=ui_settings.remote_host,
                port=ui_settings.remote_port,
                username=ui_settings.remote_user,
                key_file=ui_settings.remote_key_path or None,
                password=ui_settings.remote_password or None,
                use_jump_host=ui_settings.remote_use_jump_host,
                jump_host=ui_settings.remote_jump_host or None,
                jump_port=ui_settings.remote_jump_port or 22,
                jump_user=ui_settings.remote_jump_user or None,
                jump_auth_type=ui_settings.remote_jump_auth_type or "key",
                jump_key_file=ui_settings.remote_jump_key_path or None,
                jump_key_content=ui_settings.remote_jump_key_content or None,
                jump_password=ui_settings.remote_jump_password or None,
                remote_base_path=ui_settings.remote_base_path,
                timeout=ui_settings.ansible_timeout,
                # Pass directory structure
                playbooks_dir=playbooks_dir,
                roles_dir=roles_dir,
                inventory_file=inventory_file,
                group_vars_file=group_vars_file,
            )
            # Test connection
            conn_test = remote_exec.test_connection()
            if conn_test["status"] != "connected":
                return {
                    "success": False,
                    "message": f"Remote connection failed: {conn_test.get('error', 'unknown')}",
                    "current_mode": "local"
                }
            executor = remote_exec
        else:
            print("[Settings] Applying LOCAL mode")
            executor = PlaybookExecutor(
                playbooks_dir=env_settings.playbooks_path,
                inventory_path=env_settings.inventory_path,
                timeout=ui_settings.ansible_timeout
            )
        
        # Reinitialize scanners
        if remote_exec:
            scanner = PlaybookScanner(env_settings.playbooks_path, remote_executor=remote_exec)
            role_scanner = RoleScanner(env_settings.roles_path, remote_executor=remote_exec)
            parser = InventoryParser(env_settings.inventory_path, remote_executor=remote_exec)
        else:
            scanner = PlaybookScanner(env_settings.playbooks_path)
            role_scanner = RoleScanner(env_settings.roles_path)
            parser = InventoryParser(env_settings.inventory_path)
        
        # Update global instances
        set_scanner(scanner)
        set_role_scanner(role_scanner)
        set_parser(parser)
        set_executor(executor)
        
        return {
            "success": True,
            "message": f"Settings applied successfully. Mode: {ui_settings.execution_mode}",
            "current_mode": ui_settings.execution_mode,
            "playbooks_found": len(scanner.playbooks),
            "roles_found": len(role_scanner.roles),
            "hosts_found": len(parser.hosts)
        }
        
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {
            "success": False,
            "message": f"Failed to apply settings: {str(e)}",
            "current_mode": "local"
        }
