"""
Ansible Vault API — CRUD endpoints for native ansible-vault encrypted files.

These vaults are 100% compatible with ansible-vault CLI:
  - Create in UI → decrypt with CLI: ansible-vault decrypt <file> --ask-vault-pass
  - Create in CLI → open in UI
  - Same password works everywhere

For remote mode, vaults are stored on the remote Ansible server.
"""

import yaml
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, Field

from ..auth.middleware import get_current_user, require_non_guest
from ..core.ansible_vault import get_ansible_vault_manager
from ..core.logging_utils import app_logger

router = APIRouter(prefix="/api/vault", tags=["vault"])


# ── Request / Response models ──────────────────────────────────────────────────

class CreateVaultRequest(BaseModel):
    name: str
    password: str
    content: str = "---\n# Ansible Vault - add your variables here\n# Example:\n# my_password: secret123\n"


class OpenVaultRequest(BaseModel):
    password: str


class SaveVaultRequest(BaseModel):
    password: str
    content: str  # Raw YAML content


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str


class GetVariableRequest(BaseModel):
    password: str
    variable: str


# ── List vaults ────────────────────────────────────────────────────────────────

@router.get("/")
async def list_vaults(user: str = Depends(get_current_user)):
    """List all vault files (no decryption needed)."""
    vm = get_ansible_vault_manager()
    return vm.list_vaults()


# ── Create vault ───────────────────────────────────────────────────────────────

@router.post("/create")
async def create_vault(req: CreateVaultRequest, user: str = Depends(require_non_guest)):
    """
    Create a new ansible-vault encrypted file.
    
    The content should be valid YAML. Example:
    ```yaml
    ---
    db_password: mypassword123
    api_key: abc-123-xyz
    ```
    """
    vm = get_ansible_vault_manager()
    try:
        # Validate YAML
        yaml.safe_load(req.content)
        vm.create_vault(req.name, req.password, req.content)
    except yaml.YAMLError as e:
        raise HTTPException(status_code=400, detail=f"Invalid YAML: {e}")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        app_logger.exception("Failed to create vault")
        raise HTTPException(status_code=500, detail=str(e))
    
    app_logger.info("User '%s' created vault '%s'", user, req.name)
    return {"status": "ok", "name": req.name}


# ── Delete vault ───────────────────────────────────────────────────────────────

@router.delete("/{name}")
async def delete_vault(name: str, user: str = Depends(require_non_guest)):
    """Delete (backup) a vault file."""
    vm = get_ansible_vault_manager()
    try:
        vm.delete_vault(name)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    
    app_logger.info("User '%s' deleted vault '%s'", user, name)
    return {"status": "ok"}


# ── Open (decrypt) vault ───────────────────────────────────────────────────────

@router.post("/{name}/open")
async def open_vault(name: str, req: OpenVaultRequest, user: str = Depends(get_current_user)):
    """
    Decrypt vault and return raw YAML content.
    
    This returns the actual decrypted content so you can edit it.
    The same file can be edited with: ansible-vault edit <file> --ask-vault-pass
    """
    vm = get_ansible_vault_manager()
    try:
        content = vm.open_vault(name, req.password)
        # Parse YAML to also return structured data
        try:
            data = yaml.safe_load(content)
        except:
            data = None
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError:
        raise HTTPException(status_code=403, detail="Invalid vault password")
    except Exception as e:
        app_logger.exception("Failed to open vault")
        raise HTTPException(status_code=500, detail=str(e))
    
    app_logger.info("User '%s' opened vault '%s'", user, name)
    return {
        "name": name,
        "content": content,  # Raw YAML string
        "data": data,        # Parsed dict (if valid YAML)
    }


# ── Save vault ─────────────────────────────────────────────────────────────────

@router.post("/{name}/save")
async def save_vault(name: str, req: SaveVaultRequest, user: str = Depends(require_non_guest)):
    """
    Save updated content to vault (re-encrypts with same password).
    
    Content must be valid YAML.
    """
    vm = get_ansible_vault_manager()
    try:
        # Validate YAML
        yaml.safe_load(req.content)
        vm.save_vault(name, req.password, req.content)
    except yaml.YAMLError as e:
        raise HTTPException(status_code=400, detail=f"Invalid YAML: {e}")
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError:
        raise HTTPException(status_code=403, detail="Invalid vault password")
    except Exception as e:
        app_logger.exception("Failed to save vault")
        raise HTTPException(status_code=500, detail=str(e))
    
    app_logger.info("User '%s' saved vault '%s'", user, name)
    return {"status": "ok"}


# ── Change password ────────────────────────────────────────────────────────────

@router.post("/{name}/change-password")
async def change_vault_password(
    name: str,
    req: ChangePasswordRequest,
    user: str = Depends(require_non_guest),
):
    """
    Change vault password (re-key).
    
    Equivalent to: ansible-vault rekey <file> --ask-vault-pass
    """
    vm = get_ansible_vault_manager()
    try:
        vm.change_password(name, req.old_password, req.new_password)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError:
        raise HTTPException(status_code=403, detail="Old password is incorrect")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    
    app_logger.info("User '%s' changed password for vault '%s'", user, name)
    return {"status": "ok"}


# ── Get single variable ────────────────────────────────────────────────────────

@router.post("/{name}/get-variable")
async def get_vault_variable(
    name: str, 
    req: GetVariableRequest, 
    user: str = Depends(require_non_guest)
):
    """
    Get a single variable from the vault.
    
    Useful for injecting secrets into playbook execution.
    """
    vm = get_ansible_vault_manager()
    try:
        value = vm.get_variable(name, req.password, req.variable)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError:
        raise HTTPException(status_code=403, detail="Invalid vault password")
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    
    app_logger.info("User '%s' retrieved variable '%s' from vault '%s'", user, req.variable, name)
    return {"variable": req.variable, "value": value}


# ── List variables (keys only, no values) ──────────────────────────────────────

@router.post("/{name}/variables")
async def list_vault_variables(
    name: str,
    req: OpenVaultRequest,
    user: str = Depends(get_current_user)
):
    """
    List variable names in vault (without values).
    """
    vm = get_ansible_vault_manager()
    try:
        content = vm.open_vault(name, req.password)
        data = yaml.safe_load(content)
        if not isinstance(data, dict):
            return {"variables": []}
        variables = [
            {"name": k, "type": type(v).__name__}
            for k, v in data.items()
            if not k.startswith('_')
        ]
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError:
        raise HTTPException(status_code=403, detail="Invalid vault password")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    
    return {"variables": variables}


# ── List keys (alias for backward compatibility) ───────────────────────────────

@router.post("/{name}/keys")
async def list_vault_keys(
    name: str,
    req: OpenVaultRequest,
    user: str = Depends(get_current_user)
):
    """
    List variable names in vault (backward compatible endpoint).
    Returns flat array with 'key' property instead of 'name'.
    """
    vm = get_ansible_vault_manager()
    try:
        content = vm.open_vault(name, req.password)
        data = yaml.safe_load(content)
        if not isinstance(data, dict):
            return []
        keys = [
            {"key": k, "type": type(v).__name__}
            for k, v in data.items()
            if not k.startswith('_')
        ]
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError:
        raise HTTPException(status_code=403, detail="Invalid vault password")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    
    return keys
