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
    Apply current settings and reinitialize executor.
    This endpoint triggers a reconfiguration of the executor based on saved settings.
    """
    settings = settings_manager.get()
    
    # The actual reinitialization would need to be handled by the main app
    # For now, we return instructions
    return {
        "message": "Settings saved. Restart the application to apply changes.",
        "requires_restart": True,
        "current_mode": settings.execution_mode
    }
