"""
Roles API endpoints.
Handles role discovery and metadata retrieval.
"""

from typing import List, Optional
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel
import os
import shutil
import datetime
import re

from ..auth.middleware import get_current_user
from ..core.licensing import require_feature
from ..config import get_settings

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
    vars_count: int = 0
    handlers_count: int = 0
    tasks_count: int = 0
    templates_count: int = 0
    files_count: int = 0
    updated_at: Optional[str] = None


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


class CreateRoleRequest(BaseModel):
    """Request model for creating a new role."""
    name: str
    description: Optional[str] = "Auto-generated role"
    author: Optional[str] = "Ansible UI"


def _validate_name(name: str) -> str:
    """Validate and sanitize role name."""
    # Remove special characters, keep only alphanumeric, underscore, hyphen
    sanitized = re.sub(r'[^a-zA-Z0-9_-]', '', name)
    if not sanitized:
        raise HTTPException(status_code=400, detail="Invalid name: must contain alphanumeric characters")
    if sanitized != name:
        raise HTTPException(status_code=400, detail=f"Invalid name: contains special characters. Use: {sanitized}")
    return sanitized


def _template_dir() -> str:
    """Return absolute path to templates_ansible directory."""
    return os.path.join(os.path.dirname(os.path.dirname(__file__)), 'templates_ansible')


def _roles_dir() -> str:
    """Return absolute path to roles directory from settings."""
    return str(get_settings().roles_path)


def _render_template_file(template_path: str, context: dict) -> str:
    """Read template file and replace placeholders with context values."""
    with open(template_path, 'r', encoding='utf-8') as f:
        content = f.read()
    
    # Simple template replacement
    for key, value in context.items():
        content = content.replace(f"{{{{{key}}}}}", str(value))
    
    return content


def _create_from_template(template_type: str, target_path: str, name: str, description: str, author: str):
    """Create role from template."""
    template_dir = os.path.join(_template_dir(), template_type)
    
    if not os.path.exists(template_dir):
        raise HTTPException(status_code=500, detail=f"Template directory not found: {template_dir}")
    
    # Context for template rendering
    context = {
        "name": name,
        "description": description,
        "author": author,
        "date": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }
    
    # Create target directory
    os.makedirs(target_path, exist_ok=False)
    
    # Copy and render template files
    for root, dirs, files in os.walk(template_dir):
        # Calculate relative path from template_dir
        rel_path = os.path.relpath(root, template_dir)
        target_subdir = target_path if rel_path == '.' else os.path.join(target_path, rel_path)
        
        # Create subdirectories
        for dir_name in dirs:
            os.makedirs(os.path.join(target_subdir, dir_name), exist_ok=True)
        
        # Copy and render files
        for file_name in files:
            template_file = os.path.join(root, file_name)
            target_file = os.path.join(target_subdir, file_name)
            
            # Render template
            content = _render_template_file(template_file, context)
            
            # Write to target
            with open(target_file, 'w', encoding='utf-8') as f:
                f.write(content)


@router.get("", response_model=List[RoleSummary])
async def list_roles(user: str = Depends(get_current_user)):
    """
    List all available roles.
    
    Returns a list of role summaries with basic metadata.
    """
    if scanner is None:
        raise HTTPException(status_code=500, detail="Role scanner not initialized")
    
    return scanner.to_list()


@router.post("/create", dependencies=[Depends(require_feature("role_create"))])
async def create_role(request: CreateRoleRequest, user: str = Depends(get_current_user)):
    """
    Create a new role from template.
    
    Creates a complete role structure with:
    - tasks/main.yml (main task definitions)
    - defaults/main.yml (default variables)
    - vars/main.yml (role variables)
    - handlers/main.yml (event handlers)
    - README.md (documentation)
    """
    # Validate and sanitize name
    name = _validate_name(request.name)
    
    # Check if role already exists
    roles_dir = _roles_dir()
    target_path = os.path.join(roles_dir, name)
    
    if os.path.exists(target_path):
        raise HTTPException(status_code=409, detail=f"Role '{name}' already exists")
    
    try:
        # Create from template
        _create_from_template(
            template_type="role",
            target_path=target_path,
            name=name,
            description=request.description,
            author=request.author
        )
        
        # Refresh scanner to pick up new role
        if scanner:
            scanner.refresh()
        
        return {
            "message": f"Role '{name}' created successfully",
            "name": name,
            "path": target_path
        }
    
    except HTTPException:
        raise
    except Exception as e:
        # Cleanup on failure
        if os.path.exists(target_path):
            shutil.rmtree(target_path)
        raise HTTPException(status_code=500, detail=f"Failed to create role: {str(e)}")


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
