"""
Playbooks API endpoints.
Handles playbook discovery and schema retrieval.
"""

from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException, Depends, Request, Body, UploadFile, File, Form, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
import os
import shutil
import datetime
import yaml
import re
import pathlib

from ..auth.middleware import get_current_user
from ..core.licensing import require_feature
from ..core.playbook_mapping_sync import sync_scanned_playbook_mappings
from ..config import get_settings

router = APIRouter(prefix="/api/playbooks", tags=["playbooks"])

# Scanner instance will be set by main app
scanner = None


def set_scanner(s):
    """Set the scanner instance from main app."""
    global scanner
    scanner = s


def _playbooks_dir() -> str:
    """Return absolute path to playbooks directory from settings."""
    return str(get_settings().playbooks_path)


def _backup_dir() -> str:
    """Return absolute path to .backup directory inside playbooks."""
    return os.path.join(_playbooks_dir(), '.backup')


def _playbook_schema_path(playbook_name: str) -> str:
    """Return ui_schema.yml path for a playbook."""
    return os.path.join(_playbooks_dir(), playbook_name, 'ui_schema.yml')


def _load_schema(schema_file: str) -> Dict[str, Any]:
    """Load ui schema as a dictionary."""
    if not os.path.isfile(schema_file):
        return {}
    with open(schema_file, 'r', encoding='utf-8') as f:
        raw = yaml.safe_load(f.read())
    return raw if isinstance(raw, dict) else {}


def _write_schema(schema_file: str, schema: Dict[str, Any]) -> None:
    """Persist ui schema dictionary to disk."""
    with open(schema_file, 'w', encoding='utf-8') as f:
        yaml.safe_dump(schema, f, sort_keys=False, allow_unicode=False)


def _set_playbook_deleted_flag(playbook_name: str, is_deleted: bool) -> None:
    """Set deleted/is_deleted marker in ui_schema.yml."""
    pb_dir = os.path.join(_playbooks_dir(), playbook_name)
    if not os.path.isdir(pb_dir):
        raise HTTPException(status_code=404, detail="Playbook not found")

    schema_file = _playbook_schema_path(playbook_name)
    schema = _load_schema(schema_file)
    schema['deleted'] = bool(is_deleted)
    schema['is_deleted'] = bool(is_deleted)
    if 'fields' not in schema:
        schema['fields'] = []
    _write_schema(schema_file, schema)


class PlaybookSummary(BaseModel):
    """Playbook summary response model."""
    name: str
    description: Optional[str] = None
    has_schema: bool = False
    action_count: int = 0
    schema_app_name: Optional[str] = None
    schema_tags: List[str] = []


class PlaybookField(BaseModel):
    """Playbook form field model."""
    name: str
    type: str
    required: bool = False
    label: Optional[str] = None
    default: Optional[str] = None
    options: List[str] = []
    placeholder: Optional[str] = None
    description: Optional[str] = None
    accept: Optional[str] = None
    upload_destination_enabled: bool = False
    destination_dir: Optional[str] = None


class PlaybookAction(BaseModel):
    """Playbook action button model."""
    name: str
    label: str
    playbook_file: str
    icon: Optional[str] = None
    confirm: bool = False
    confirm_message: Optional[str] = None


class PlaybookSchema(BaseModel):
    """Full playbook schema response model."""
    name: str
    path: str
    description: Optional[str] = None
    fields: List[PlaybookField] = []
    actions: List[PlaybookAction] = []
    main_file: str = "main.yml"
    uploads_enabled: bool = False
    uploads_destination_dir: Optional[str] = None


class CreatePlaybookRequest(BaseModel):
    """Request model for creating a new playbook."""
    name: str
    description: Optional[str] = "Auto-generated playbook"
    author: Optional[str] = "Ansible UI"


def _validate_name(name: str) -> str:
    """Validate and sanitize playbook/role name."""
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


def _render_template_file(template_path: str, context: dict) -> str:
    """Read template file and replace placeholders with context values."""
    with open(template_path, 'r', encoding='utf-8') as f:
        content = f.read()
    
    # Simple template replacement
    for key, value in context.items():
        content = content.replace(f"{{{{{key}}}}}", str(value))
    
    return content


def _create_from_template(template_type: str, target_path: str, name: str, description: str, author: str):
    """Create playbook or role from template."""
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


def _playbook_root(name: str) -> pathlib.Path:
    """Return the resolved root directory for one playbook."""
    root = pathlib.Path(_playbooks_dir()) / name
    if not root.is_dir():
        raise HTTPException(status_code=404, detail="Playbook not found")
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


def _resolve_playbook_file_path(name: str, relative_file_path: str, *, allow_create: bool = False) -> pathlib.Path:
    """Resolve and validate a relative playbook file path."""
    return _resolve_playbook_editor_path(name, relative_file_path, allow_create=allow_create)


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


def _resolve_playbook_editor_path(
    name: str,
    relative_file_path: str,
    *,
    allow_create: bool = False,
    allow_directory: bool = False,
    expect_directory: bool = False,
) -> pathlib.Path:
    """Resolve and validate a visible playbook editor path for a file or folder."""
    relative_path = _normalize_visible_relative_path(relative_file_path)
    root = _playbook_root(name)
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
    """List visible editable files under one playbook directory."""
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


@router.get("", response_model=List[PlaybookSummary])
async def list_playbooks(user: str = Depends(get_current_user)):
    """
    List all available playbooks.
    
    Returns a list of playbook summaries with basic metadata.
    """
    if scanner is None:
        raise HTTPException(status_code=500, detail="Scanner not initialized")
    
    playbooks = scanner.get_all_playbooks()
    return playbooks


