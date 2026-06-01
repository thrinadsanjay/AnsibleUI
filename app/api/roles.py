"""
Roles API endpoints.
Handles role discovery and metadata retrieval.
"""

from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException, Depends, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
import os
import shutil
import datetime
import re
import yaml
import pathlib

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


_HIDDEN_PARTS = {'.backup', '.git'}
_EDIT_BLOCKLIST = {'ui_schema.yml', 'ui_schema.yaml', 'ui_schema_syntax.yml'}


def _role_root(name: str) -> pathlib.Path:
    """Return the resolved root directory for one role."""
    root = pathlib.Path(_roles_dir()) / name
    if not root.is_dir():
        raise HTTPException(status_code=404, detail="Role not found")
    return root.resolve()


def _is_visible_editor_path(relative_path: pathlib.Path) -> bool:
    """Allow only visible non-schema files to be shown in the editor."""
    parts = relative_path.parts
    if not parts:
        return False
    if any(part.startswith('.') for part in parts):
        return False
    if any(part in _HIDDEN_PARTS for part in parts):
        return False
    if relative_path.name.lower() in _EDIT_BLOCKLIST:
        return False
    return True


def _resolve_role_file_path(role_name: str, relative_file_path: str, *, allow_create: bool = False) -> pathlib.Path:
    """Resolve and validate a relative role file path."""
    return _resolve_role_editor_path(role_name, relative_file_path, allow_create=allow_create)


class FileContentRequest(BaseModel):
    """Request body for saving or creating a text file."""
    path: str
    content: str = ""


class FileValidationRequest(BaseModel):
    """Request body for validating one editable text file."""
    path: str
    content: str = ""


class FilePathRequest(BaseModel):
    """Request body for operations that target one editor path."""
    path: str


class FileRenameRequest(BaseModel):
    """Request body for renaming an editor path."""
    old_path: str
    new_path: str


def _normalize_visible_relative_path(relative_file_path: str) -> pathlib.Path:
    """Normalize one relative editor path and reject hidden/schema targets."""
    relative_text = (relative_file_path or "").strip().replace("\\", "/")
    if not relative_text:
        raise HTTPException(status_code=400, detail="File path is required")

    relative_path = pathlib.Path(relative_text)
    if relative_path.is_absolute() or ".." in relative_path.parts:
        raise HTTPException(status_code=400, detail="Invalid file path")
    if not _is_visible_editor_path(relative_path):
        raise HTTPException(status_code=403, detail="This path is not available in the editor")

    return relative_path


def _resolve_role_editor_path(
    role_name: str,
    relative_file_path: str,
    *,
    allow_create: bool = False,
    allow_directory: bool = False,
    expect_directory: bool = False,
) -> pathlib.Path:
    """Resolve and validate a visible role editor path for a file or folder."""
    relative_path = _normalize_visible_relative_path(relative_file_path)
    root = _role_root(role_name)
    target = (root / relative_path).resolve()

    try:
        target.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid file path") from exc

    if allow_create:
        return target

    if expect_directory:
        if not target.is_dir():
            raise HTTPException(status_code=404, detail="Folder not found")
        return target

    if allow_directory and target.is_dir():
        return target

    if not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")

    return target


def _list_editor_files(root: pathlib.Path) -> List[Dict[str, Any]]:
    """List visible editable files under one role directory."""
    files: List[Dict[str, Any]] = []
    for item in sorted(root.rglob("*")):
        if not item.is_file():
            continue
        rel_path = item.relative_to(root)
        if not _is_visible_editor_path(rel_path):
            continue
        stat = item.stat()
        files.append({
            "path": str(rel_path).replace("\\", "/"),
            "name": item.name,
            "size": stat.st_size,
            "modified_at": datetime.datetime.fromtimestamp(stat.st_mtime).isoformat(),
        })
    return files


def _validate_text_file(relative_path: str, content: str) -> Dict[str, Any]:
    """Validate text content based on file extension."""
    suffix = pathlib.Path(relative_path).suffix.lower()

    if suffix in {'.yml', '.yaml'}:
        try:
            yaml.safe_load(content or "")
            return {"valid": True, "language": "yaml", "errors": []}
        except yaml.YAMLError as exc:
            mark = getattr(exc, 'problem_mark', None)
            line = getattr(mark, 'line', 0) + 1 if mark else 1
            column = getattr(mark, 'column', 0) + 1 if mark else 1
            return {
                "valid": False,
                "language": "yaml",
                "errors": [{
                    "message": str(exc),
                    "line": line,
                    "column": column,
                    "end_line": line,
                    "end_column": column + 1,
                    "severity": "error",
                }],
            }

    if suffix == '.json':
        import json
        try:
            json.loads(content or "")
            return {"valid": True, "language": "json", "errors": []}
        except json.JSONDecodeError as exc:
            return {
                "valid": False,
                "language": "json",
                "errors": [{
                    "message": exc.msg,
                    "line": exc.lineno,
                    "column": exc.colno,
                    "end_line": exc.lineno,
                    "end_column": exc.colno + 1,
                    "severity": "error",
                }],
            }

    return {"valid": True, "language": "text", "errors": []}


