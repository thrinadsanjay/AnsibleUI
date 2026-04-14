"""
Settings API endpoints.
Handles reading and writing application settings.
"""

from typing import Dict, Any, Optional
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, Field

from ..auth.middleware import get_current_user
from ..core.settings_manager import settings_manager, AnsibleSettings

router = APIRouter(prefix="/api/settings", tags=["settings"])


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
    remote_base_path: Optional[str] = None
    remote_playbooks_dir: Optional[str] = None
    remote_roles_dir: Optional[str] = None
    remote_inventory_file: Optional[str] = None
    remote_group_vars_file: Optional[str] = None
    
    # Execution settings
    ansible_timeout: Optional[int] = None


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
    
    # Don't overwrite passwords/keys with masked values
    if updates.get("remote_password") == "********":
        del updates["remote_password"]
    if updates.get("remote_key_content") == "********":
        del updates["remote_key_content"]
    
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
    result = settings_manager.test_remote_connection()
    return result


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