@router.post("/create", dependencies=[Depends(require_feature("playbook_create"))])
async def create_playbook(request: CreatePlaybookRequest, user: str = Depends(get_current_user)):
    """
    Create a new playbook from template.
    
    Creates a complete playbook structure with:
    - main.yml (main playbook file)
    - ui_schema.yml (comprehensive form schema)
    - vars.yml (default variables)
    - README.md (documentation)
    """
    # Validate and sanitize name
    name = _validate_name(request.name)
    
    # Check if playbook already exists
    playbooks_dir = _playbooks_dir()
    target_path = os.path.join(playbooks_dir, name)
    
    if os.path.exists(target_path):
        raise HTTPException(status_code=409, detail=f"Playbook '{name}' already exists")
    
    try:
        # Create from template
        _create_from_template(
            template_type="playbook",
            target_path=target_path,
            name=name,
            description=request.description,
            author=request.author
        )
        
        # Refresh scanner to pick up new playbook
        if scanner:
            scanner.refresh()
        
        return {
            "message": f"Playbook '{name}' created successfully",
            "name": name,
            "path": target_path
        }
    
    except HTTPException:
        raise
    except Exception as e:
        # Cleanup on failure
        if os.path.exists(target_path):
            shutil.rmtree(target_path)
        raise HTTPException(status_code=500, detail=f"Failed to create playbook: {str(e)}")


@router.get("/refresh")
async def refresh_playbooks(user: str = Depends(get_current_user)):
    """
    Refresh the playbook list by rescanning the directory.
    """
    if scanner is None:
        raise HTTPException(status_code=500, detail="Scanner not initialized")
    
    scanner.refresh()
    mapping_sync = sync_scanned_playbook_mappings(scanner)
    playbooks = scanner.get_all_playbooks()
    
    return {
        "message": "Playbooks refreshed",
        "count": len(playbooks),
        "mapping_sync": mapping_sync,
    }


# ── Static routes BEFORE /{name} to prevent route shadowing ──────────────────

@router.get("/backups")
async def list_backups(user: str = Depends(get_current_user)):
    """List all soft-deleted playbook backups."""
    backup_dir = _backup_dir()
    if not os.path.isdir(backup_dir):
        return []
    entries = sorted(os.listdir(backup_dir), reverse=True)
    return [e for e in entries if os.path.isdir(os.path.join(backup_dir, e))]


@router.get("/deleted")
async def list_deleted_playbooks(user: str = Depends(get_current_user)):
    """List playbooks hidden via ui_schema deleted flag."""
    if scanner is None:
        raise HTTPException(status_code=500, detail="Scanner not initialized")

    deleted = []
    for pb in scanner.playbooks.values():
        if getattr(pb, 'is_deleted', False):
            deleted.append(pb.name)

    return sorted(deleted)


@router.post("/backups/{backup_name}/restore", dependencies=[Depends(require_feature("settings_backups"))])
async def restore_backup(backup_name: str, user: str = Depends(get_current_user)):
    """Restore a soft-deleted playbook from backup."""
    backup_dir = _backup_dir()
    backup_path = os.path.join(backup_dir, backup_name)
    if not os.path.isdir(backup_path):
        raise HTTPException(status_code=404, detail="Backup not found")
    # Original name = strip trailing _YYYYMMDD_HHMMSS
    original_name = '_'.join(backup_name.split('_')[:-2]) if backup_name.count('_') >= 2 else backup_name
    restore_path = os.path.join(_playbooks_dir(), original_name)
    if os.path.exists(restore_path):
        raise HTTPException(status_code=409, detail=f"Playbook '{original_name}' already exists. Rename or delete it first.")
    shutil.move(backup_path, restore_path)
    _set_playbook_deleted_flag(original_name, False)
    if scanner:
        scanner.refresh()
    return {"message": f"Restored to {restore_path}"}


# ── Dynamic /{name} routes ────────────────────────────────────────────────────

@router.get("/{name}", response_model=PlaybookSchema)
async def get_playbook_schema(name: str, user: str = Depends(get_current_user)):
    """
    Get the full schema for a specific playbook.
    
    Returns the playbook metadata including form fields and action buttons.
    """
    if scanner is None:
        raise HTTPException(status_code=500, detail="Scanner not initialized")
    
    schema = scanner.get_playbook_schema(name)
    
    if schema is None:
        raise HTTPException(
            status_code=404,
            detail=f"Playbook '{name}' not found"
        )
    
    return schema


@router.get("/{name}/raw", response_class=PlainTextResponse)
async def get_playbook_raw(name: str, user: str = Depends(get_current_user)):
    """Get raw YAML for playbook main.yml."""
    pb_dir = os.path.join(_playbooks_dir(), name)
    main_yml = os.path.join(pb_dir, 'main.yml')
    if not os.path.isfile(main_yml):
        raise HTTPException(status_code=404, detail="main.yml not found")
    with open(main_yml, 'r', encoding='utf-8') as f:
        return f.read()


@router.post("/{name}/raw", dependencies=[Depends(require_feature("playbook_edit"))])
async def save_playbook_raw(name: str, body: str = Body(..., media_type='text/yaml'), user: str = Depends(get_current_user)):
    """Save raw YAML for playbook main.yml (with validation)."""
    try:
        yaml.safe_load(body)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"YAML validation error: {e}")
    pb_dir = os.path.join(_playbooks_dir(), name)
    main_yml = os.path.join(pb_dir, 'main.yml')
    if not os.path.isfile(main_yml):
        raise HTTPException(status_code=404, detail="main.yml not found")
    with open(main_yml, 'w', encoding='utf-8') as f:
        f.write(body)
    return {"message": "Playbook saved"}


@router.get("/{name}/files")
async def list_playbook_files(name: str, user: str = Depends(get_current_user)):
    """List editable files for a playbook, excluding schema and hidden files."""
    return {"files": _list_editor_files(_playbook_root(name))}


@router.get("/{name}/files/content", response_class=PlainTextResponse)
async def get_playbook_file_content(
    name: str,
    path: str = Query(..., description="Relative file path inside the playbook directory"),
    user: str = Depends(get_current_user),
):
    """Read one editable playbook file as UTF-8 text."""
    file_path = _resolve_playbook_file_path(name, path)
    try:
        return file_path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="This file is not a UTF-8 text file") from exc


@router.post("/{name}/files/content", dependencies=[Depends(require_feature("playbook_edit"))])
async def save_playbook_file_content(
    name: str,
    payload: FileContentRequest,
    user: str = Depends(get_current_user),
):
    """Create or update one editable playbook file as UTF-8 text."""
    file_path = _resolve_playbook_file_path(name, payload.path, allow_create=True)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(payload.content, encoding="utf-8")

    if scanner:
        scanner.refresh()

    return {
        "message": "File saved successfully",
        "path": str(file_path.relative_to(_playbook_root(name))).replace("\\", "/"),
    }


