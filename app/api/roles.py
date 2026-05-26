"""
Roles API endpoints.
Handles role discovery and metadata retrieval.
"""

from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel
import os
import shutil
import datetime
import re
import yaml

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


def _roles_backup_dir() -> str:
    """Return absolute path to .backup directory inside roles."""
    return os.path.join(_roles_dir(), '.backup')


def _role_schema_path(role_name: str) -> str:
    """Return ui_schema.yml path for role."""
    return os.path.join(_roles_dir(), role_name, 'ui_schema.yml')


def _load_schema(schema_file: str) -> Dict[str, Any]:
    if not os.path.isfile(schema_file):
        return {}
    with open(schema_file, 'r', encoding='utf-8') as f:
        raw = yaml.safe_load(f.read())
    return raw if isinstance(raw, dict) else {}


def _write_schema(schema_file: str, schema: Dict[str, Any]) -> None:
    with open(schema_file, 'w', encoding='utf-8') as f:
        yaml.safe_dump(schema, f, sort_keys=False, allow_unicode=False)


def _set_role_deleted_flag(role_name: str, is_deleted: bool) -> None:
    role_dir = os.path.join(_roles_dir(), role_name)
    if not os.path.isdir(role_dir):
        raise HTTPException(status_code=404, detail="Role not found")

    schema_file = _role_schema_path(role_name)
    schema = _load_schema(schema_file)
    schema['deleted'] = bool(is_deleted)
    schema['is_deleted'] = bool(is_deleted)
    _write_schema(schema_file, schema)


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


@router.get("/deleted")
async def list_deleted_roles(user: str = Depends(get_current_user)):
    """List roles hidden via ui_schema deleted flag."""
    if scanner is None:
        raise HTTPException(status_code=500, detail="Role scanner not initialized")

    deleted = []
    for role in scanner.roles.values():
        if getattr(role, 'is_deleted', False):
            deleted.append(role.name)
    return sorted(deleted)


@router.get("/backups")
async def list_role_backups(user: str = Depends(get_current_user)):
    """List all soft-deleted role backups from roles/.backup."""
    backup_dir = _roles_backup_dir()
    if not os.path.isdir(backup_dir):
        return []
    entries = sorted(os.listdir(backup_dir), reverse=True)
    return [e for e in entries if os.path.isdir(os.path.join(backup_dir, e))]


@router.post("/backups/{backup_name}/restore", dependencies=[Depends(require_feature("settings_backups"))])
async def restore_role_backup(backup_name: str, user: str = Depends(get_current_user)):
    """Restore a soft-deleted role from roles/.backup."""
    backup_dir = _roles_backup_dir()
    backup_path = os.path.join(backup_dir, backup_name)
    if not os.path.isdir(backup_path):
        raise HTTPException(status_code=404, detail="Role backup not found")

    original_name = '_'.join(backup_name.split('_')[:-2]) if backup_name.count('_') >= 2 else backup_name
    restore_path = os.path.join(_roles_dir(), original_name)
    if os.path.exists(restore_path):
        raise HTTPException(status_code=409, detail=f"Role '{original_name}' already exists. Rename or remove it first.")

    shutil.move(backup_path, restore_path)
    _set_role_deleted_flag(original_name, False)
    if scanner:
        scanner.refresh()
    return {"message": f"Role restored to {restore_path}"}


@router.post("/{role_name}/delete")
async def soft_delete_role(role_name: str, user: str = Depends(get_current_user)):
    """Soft delete role by marking deleted in role ui_schema.yml."""
    _set_role_deleted_flag(role_name, True)
    if scanner:
        scanner.refresh()
    return {"message": f"Role '{role_name}' hidden from UI"}


@router.delete("/{role_name}")
async def soft_delete_role_alias(role_name: str, user: str = Depends(get_current_user)):
    """DELETE alias for role soft delete used by existing UI."""
    return await soft_delete_role(role_name, user)


@router.post("/{role_name}/restore")
async def restore_deleted_role(role_name: str, user: str = Depends(get_current_user)):
    """Restore ui-Deleted Role by clearing deleted marker in ui_schema.yml."""
    _set_role_deleted_flag(role_name, False)
    if scanner:
        scanner.refresh()
    return {"message": f"Role '{role_name}' restored in UI"}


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
