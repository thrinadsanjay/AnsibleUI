"""
Playbooks API endpoints.
Handles playbook discovery and schema retrieval.
"""

from typing import List, Optional
from fastapi import APIRouter, HTTPException, Depends, Request
from pydantic import BaseModel

from ..auth.middleware import get_current_user

router = APIRouter(prefix="/api/playbooks", tags=["playbooks"])

# Scanner instance will be set by main app
scanner = None


def set_scanner(s):
    """Set the scanner instance from main app."""
    global scanner
    scanner = s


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