@router.post("/{name}/files/validate")
async def validate_playbook_file_content(
    name: str,
    payload: FileValidationRequest,
    user: str = Depends(get_current_user),
):
    """Validate one editable playbook file without saving it."""
    file_path = _resolve_playbook_file_path(name, payload.path, allow_create=True)
    root = _playbook_root(name)
    relative_path = str(file_path.relative_to(root)).replace("\\", "/")
    return _validate_text_file(relative_path, payload.content)


@router.post("/{name}/files/folder", dependencies=[Depends(require_feature("playbook_edit"))])
async def create_playbook_folder(
    name: str,
    payload: FilePathRequest,
    user: str = Depends(get_current_user),
):
    """Create one visible folder inside the playbook editor root."""
    folder_path = _resolve_playbook_editor_path(name, payload.path, allow_create=True, expect_directory=True)
    if folder_path.exists() and not folder_path.is_dir():
        raise HTTPException(status_code=409, detail="A file already exists at this path")

    folder_path.mkdir(parents=True, exist_ok=True)

    if scanner:
        scanner.refresh()

    return {
        "message": "Folder created successfully",
        "path": str(folder_path.relative_to(_playbook_root(name))).replace("\\", "/"),
    }


@router.post("/{name}/files/rename", dependencies=[Depends(require_feature("playbook_edit"))])
async def rename_playbook_path(
    name: str,
    payload: FileRenameRequest,
    user: str = Depends(get_current_user),
):
    """Rename one visible file or folder inside a playbook."""
    source_path = _resolve_playbook_editor_path(name, payload.old_path, allow_directory=True)
    target_path = _resolve_playbook_editor_path(name, payload.new_path, allow_create=True)

    if target_path.exists():
        raise HTTPException(status_code=409, detail="A file or folder already exists at the new path")

    target_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.rename(target_path)

    if scanner:
        scanner.refresh()

    return {
        "message": "Path renamed successfully",
        "path": str(target_path.relative_to(_playbook_root(name))).replace("\\", "/"),
    }


@router.post("/{name}/files/delete", dependencies=[Depends(require_feature("playbook_edit"))])
async def delete_playbook_path(
    name: str,
    payload: FilePathRequest,
    user: str = Depends(get_current_user),
):
    """Delete one visible file or folder inside a playbook."""
    target_path = _resolve_playbook_editor_path(name, payload.path, allow_directory=True)

    if target_path.is_dir():
        shutil.rmtree(target_path)
    else:
        target_path.unlink()

    if scanner:
        scanner.refresh()

    return {"message": "Path deleted successfully"}