@router.get("", response_model=List[RoleSummary])
async def list_roles(user: str = Depends(get_current_user)):
    """
    List all available roles.
    
    Returns a list of role summaries with basic metadata.
    """
    if scanner is None:
        raise HTTPException(status_code=500, detail="Role scanner not initialized")
    
    return scanner.to_list()


@router.get("/list", response_model=List[RoleSummary])
async def list_roles_legacy(user: str = Depends(get_current_user)):
    """Backward-compatible alias used by older navigation code."""
    return await list_roles(user)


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


@router.get("/{role_name}/files")
async def list_role_files(role_name: str, user: str = Depends(get_current_user)):
    """List editable files for a role, excluding schema and hidden files."""
    return {"files": _list_editor_files(_role_root(role_name))}


@router.get("/{role_name}/files/content", response_class=PlainTextResponse)
async def get_role_file_content(
    role_name: str,
    path: str = Query(..., description="Relative file path inside the role directory"),
    user: str = Depends(get_current_user),
):
    """Read one editable role file as UTF-8 text."""
    file_path = _resolve_role_file_path(role_name, path)
    try:
        return file_path.read_text(encoding='utf-8')
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="This file is not a UTF-8 text file") from exc


@router.post("/{role_name}/files/content")
async def save_role_file_content(
    role_name: str,
    payload: FileContentRequest,
    user: str = Depends(get_current_user),
):
    """Create or update one editable role file as UTF-8 text."""
    file_path = _resolve_role_file_path(role_name, payload.path, allow_create=True)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(payload.content, encoding='utf-8')

    if scanner:
        scanner.refresh()

    return {
        "message": "File saved successfully",
        "path": str(file_path.relative_to(_role_root(role_name))).replace("\\", "/"),
    }


@router.post("/{role_name}/files/validate")
async def validate_role_file_content(
    role_name: str,
    payload: FileValidationRequest,
    user: str = Depends(get_current_user),
):
    """Validate one editable role file without saving it."""
    file_path = _resolve_role_file_path(role_name, payload.path, allow_create=True)
    root = _role_root(role_name)
    relative_path = str(file_path.relative_to(root)).replace("\\", "/")
    return _validate_text_file(relative_path, payload.content)


@router.post("/{role_name}/files/folder")
async def create_role_folder(
    role_name: str,
    payload: FilePathRequest,
    user: str = Depends(get_current_user),
):
    """Create one visible folder inside the role editor root."""
    folder_path = _resolve_role_editor_path(role_name, payload.path, allow_create=True, expect_directory=True)
    if folder_path.exists() and not folder_path.is_dir():
        raise HTTPException(status_code=409, detail="A file already exists at this path")

    folder_path.mkdir(parents=True, exist_ok=True)

    if scanner:
        scanner.refresh()

    return {
        "message": "Folder created successfully",
        "path": str(folder_path.relative_to(_role_root(role_name))).replace("\\", "/"),
    }


@router.post("/{role_name}/files/rename")
async def rename_role_path(
    role_name: str,
    payload: FileRenameRequest,
    user: str = Depends(get_current_user),
):
    """Rename one visible file or folder inside a role."""
    source_path = _resolve_role_editor_path(role_name, payload.old_path, allow_directory=True)
    target_path = _resolve_role_editor_path(role_name, payload.new_path, allow_create=True)

    if target_path.exists():
        raise HTTPException(status_code=409, detail="A file or folder already exists at the new path")

    target_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.rename(target_path)

    if scanner:
        scanner.refresh()

    return {
        "message": "Path renamed successfully",
        "path": str(target_path.relative_to(_role_root(role_name))).replace("\\", "/"),
    }


@router.post("/{role_name}/files/delete")
async def delete_role_path(
    role_name: str,
    payload: FilePathRequest,
    user: str = Depends(get_current_user),
):
    """Delete one visible file or folder inside a role."""
    target_path = _resolve_role_editor_path(role_name, payload.path, allow_directory=True)

    if target_path.is_dir():
        shutil.rmtree(target_path)
    else:
        target_path.unlink()

    if scanner:
        scanner.refresh()

    return {"message": "Path deleted successfully"}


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
