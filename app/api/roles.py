"""
Roles API endpoints.
Handles role discovery and metadata retrieval.
"""

from typing import List, Optional
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel

from ..auth.middleware import get_current_user

router = APIRouter(prefix="/api/roles", tags=["roles"])

# Scanner instance will be set by main app
scanner = None


def set_scanner(s):
    """Set the scanner instance from main app."""
    global scanner
    scanner = s


class RoleVariable(BaseModel):
    """Role variable model."""
    name: str
    default: Optional[str] = None
    description: Optional[str] = None
    required: bool = False


class RoleHandler(BaseModel):
    """Role handler model."""
    name: str
    listen: Optional[str] = None


class RoleTask(BaseModel):
    """Role task summary model."""
    name: str
    module: Optional[str] = None


class RoleSummary(BaseModel):
    """Role summary response model."""
    name: str
    description: Optional[str] = None
    author: Optional[str] = None
    dependencies: List[str] = []
    has_variables: bool = False
    has_handlers: bool = False
    has_templates: bool = False
    has_files: bool = False


class RoleDetail(BaseModel):
    """Full role detail response model."""
    name: str
    path: str
    description: Optional[str] = None
    author: Optional[str] = None
    license: Optional[str] = None
    min_ansible_version: Optional[str] = None
    platforms: List[str] = []
    dependencies: List[str] = []
    variables: List[RoleVariable] = []
    handlers: List[RoleHandler] = []
    tasks_summary: List[RoleTask] = []
    has_templates: bool = False
    has_files: bool = False


@router.get("", response_model=List[RoleSummary])
async def list_roles(user: str = Depends(get_current_user)):
    """
    List all available roles.
    
    Returns a list of role summaries with basic metadata.
    """
    if scanner is None:
        raise HTTPException(status_code=500, detail="Role scanner not initialized")
    
    return scanner.to_list()


@router.get("/refresh")
async def refresh_roles(user: str = Depends(get_current_user)):
    """
    Refresh the roles list by rescanning the roles directory.
    """
    if scanner is None:
        raise HTTPException(status_code=500, detail="Role scanner not initialized")
    
    scanner.refresh()
    return {"status": "success", "message": "Roles refreshed", "count": len(scanner.roles)}


@router.get("/{role_name}", response_model=RoleDetail)
async def get_role(role_name: str, user: str = Depends(get_current_user)):
    """
    Get detailed information about a specific role.
    
    Args:
        role_name: The name of the role to retrieve
        
    Returns:
        Full role detail including variables, handlers, and tasks
    """
    if scanner is None:
        raise HTTPException(status_code=500, detail="Role scanner not initialized")
    
    role = scanner.get_role(role_name)
    if not role:
        raise HTTPException(status_code=404, detail=f"Role '{role_name}' not found")
    
    return role.to_dict()