@router.get("/{name}/variables")
async def detect_playbook_variables(name: str, user: str = Depends(get_current_user)):
    """Scan playbook and extract all variables."""
    pb_dir = os.path.join(_playbooks_dir(), name)
    main_yml = os.path.join(pb_dir, 'main.yml')
    
    if not os.path.isfile(main_yml):
        raise HTTPException(status_code=404, detail="main.yml not found")
    
    try:
        with open(main_yml, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Parse YAML
        playbook_data = yaml.safe_load(content)
        
        # Detect variables
        variables = _extract_variables_from_playbook(content, playbook_data)
        
        return {
            "variables": sorted(list(variables)),
            "count": len(variables)
        }
    
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to parse playbook: {str(e)}")


@router.get("/{name}/ui_schema", response_class=PlainTextResponse)
async def get_ui_schema(name: str, user: str = Depends(get_current_user)):
    """Get raw ui_schema.yml content."""
    pb_dir = os.path.join(_playbooks_dir(), name)
    schema_file = os.path.join(pb_dir, 'ui_schema.yml')
    
    if not os.path.isfile(schema_file):
        # Return empty schema if doesn't exist
        return "# UI Schema\n# Use the Schema Builder to generate fields\n\nfields: []\n"
    
    with open(schema_file, 'r', encoding='utf-8') as f:
        return f.read()


@router.post("/{name}/ui_schema", dependencies=[Depends(require_feature("playbook_edit"))])
async def save_ui_schema(name: str, body: str = Body(..., media_type='text/yaml'), user: str = Depends(get_current_user)):
    """Save ui_schema.yml with backup."""
    pb_dir = os.path.join(_playbooks_dir(), name)
    schema_file = os.path.join(pb_dir, 'ui_schema.yml')
    
    # Validate YAML
    try:
        new_schema = yaml.safe_load(body)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid YAML: {str(e)}")
    if not isinstance(new_schema, dict):
        raise HTTPException(status_code=400, detail="The schema must be a YAML mapping")

    # The Schema Builder only sends fields and upload settings. Keep any other
    # top-level blocks of the existing file (metadata, ai_configuration, …).
    if os.path.isfile(schema_file):
        try:
            with open(schema_file, 'r', encoding='utf-8') as f:
                old_schema = yaml.safe_load(f.read()) or {}
        except (OSError, yaml.YAMLError):
            old_schema = {}
        if isinstance(old_schema, dict):
            kept = {k: v for k, v in old_schema.items() if k not in new_schema}
            if kept:
                body = body.rstrip('\n') + '\n\n# Preserved from the previous schema\n' + yaml.safe_dump(
                    kept, sort_keys=False, allow_unicode=True, default_flow_style=False)

    # Create backup if file exists
    if os.path.isfile(schema_file):
        backup_dir = os.path.join(pb_dir, '.backup')
        os.makedirs(backup_dir, exist_ok=True)
        timestamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        backup_file = os.path.join(backup_dir, f"ui_schema_{timestamp}.yml")
        shutil.copy2(schema_file, backup_file)
    
    # Save new content
    with open(schema_file, 'w', encoding='utf-8') as f:
        f.write(body)
    
    # Refresh scanner to pick up changes
    if scanner:
        scanner.refresh()
    
    return {"message": "UI Schema saved successfully"}


@router.get("/{name}/ui_schema/parsed")
async def get_ui_schema_parsed(name: str, user: str = Depends(get_current_user)):
    """Return existing ui_schema.yml fields as a JSON list ready for the Schema Builder."""
    pb_dir = os.path.join(_playbooks_dir(), name)
    schema_file = os.path.join(pb_dir, 'ui_schema.yml')

    existing_fields = []
    uploads_enabled = False
    uploads_destination_dir = None
    uploads_allowed_tags = []
    if os.path.isfile(schema_file):
        try:
            with open(schema_file, 'r', encoding='utf-8') as f:
                raw = yaml.safe_load(f.read()) or {}
        except yaml.YAMLError:
            raw = {}
        uploads_cfg = raw.get('uploads') if isinstance(raw.get('uploads'), dict) else {}
        uploads_enabled = bool(raw.get('uploads_enabled', uploads_cfg.get('enabled', False)))
        uploads_destination_dir = raw.get('uploads_destination_dir') or uploads_cfg.get('destination_dir')
        raw_upload_tags = raw.get('uploads_allowed_tags', uploads_cfg.get('tags', []))
        if isinstance(raw_upload_tags, list):
            uploads_allowed_tags = [str(t).strip() for t in raw_upload_tags if str(t).strip()]
        elif isinstance(raw_upload_tags, str):
            uploads_allowed_tags = [t.strip() for t in raw_upload_tags.split(',') if t.strip()]
        else:
            uploads_allowed_tags = []
        for field in raw.get('fields', []):
            if field.get('type') == 'file':
                uploads_enabled = True
                if not uploads_destination_dir:
                    uploads_destination_dir = field.get('destination_dir')
                continue
            field = field.copy()
            field.setdefault('status', 'existing')
            field.setdefault('source', 'manual')
            field['advanced'] = False
            existing_fields.append(field)
        for field in raw.get('advanced_fields', []):
            if field.get('type') == 'file':
                uploads_enabled = True
                if not uploads_destination_dir:
                    uploads_destination_dir = field.get('destination_dir')
                continue
            field = field.copy()
            field.setdefault('status', 'existing')
            field.setdefault('source', 'manual')
            field['advanced'] = True
            existing_fields.append(field)

    # Ensure target_hosts system field is always first
    existing_fields = [f for f in existing_fields if f.get('name') != 'target_hosts']
    existing_fields.insert(0, {
        'name': 'target_hosts',
        'type': 'text',
        'label': 'Target Hosts',
        'description': (
            'Hosts or groups to execute this playbook against. '
            'Populated automatically from the host picker in Ansible UI. '
            'Manual runs: supply -e "target_hosts=hostname_or_group".'
        ),
        'required': True,
        'protected': True,
        'status': 'existing',
        'source': 'system',
        'advanced': False,
    })

    return {
        "fields": existing_fields,
        "uploads_enabled": uploads_enabled,
        "uploads_destination_dir": uploads_destination_dir,
        "uploads_allowed_tags": uploads_allowed_tags,
    }


# ---------------------------------------------------------------------------
# File upload
# ---------------------------------------------------------------------------
_ALLOWED_UPLOAD_EXTENSIONS = {
    '.txt', '.csv', '.json', '.yaml', '.yml', '.xml', '.conf', '.cfg',
    '.pem', '.crt', '.cer', '.key', '.pub',
    '.sh', '.py', '.ini', '.env',
    '.zip', '.tar', '.gz', '.tgz',
    '.pdf', '.docx', '.xlsx',
}
_MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB


def _resolve_upload_dir(pb_dir: pathlib.Path, destination_dir: Optional[str]) -> pathlib.Path:
    """Resolve the target upload directory for a playbook file field."""
    if destination_dir and destination_dir.strip():
        raw_destination = destination_dir.strip()
        candidate = pathlib.Path(raw_destination)
        if not candidate.is_absolute():
            candidate = (pb_dir / raw_destination).resolve()
        else:
            candidate = candidate.resolve()
        return candidate

    return (pb_dir / "uploads").resolve()


def _validate_upload_file(file: UploadFile) -> str:
    """Validate file extension and return a safe filename."""
    suffix = pathlib.Path(file.filename or "").suffix.lower()
    if suffix not in _ALLOWED_UPLOAD_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"File type '{suffix}' is not allowed. Allowed: {', '.join(sorted(_ALLOWED_UPLOAD_EXTENSIONS))}"
        )

    safe_name = re.sub(r'[^\w.\-]', '_', pathlib.Path(file.filename or '').name)
    if not safe_name or safe_name.startswith('.'):
        safe_name = f"upload_{safe_name or 'file'}"
    return safe_name


async def _save_uploaded_file(
    file: UploadFile,
    pb_dir: pathlib.Path,
    uploads_dir: pathlib.Path,
) -> dict:
    """Persist one uploaded file and return metadata."""
    safe_name = _validate_upload_file(file)
    dest = uploads_dir / safe_name
    size = 0
    try:
        with open(dest, "wb") as out:
            while chunk := await file.read(64 * 1024):
                size += len(chunk)
                if size > _MAX_UPLOAD_BYTES:
                    out.close()
                    dest.unlink(missing_ok=True)
                    raise HTTPException(status_code=413, detail="One of the files exceeds the maximum size of 50 MB")
                out.write(chunk)
    finally:
        await file.close()

    try:
        relative_path = str(dest.relative_to(pb_dir)).replace('\\', '/')
    except ValueError:
        relative_path = str(dest)

    return {
        "filename": safe_name,
        "size": size,
        "path": str(dest),
        "relative_path": relative_path,
    }


@router.post("/{name}/upload-file")
async def upload_playbook_file(
    name: str,
    file: UploadFile = File(...),
    destination_dir: Optional[str] = Form(None),
    user: str = Depends(get_current_user),
):
    """Backward-compatible single-file upload endpoint."""
    pb_dir = pathlib.Path(_playbooks_dir()) / name
    if not pb_dir.is_dir():
        raise HTTPException(status_code=404, detail="Playbook not found")

    uploads_dir = _resolve_upload_dir(pb_dir, destination_dir)
    uploads_dir.mkdir(parents=True, exist_ok=True)

    result = await _save_uploaded_file(file, pb_dir, uploads_dir)
    return {
        **result,
        "upload_dir": str(uploads_dir),
    }


