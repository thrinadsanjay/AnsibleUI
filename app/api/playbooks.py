"""
Playbooks API endpoints.
Handles playbook discovery and schema retrieval.
"""

from typing import List, Optional
from fastapi import APIRouter, HTTPException, Depends, Request, Body
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
import os
import shutil
import datetime
import yaml

from ..auth.middleware import get_current_user
from ..core.licensing import require_feature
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


class PlaybookSummary(BaseModel):
    """Playbook summary response model."""
    name: str
    description: Optional[str] = None
    has_schema: bool = False
    action_count: int = 0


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


@router.get("/refresh")
async def refresh_playbooks(user: str = Depends(get_current_user)):
    """
    Refresh the playbook list by rescanning the directory.
    """
    if scanner is None:
        raise HTTPException(status_code=500, detail="Scanner not initialized")
    
    scanner.refresh()
    playbooks = scanner.get_all_playbooks()
    
    return {
        "message": "Playbooks refreshed",
        "count": len(playbooks)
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


@router.post("/{name}/delete", dependencies=[Depends(require_feature("playbook_delete"))])
async def soft_delete_playbook(name: str, user: str = Depends(get_current_user)):
    """Soft delete playbook by moving to .backup with timestamp."""
    playbooks_dir = _playbooks_dir()
    backup_dir    = _backup_dir()
    pb_dir = os.path.join(playbooks_dir, name)
    if not os.path.isdir(pb_dir):
        raise HTTPException(status_code=404, detail="Playbook not found")
    os.makedirs(backup_dir, exist_ok=True)
    timestamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    backup_path = os.path.join(backup_dir, f"{name}_{timestamp}")
    shutil.move(pb_dir, backup_path)
    return {"message": f"Playbook moved to backup: {backup_path}"}


# (Stub) Schedule endpoint - to be implemented in schedules.py
@router.post("/schedule")
async def schedule_playbook():
    return {"message": "Not implemented. Use /api/schedules."}

