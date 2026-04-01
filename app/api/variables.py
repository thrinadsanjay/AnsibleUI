"""
Variables API endpoints.
Handles global and playbook-level variable management.
"""

import os
import yaml
from pathlib import Path
from typing import List, Dict, Any, Optional
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel

from ..auth.middleware import get_current_user, require_non_guest
from ..config import get_settings

router = APIRouter(prefix="/api/variables", tags=["variables"])


class VariableFile(BaseModel):
    """Variable file summary."""
    name: str
    path: str
    size: int
    modified: str


class VariableFileContent(BaseModel):
    """Variable file with content."""
    name: str
    path: str
    content: Dict[str, Any]
    raw_yaml: str


class SaveVariablesRequest(BaseModel):
    """Request to save variables."""
    content: str  # Raw YAML content


@router.get("/global", response_model=List[VariableFile])
async def list_global_variables(user: str = Depends(get_current_user)):
    """
    List all global variable files in vars/ directory.
    """
    settings = get_settings()
    vars_dir = settings.base_dir / "vars"
    
    if not vars_dir.exists():
        vars_dir.mkdir(parents=True, exist_ok=True)
        return []
    
    files = []
    for item in vars_dir.iterdir():
        if item.is_file() and item.suffix in [".yml", ".yaml"]:
            stat = item.stat()
            files.append(VariableFile(
                name=item.stem,
                path=str(item.relative_to(settings.base_dir)),
                size=stat.st_size,
                modified=str(stat.st_mtime)
            ))
    
    return sorted(files, key=lambda f: f.name)


@router.get("/global/{filename}")
async def get_global_variable_file(
    filename: str,
    user: str = Depends(get_current_user)
):
    """
    Get content of a specific global variable file.
    """
    settings = get_settings()
    
    # Try both .yml and .yaml extensions
    vars_dir = settings.base_dir / "vars"
    file_path = None
    
    for ext in [".yml", ".yaml", ""]:
        test_path = vars_dir / f"{filename}{ext}"
        if test_path.exists():
            file_path = test_path
            break
    
    if not file_path or not file_path.exists():
        raise HTTPException(status_code=404, detail=f"Variable file '{filename}' not found")
    
    try:
        raw_yaml = file_path.read_text(encoding="utf-8")
        content = yaml.safe_load(raw_yaml) or {}
        
        return {
            "name": file_path.stem,
            "path": str(file_path.relative_to(settings.base_dir)),
            "content": content,
            "raw_yaml": raw_yaml
        }
    except yaml.YAMLError as e:
        raise HTTPException(status_code=400, detail=f"Invalid YAML: {str(e)}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error reading file: {str(e)}")