@router.post("/{name}/upload-files")
async def upload_playbook_files(
    name: str,
    files: List[UploadFile] = File(...),
    destination_dir: Optional[str] = Form(None),
    user: str = Depends(get_current_user),
):
    """
    Upload one or more files into a playbook-specific destination directory.
    Returns filenames, absolute paths, and the resolved upload directory.
    """
    pb_dir = pathlib.Path(_playbooks_dir()) / name
    if not pb_dir.is_dir():
        raise HTTPException(status_code=404, detail="Playbook not found")

    if not files:
        raise HTTPException(status_code=400, detail="No files provided")

    uploads_dir = _resolve_upload_dir(pb_dir, destination_dir)
    uploads_dir.mkdir(parents=True, exist_ok=True)

    uploaded = []

    for file in files:
        uploaded.append(await _save_uploaded_file(file, pb_dir, uploads_dir))

    return {
        "upload_dir": str(uploads_dir),
        "files": uploaded,
    }


@router.post("/{name}/generate-schema")
async def generate_ui_schema(name: str, user: str = Depends(get_current_user)):
    """Generate ui_schema.yml from detected playbook variables."""
    pb_dir = os.path.join(_playbooks_dir(), name)
    main_yml = os.path.join(pb_dir, 'main.yml')
    schema_file = os.path.join(pb_dir, 'ui_schema.yml')
    
    if not os.path.isfile(main_yml):
        raise HTTPException(status_code=404, detail="main.yml not found")
    
    try:
        # Read playbook
        with open(main_yml, 'r', encoding='utf-8') as f:
            content = f.read()
        playbook_data = yaml.safe_load(content)
        
        # Detect variables with source tracking
        detected_vars = _extract_all_variables(pb_dir, content, playbook_data)
        
        # Load existing schema if it exists
        existing_schema = {}
        existing_vars = {}
        uploads_enabled = False
        uploads_destination_dir = None
        uploads_allowed_tags = []
        if os.path.isfile(schema_file):
            try:
                with open(schema_file, 'r', encoding='utf-8') as f:
                    existing_schema = yaml.safe_load(f.read()) or {}
            except yaml.YAMLError:
                existing_schema = {}

            uploads_cfg = existing_schema.get('uploads') if isinstance(existing_schema.get('uploads'), dict) else {}
            uploads_enabled = bool(existing_schema.get('uploads_enabled', uploads_cfg.get('enabled', False)))
            uploads_destination_dir = existing_schema.get('uploads_destination_dir') or uploads_cfg.get('destination_dir')
            raw_upload_tags = existing_schema.get('uploads_allowed_tags', uploads_cfg.get('tags', []))
            if isinstance(raw_upload_tags, list):
                uploads_allowed_tags = [str(t).strip() for t in raw_upload_tags if str(t).strip()]
            elif isinstance(raw_upload_tags, str):
                uploads_allowed_tags = [t.strip() for t in raw_upload_tags.split(',') if t.strip()]
            else:
                uploads_allowed_tags = []
            # Index existing fields by name
            for field in existing_schema.get('fields', []):
                if field.get('type') == 'file':
                    uploads_enabled = True
                    if not uploads_destination_dir:
                        uploads_destination_dir = field.get('destination_dir')
                    continue
                existing_vars[field.get('name')] = field
            for field in existing_schema.get('advanced_fields', []):
                if field.get('type') == 'file':
                    uploads_enabled = True
                    if not uploads_destination_dir:
                        uploads_destination_dir = field.get('destination_dir')
                    continue
                existing_vars[field.get('name')] = {**field, 'advanced': True}
        
        # Build schema data with status and source
        schema_data = []
        for var_name, var_info in detected_vars.items():
            if var_name in existing_vars:
                # Existing variable — preserve ALL user settings (required, advanced, label, etc.)
                field = existing_vars[var_name].copy()
                field['status'] = 'existing'
                field['source'] = var_info['source']
                if var_info.get('default') is not None:
                    field['detected_default'] = var_info['default']
            else:
                # Truly new variable not yet in the saved schema
                field = {
                    'name': var_name,
                    'type': _infer_field_type(var_info.get('raw_default')),
                    'label': _variable_to_label(var_name),
                    'required': False,
                    'status': 'new',
                    'source': var_info['source']
                }
                if var_info.get('default') is not None:
                    field['detected_default'] = var_info['default']
                    field['default'] = var_info['default']
                    if isinstance(var_info.get('raw_default'), list):
                        field['type'] = 'select' if all(isinstance(x, str) for x in var_info['raw_default'][:5]) else 'textarea'
                        if field['type'] == 'select':
                            field['options'] = [str(x) for x in var_info['raw_default']]
                            field['default'] = ''
                    elif isinstance(var_info.get('raw_default'), dict):
                        field['type'] = 'textarea'
            schema_data.append(field)

        # Preserve manually-added fields that aren't detected from playbook vars.
        # Mark them 'existing' (not 'removed') so the user doesn't lose their work.
        for var_name, field in existing_vars.items():
            if var_name not in detected_vars:
                field = field.copy()
                # Keep as 'existing' — user added these intentionally
                field['status'] = 'existing'
                field.setdefault('source', 'manual')
                schema_data.append(field)

        # Always ensure target_hosts is present as the first protected field.
        # Remove any auto-detected copy so we control its definition.
        schema_data = [f for f in schema_data if f.get('name') != 'target_hosts']
        target_hosts_field = {
            'name': 'target_hosts',
            'type': 'text',
            'label': 'Target Hosts',
            'description': (
                'Hosts or groups to execute this playbook against. '
                'Populated automatically from the host picker in Ansible UI. '
                'Manual runs: supply -e "target_hosts=hostname_or_group".'
            ),
            'required': True,
            'protected': True,   # UI should not allow removing this field
            'status': 'existing' if 'target_hosts' in existing_vars else 'new',
            'source': 'system',
        }
        schema_data.insert(0, target_hosts_field)

        return {
            "schema": schema_data,
            "detected_count": len(detected_vars),
            "existing_count": len(existing_vars),
            "new_count": sum(1 for f in schema_data if f.get('status') == 'new'),
            "removed_count": sum(1 for f in schema_data if f.get('status') == 'removed'),
            "uploads_enabled": uploads_enabled,
            "uploads_destination_dir": uploads_destination_dir,
            "uploads_allowed_tags": uploads_allowed_tags,
        }
    
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to generate schema: {str(e)}")


def _extract_all_variables(pb_dir: str, content: str, playbook_data: any) -> dict:
    """
    Extract all variables from playbook and roles with source tracking and default values.
    
    Priority Order (highest to lowest):
    1. Playbook vars (highest priority)
    2. Role vars
    3. Role defaults (lowest priority)
    
    Returns:
        dict: {var_name: {'source': str, 'default': any, 'priority': int}}
    """
    import logging
    logger = logging.getLogger(__name__)
    
    variables = {}  # {var_name: {'source': str, 'default': value, 'priority': int}}
    
    # Priority levels
    PRIORITY_ROLE_DEFAULTS = 1
    PRIORITY_ROLE_VARS = 2
    PRIORITY_PLAYBOOK = 3
    
    # Extract roles used in playbook first
    roles = _extract_roles_from_playbook(playbook_data)
    roles_path = get_settings().roles_path
    
    # Step 1: Scan role defaults (lowest priority)
    for role_name in roles:
        role_dir = os.path.join(roles_path, role_name)
        defaults_file = os.path.join(role_dir, 'defaults', 'main.yml')
        
        if os.path.isfile(defaults_file):
            try:
                with open(defaults_file, 'r', encoding='utf-8') as f:
                    defaults_data = yaml.safe_load(f.read())
                    if isinstance(defaults_data, dict):
                        for var_name, var_value in defaults_data.items():
                            var_value_str = _serialize_variable_value(var_value)
                            variables[var_name] = {
                                'source': f'role:{role_name}:defaults',
                                'default': var_value_str,
                                'raw_default': var_value,
                                'priority': PRIORITY_ROLE_DEFAULTS
                            }
                            logger.info(f"Detected default for '{var_name}' from role/{role_name}/defaults: {var_value_str}")
            except Exception as e:
                logger.warning(f"Failed to read role defaults {defaults_file}: {e}")
    
    # Step 2: Scan role vars (medium priority, overrides defaults)
    for role_name in roles:
        role_dir = os.path.join(roles_path, role_name)
        vars_file = os.path.join(role_dir, 'vars', 'main.yml')
        
        if os.path.isfile(vars_file):
            try:
                with open(vars_file, 'r', encoding='utf-8') as f:
                    vars_data = yaml.safe_load(f.read())
                    if isinstance(vars_data, dict):
                        for var_name, var_value in vars_data.items():
                            # Override if priority is lower or equal
                            if var_name not in variables or variables[var_name]['priority'] <= PRIORITY_ROLE_DEFAULTS:
                                var_value_str = _serialize_variable_value(var_value)
                                old_source = variables.get(var_name, {}).get('source', 'none')
                                variables[var_name] = {
                                    'source': f'role:{role_name}:vars',
                                    'default': var_value_str,
                                    'raw_default': var_value,
                                    'priority': PRIORITY_ROLE_VARS
                                }
                                logger.info(f"Detected default for '{var_name}' from role/{role_name}/vars: {var_value_str} (overriding {old_source})")
            except Exception as e:
                logger.warning(f"Failed to read role vars {vars_file}: {e}")
    
    # Step 3: Extract from vars_files (high priority, before playbook vars)
    if isinstance(playbook_data, list):
        for play in playbook_data:
            if isinstance(play, dict) and 'vars_files' in play:
                vars_files = play['vars_files']
                if not isinstance(vars_files, list):
                    vars_files = [vars_files]
                
                for vars_file in vars_files:
                    # Handle string paths
                    if isinstance(vars_file, str):
                        # Resolve relative to playbook directory
                        vars_file_path = os.path.join(pb_dir, vars_file)
                        
                        if os.path.isfile(vars_file_path):
                            try:
                                with open(vars_file_path, 'r', encoding='utf-8') as f:
                                    vars_file_data = yaml.safe_load(f.read())
                                    if isinstance(vars_file_data, dict):
                                        for var_name, var_value in vars_file_data.items():
                                            # vars_files have high priority, override role vars
                                            if var_name not in variables or variables[var_name]['priority'] <= PRIORITY_ROLE_VARS:
                                                var_value_str = _serialize_variable_value(var_value)
                                                old_source = variables.get(var_name, {}).get('source', 'none')
                                                variables[var_name] = {
                                                    'source': f'vars_files:{os.path.basename(vars_file)}',
                                                    'default': var_value_str,
                                                    'raw_default': var_value,
                                                    'priority': PRIORITY_PLAYBOOK  # Same priority as playbook vars
                                                }
                                                logger.info(f"Detected default for '{var_name}' from vars_files/{os.path.basename(vars_file)}: {var_value_str} (overriding {old_source})")
                            except Exception as e:
                                logger.warning(f"Failed to read vars file {vars_file_path}: {e}")
    
    # Step 4: Extract from playbook vars (highest priority)
    playbook_vars = _extract_variables_from_playbook(content, playbook_data)
    playbook_defaults = {}
    
    if isinstance(playbook_data, list):
        for play in playbook_data:
            if isinstance(play, dict) and 'vars' in play:
                if isinstance(play['vars'], dict):
                    playbook_defaults.update(play['vars'])
    
    for var_name in playbook_vars:
        var_value = playbook_defaults.get(var_name)
        var_value_str = _serialize_variable_value(var_value) if var_value is not None else None
        
        # Playbook vars always override (highest priority)
        old_source = variables.get(var_name, {}).get('source', 'none')
        variables[var_name] = {
            'source': 'playbook:vars',
            'default': var_value_str,
            'raw_default': var_value,
            'priority': PRIORITY_PLAYBOOK
        }
        if var_value is not None:
            logger.info(f"Detected default for '{var_name}' from playbook vars: {var_value_str} (overriding {old_source})")
        else:
            logger.info(f"Detected variable '{var_name}' from playbook (no default value)")
    
    return variables