@router.post("/global/{filename}")
async def save_global_variable_file(
    filename: str,
    request: SaveVariablesRequest,
    user: str = Depends(require_non_guest)
):
    """
    Save/update a global variable file.
    Guest users cannot modify variables.
    """
    settings = get_settings()
    vars_dir = settings.base_dir / "vars"
    vars_dir.mkdir(parents=True, exist_ok=True)
    
    # Validate YAML before saving
    try:
        yaml.safe_load(request.content)
    except yaml.YAMLError as e:
        raise HTTPException(status_code=400, detail=f"Invalid YAML syntax: {str(e)}")
    
    # Determine file path
    file_path = vars_dir / f"{filename}.yml"
    
    try:
        # Create backup if file exists
        if file_path.exists():
            backup_path = file_path.with_suffix(".yml.bak")
            backup_path.write_text(file_path.read_text(encoding="utf-8"), encoding="utf-8")
        
        # Write new content
        file_path.write_text(request.content, encoding="utf-8")
        
        return {
            "status": "success",
            "message": f"Variable file '{filename}' saved successfully",
            "path": str(file_path.relative_to(settings.base_dir))
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error saving file: {str(e)}")


@router.delete("/global/{filename}")
async def delete_global_variable_file(
    filename: str,
    user: str = Depends(require_non_guest)
):
    """
    Delete a global variable file.
    """
    settings = get_settings()
    vars_dir = settings.base_dir / "vars"
    
    file_path = None
    for ext in [".yml", ".yaml"]:
        test_path = vars_dir / f"{filename}{ext}"
        if test_path.exists():
            file_path = test_path
            break
    
    if not file_path:
        raise HTTPException(status_code=404, detail=f"Variable file '{filename}' not found")
    
    try:
        file_path.unlink()
        return {"status": "success", "message": f"Variable file '{filename}' deleted"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error deleting file: {str(e)}")


@router.get("/playbook/{playbook_name}")
async def get_playbook_variables(
    playbook_name: str,
    user: str = Depends(get_current_user)
):
    """
    Get variables for a specific playbook (from playbook's vars.yml).
    """
    settings = get_settings()
    playbook_dir = settings.playbooks_path / playbook_name
    
    if not playbook_dir.exists():
        raise HTTPException(status_code=404, detail=f"Playbook '{playbook_name}' not found")
    
    vars_file = playbook_dir / "vars.yml"
    if not vars_file.exists():
        vars_file = playbook_dir / "vars.yaml"
    
    if not vars_file.exists():
        return {
            "name": playbook_name,
            "has_vars": False,
            "content": {},
            "raw_yaml": ""
        }
    
    try:
        raw_yaml = vars_file.read_text(encoding="utf-8")
        content = yaml.safe_load(raw_yaml) or {}
        
        return {
            "name": playbook_name,
            "has_vars": True,
            "path": str(vars_file.relative_to(settings.base_dir)),
            "content": content,
            "raw_yaml": raw_yaml
        }
    except yaml.YAMLError as e:
        return {
            "name": playbook_name,
            "has_vars": True,
            "error": f"Invalid YAML: {str(e)}",
            "content": {},
            "raw_yaml": ""
        }


@router.get("/playbook/{playbook_name}/inventory")
async def get_playbook_inventory_info(
    playbook_name: str,
    user: str = Depends(get_current_user)
):
    """
    Get inventory information for a playbook.
    Returns whether playbook has local inventory and paths.
    """
    settings = get_settings()
    playbook_dir = settings.playbooks_path / playbook_name
    
    if not playbook_dir.exists():
        raise HTTPException(status_code=404, detail=f"Playbook '{playbook_name}' not found")
    
    # Check for playbook-level inventory (same paths as inventory_manager.py)
    local_inventory = None
    for inv_path in [
        playbook_dir / "inventory.ini",
        playbook_dir / "inventory.yml",
        playbook_dir / "inventory.yaml",
        playbook_dir / "hosts",
        playbook_dir / "inventory" / "inventory.ini",
        playbook_dir / "inventory" / "hosts",
    ]:
        if inv_path.exists():
            local_inventory = str(inv_path)
            break
    
    # Master inventory path
    master_inventory = str(settings.inventory_path)
    master_exists = settings.inventory_path.exists()
    
    return {
        "playbook_name": playbook_name,
        "has_local_inventory": local_inventory is not None,
        "local_inventory_path": local_inventory,
        "master_inventory_path": master_inventory,
        "master_inventory_exists": master_exists,
        "recommended": "local" if local_inventory else "master"
    }


@router.get("/merged/{playbook_name}")
async def get_merged_variables(
    playbook_name: str,
    user: str = Depends(get_current_user)
):
    """
    Get merged variables for a playbook (global + playbook defaults).
    Shows the source of each variable.
    """
    settings = get_settings()
    
    result = {
        "global_vars": {},
        "playbook_vars": {},
        "merged": {},
        "sources": {}  # Track where each var comes from
    }
    
    # Load global variables from vars/*.yml
    vars_dir = settings.base_dir / "vars"
    if vars_dir.exists():
        for var_file in sorted(vars_dir.glob("*.yml")) + sorted(vars_dir.glob("*.yaml")):
            try:
                content = yaml.safe_load(var_file.read_text(encoding="utf-8")) or {}
                if isinstance(content, dict):
                    for key, value in content.items():
                        result["global_vars"][key] = value
                        result["merged"][key] = value
                        result["sources"][key] = f"global:{var_file.stem}"
            except Exception:
                pass
    
    # Load playbook variables
    playbook_dir = settings.playbooks_path / playbook_name
    if playbook_dir.exists():
        for vars_file in [playbook_dir / "vars.yml", playbook_dir / "vars.yaml"]:
            if vars_file.exists():
                try:
                    content = yaml.safe_load(vars_file.read_text(encoding="utf-8")) or {}
                    if isinstance(content, dict):
                        for key, value in content.items():
                            result["playbook_vars"][key] = value
                            result["merged"][key] = value
                            result["sources"][key] = "playbook"
                except Exception:
                    pass
                break
    
    return result