def _serialize_variable_value(value):
    """
    Serialize variable value for UI display.
    
    - Simple types (str, int, bool) → return as-is
    - Lists/Dicts → convert to JSON string
    - Jinja expressions → preserve as-is (don't evaluate)
    """
    if value is None:
        return None
    
    # Simple types
    if isinstance(value, (str, int, float, bool)):
        return str(value)
    
    # Complex types (lists, dicts)
    if isinstance(value, (list, dict)):
        import json
        return json.dumps(value, indent=2)
    
    # Fallback
    return str(value)


def _infer_field_type(value):
    """
    Infer appropriate field type from variable value.
    
    Returns:
        str: Field type (text, number, checkbox, textarea, select)
    """
    if value is None:
        return 'text'
    
    # Boolean → checkbox
    if isinstance(value, bool):
        return 'checkbox'
    
    # Integer/Float → number
    if isinstance(value, (int, float)):
        return 'number'
    
    # List → select or textarea depending on content
    if isinstance(value, list):
        # If all items are simple strings, use select
        if all(isinstance(x, str) for x in value[:10]):
            return 'select'
        return 'textarea'
    
    # Dict → textarea (JSON)
    if isinstance(value, dict):
        return 'textarea'
    
    # String → check length and content
    if isinstance(value, str):
        # Multi-line string → textarea
        if '\n' in value or len(value) > 100:
            return 'textarea'
        
        # Jinja expression → text
        if '{{' in value or '{%' in value:
            return 'text'
        
        # Password-like patterns
        if any(keyword in value.lower() for keyword in ['password', 'secret', 'token', 'key']):
            return 'password'
    
    # Default
    return 'text'


def _extract_roles_from_playbook(playbook_data: any) -> list:
    """Extract list of role names used in playbook."""
    roles = set()
    
    if isinstance(playbook_data, list):
        for play in playbook_data:
            if isinstance(play, dict):
                # Check roles section
                if 'roles' in play:
                    role_list = play['roles']
                    if isinstance(role_list, list):
                        for role in role_list:
                            if isinstance(role, str):
                                roles.add(role)
                            elif isinstance(role, dict) and 'role' in role:
                                roles.add(role['role'])
    
    return list(roles)


def _extract_variables_from_playbook(content: str, playbook_data: any) -> set:
    """Extract all variable names from playbook content and structure."""
    variables = set()
    
    # Pattern 1: {{ variable }} in content
    import re
    jinja_pattern = r'\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)'
    for match in re.finditer(jinja_pattern, content):
        var_name = match.group(1)
        # Exclude Jinja2 built-ins and common filters
        if var_name not in ['item', 'ansible_facts', 'hostvars', 'groups', 'inventory_hostname']:
            variables.add(var_name)
    
    # Pattern 2: vars blocks
    if isinstance(playbook_data, list):
        for play in playbook_data:
            if isinstance(play, dict):
                if 'vars' in play and isinstance(play['vars'], dict):
                    variables.update(play['vars'].keys())
                
                # Check tasks for set_fact
                for task in play.get('tasks', []):
                    if isinstance(task, dict):
                        if 'set_fact' in task:
                            if isinstance(task['set_fact'], dict):
                                variables.update(task['set_fact'].keys())
    
    return variables


def _variable_to_label(var_name: str) -> str:
    """Convert variable_name to 'Variable Name' label."""
    # Replace underscores with spaces and capitalize each word
    return ' '.join(word.capitalize() for word in var_name.split('_'))


@router.get("/{name}/metadata")
async def get_playbook_metadata(name: str, user: str = Depends(get_current_user)):
    """Get comprehensive metadata about the playbook."""
    pb_dir = os.path.join(_playbooks_dir(), name)
    main_yml = os.path.join(pb_dir, 'main.yml')
    schema_file = os.path.join(pb_dir, 'ui_schema.yml')
    
    if not os.path.isfile(main_yml):
        raise HTTPException(status_code=404, detail="main.yml not found")
    
    try:
        # Read playbook
        with open(main_yml, 'r', encoding='utf-8') as f:
            content = f.read()
        playbook_data = yaml.safe_load(content)
        
        # Extract roles
        roles = _extract_roles_from_playbook(playbook_data)
        
        # Extract tags (from playbook and role task files)
        tags = _extract_tags_from_playbook(playbook_data, pb_dir, roles)
        
        # Count tasks
        task_count = _count_tasks(playbook_data)
        
        # Detect variables
        variables_info = _extract_all_variables(pb_dir, content, playbook_data)
        
        # Count schema mapped variables
        schema_mapped = 0
        if os.path.isfile(schema_file):
            with open(schema_file, 'r', encoding='utf-8') as f:
                schema_data = yaml.safe_load(f.read()) or {}
                schema_mapped = len(schema_data.get('fields', [])) + len(schema_data.get('advanced_fields', []))
        
        # Detect warnings
        warnings = []
        
        # Check for risky tasks
        risky_modules = _find_risky_tasks(playbook_data)
        if risky_modules:
            warnings.append({
                'type': 'risky_tasks',
                'message': f"Found {len(risky_modules)} risky task(s) using: {', '.join(risky_modules)}",
                'details': risky_modules
            })
        
        # Check for unmapped variables
        unmapped = len(variables_info) - schema_mapped
        if unmapped > 0:
            warnings.append({
                'type': 'unmapped_variables',
                'message': f"{unmapped} variable(s) not mapped in UI schema",
                'count': unmapped
            })
        
        # Detect vault references
        vault_refs = _detect_vault_usage(content)
        
        # Get file stats
        file_stat = os.stat(main_yml)
        last_modified = datetime.datetime.fromtimestamp(file_stat.st_mtime)
        
        # Group variables by source
        var_sources = {}
        for var_name, var_info in variables_info.items():
            source = var_info['source']
            if source not in var_sources:
                var_sources[source] = []
            var_sources[source].append(var_name)
        
        return {
            "name": name,
            "path": main_yml,
            "last_modified": last_modified.isoformat(),
            "roles": roles,
            "tags": sorted(list(tags)),
            "task_count": task_count,
            "variables": {
                "total": len(variables_info),
                "by_source": {k: len(v) for k, v in var_sources.items()},
                "schema_mapped": schema_mapped,
                "unmapped": unmapped
            },
            "warnings": warnings,
            "vault_usage": vault_refs,
            "file_size": file_stat.st_size
        }
    
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to get metadata: {str(e)}")


def _extract_tags_from_playbook(playbook_data: any, playbook_dir: str = None, roles: list = None) -> set:
    """Extract all tags from playbook including tasks, blocks, roles, and role task files."""
    tags = set()
    
    def extract_tags_from_item(item):
        """Recursively extract tags from an item (task, block, etc)."""
        if not isinstance(item, dict):
            return
        
        # Extract tags from current item
        if 'tags' in item:
            if isinstance(item['tags'], list):
                tags.update(item['tags'])
            elif isinstance(item['tags'], str):
                tags.add(item['tags'])
        
        # Check blocks
        if 'block' in item and isinstance(item['block'], list):
            for block_task in item['block']:
                extract_tags_from_item(block_task)
        
        # Check rescue
        if 'rescue' in item and isinstance(item['rescue'], list):
            for rescue_task in item['rescue']:
                extract_tags_from_item(rescue_task)
        
        # Check always
        if 'always' in item and isinstance(item['always'], list):
            for always_task in item['always']:
                extract_tags_from_item(always_task)
    
    # Extract tags from playbook tasks
    if isinstance(playbook_data, list):
        for play in playbook_data:
            if isinstance(play, dict):
                # Play-level tags
                extract_tags_from_item(play)
                
                # Roles with tags
                if 'roles' in play and isinstance(play['roles'], list):
                    for role in play['roles']:
                        if isinstance(role, dict):
                            extract_tags_from_item(role)
                
                # Tasks, pre_tasks, post_tasks
                for task_section in ['tasks', 'pre_tasks', 'post_tasks']:
                    for task in play.get(task_section, []):
                        extract_tags_from_item(task)
    
    # Extract tags from role task files
    if playbook_dir and roles:
        roles_path = get_settings().roles_path
        
        for role_name in roles:
            # Try finding role in roles_path
            role_task_file = os.path.join(roles_path, role_name, 'tasks', 'main.yml')
            
            # If not found, try relative to playbook directory
            if not os.path.isfile(role_task_file):
                role_task_file = os.path.join(playbook_dir, 'roles', role_name, 'tasks', 'main.yml')
            
            # If still not found, try parent directory roles
            if not os.path.isfile(role_task_file):
                role_task_file = os.path.join(os.path.dirname(playbook_dir), 'roles', role_name, 'tasks', 'main.yml')
            
            if os.path.isfile(role_task_file):
                try:
                    with open(role_task_file, 'r', encoding='utf-8') as f:
                        role_tasks = yaml.safe_load(f.read())
                    
                    if isinstance(role_tasks, list):
                        for task in role_tasks:
                            extract_tags_from_item(task)
                            
                            # Also scan imported/included task files
                            if isinstance(task, dict):
                                for import_key in ['import_tasks', 'include_tasks']:
                                    if import_key in task:
                                        imported_file = task[import_key]
                                        if isinstance(imported_file, str):
                                            imported_path = os.path.join(
                                                os.path.dirname(role_task_file), 
                                                imported_file
                                            )
                                            if os.path.isfile(imported_path):
                                                try:
                                                    with open(imported_path, 'r', encoding='utf-8') as imp_f:
                                                        imported_tasks = yaml.safe_load(imp_f.read())
                                                    if isinstance(imported_tasks, list):
                                                        for imported_task in imported_tasks:
                                                            extract_tags_from_item(imported_task)
                                                except Exception:
                                                    pass  # Skip if can't read imported file
                except Exception:
                    pass  # Skip if can't read role tasks
    
    return tags


def _count_tasks(playbook_data: any) -> int:
    """Count total tasks in playbook."""
    count = 0
    
    if isinstance(playbook_data, list):
        for play in playbook_data:
            if isinstance(play, dict):
                tasks = play.get('tasks', [])
                if isinstance(tasks, list):
                    count += len(tasks)
                
                pre_tasks = play.get('pre_tasks', [])
                if isinstance(pre_tasks, list):
                    count += len(pre_tasks)
                
                post_tasks = play.get('post_tasks', [])
                if isinstance(post_tasks, list):
                    count += len(post_tasks)
    
    return count


def _find_risky_tasks(playbook_data: any) -> list:
    """Find tasks using potentially risky modules."""
    risky_modules = set()
    risky = ['shell', 'command', 'raw', 'script']
    
    if isinstance(playbook_data, list):
        for play in playbook_data:
            if isinstance(play, dict):
                for task_list_key in ['tasks', 'pre_tasks', 'post_tasks']:
                    for task in play.get(task_list_key, []):
                        if isinstance(task, dict):
                            for module in risky:
                                if module in task:
                                    risky_modules.add(module)
    
    return list(risky_modules)


def _detect_vault_usage(content: str) -> dict:
    """Detect vault references in playbook."""
    vault_pattern = r'!vault\s*\|'
    vault_file_pattern = r'ansible_vault_password_file'
    
    has_vault_vars = bool(re.search(vault_pattern, content))
    has_vault_file = bool(re.search(vault_file_pattern, content))
    
    return {
        "uses_vault": has_vault_vars or has_vault_file,
        "inline_vault": has_vault_vars,
        "vault_file_ref": has_vault_file
    }


@router.post("/{name}/delete", dependencies=[Depends(require_feature("playbook_delete"))])
async def soft_delete_playbook(name: str, user: str = Depends(get_current_user)):
    """Soft delete playbook by marking deleted in ui_schema.yml."""
    _set_playbook_deleted_flag(name, True)
    if scanner:
        scanner.refresh()
    return {"message": f"Playbook '{name}' hidden from UI"}


@router.post("/{name}/restore", dependencies=[Depends(require_feature("playbook_delete"))])
async def restore_deleted_playbook(name: str, user: str = Depends(get_current_user)):
    """Restore a ui-Deleted Playbook by clearing deleted flag in ui_schema.yml."""
    _set_playbook_deleted_flag(name, False)
    if scanner:
        scanner.refresh()
    return {"message": f"Playbook '{name}' restored in UI"}


# (Stub) Schedule endpoint - to be implemented in schedules.py
@router.post("/schedule")
async def schedule_playbook():
    return {"message": "Not implemented. Use /api/schedules."}

