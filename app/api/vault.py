"""
Vault API — CRUD endpoints for ansible-vault encrypted secret stores.

Security notes:
  - Vault passwords are NEVER stored server-side; they are received per-request
    and discarded immediately after the operation.
  - Secret values are NEVER logged.
  - All endpoints require authentication (non-guest).
"""

from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, Field

from ..auth.middleware import get_current_user, require_non_guest
from ..core.vault_manager import get_vault_manager, generate_password, SECRET_TYPES
from ..core.logging_utils import app_logger

router = APIRouter(prefix="/api/vault", tags=["vault"])


# ── Request / Response models ──────────────────────────────────────────────────

class CreateVaultRequest(BaseModel):
    name: str
    password: str
    notes: str = ""


class OpenVaultRequest(BaseModel):
    password: str


class SaveSecretsRequest(BaseModel):
    password: str
    entries: List[Dict[str, str]]   # [{key, value, type, description}]
    notes: str = ""


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str


class GetKeyRequest(BaseModel):
    """Used internally by executor — fetches a single key value."""
    password: str
    key: str


class ListKeysRequest(BaseModel):
    password: str


# ── List / Info ────────────────────────────────────────────────────────────────

@router.get("/")
async def list_vaults(user: str = Depends(get_current_user)):
    """List all vault metadata (no decryption)."""
    vm = get_vault_manager()
    return vm.list_vaults()


@router.get("/generate-password")
async def gen_password(user: str = Depends(get_current_user)):
    """Generate a strong random vault password."""
    return {"password": generate_password()}


# ── Create / Delete ────────────────────────────────────────────────────────────

@router.post("/create")
async def create_vault(req: CreateVaultRequest, user: str = Depends(require_non_guest)):
    """Create a new encrypted vault."""
    vm = get_vault_manager()
    try:
        vm.create_vault(req.name, req.password, req.notes)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    app_logger.info("User '%s' created vault '%s'", user, req.name)
    return {"status": "ok", "name": req.name}


@router.delete("/{name}")
async def delete_vault(name: str, user: str = Depends(require_non_guest)):
    """Move vault to .backup/ (soft delete)."""
    vm = get_vault_manager()
    try:
        vm.delete_vault(name)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    app_logger.info("User '%s' deleted vault '%s'", user, name)
    return {"status": "ok"}


# ── Open (decrypt) ─────────────────────────────────────────────────────────────

@router.post("/{name}/open")
async def open_vault(name: str, req: OpenVaultRequest, user: str = Depends(get_current_user)):
    """
    Decrypt vault and return entries with masked values.
    Values are returned so the UI can display/edit them — they are NOT logged.
    """
    vm = get_vault_manager()
    try:
        content = vm.open_vault(name, req.password)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError:
        raise HTTPException(status_code=403, detail="Invalid vault password")

    app_logger.info("User '%s' opened vault '%s'", user, name)
    return {
        "name":    name,
        "notes":   content.get("notes", ""),
        "entries": content.get("entries", []),
    }


# ── List keys (metadata only, no values) ───────────────────────────────────────

@router.post("/{name}/keys")
async def list_vault_keys(name: str, req: ListKeysRequest, user: str = Depends(get_current_user)):
    """Return key names, types and descriptions (NO values) for a vault."""
    vm = get_vault_manager()
    try:
        keys = vm.list_keys(name, req.password)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError:
        raise HTTPException(status_code=403, detail="Invalid vault password")
    return keys


# ── Save secrets ───────────────────────────────────────────────────────────────

@router.post("/{name}/save")
async def save_vault(name: str, req: SaveSecretsRequest, user: str = Depends(require_non_guest)):
    """Encrypt and persist updated secret entries."""
    vm = get_vault_manager()
    try:
        vm.save_vault(name, req.password, {"notes": req.notes, "entries": req.entries})
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError:
        raise HTTPException(status_code=403, detail="Invalid vault password")
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))

    app_logger.info(
        "User '%s' saved vault '%s' (%d entries — values not logged)",
        user, name, len(req.entries),
    )
    return {"status": "ok", "entries": len(req.entries)}


# ── Change password ────────────────────────────────────────────────────────────

@router.post("/{name}/change-password")
async def change_vault_password(
    name: str,
    req: ChangePasswordRequest,
    user: str = Depends(require_non_guest),
):
    """Re-key vault with a new password."""
    vm = get_vault_manager()
    try:
        vm.change_password(name, req.old_password, req.new_password)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError:
        raise HTTPException(status_code=403, detail="Old password is incorrect")
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    app_logger.info("User '%s' changed password for vault '%s'", user, name)
    return {"status": "ok"}


# ── Fetch single key value (used by executor for SSH injection) ────────────────

@router.post("/{name}/get-key")
async def get_vault_key(name: str, req: GetKeyRequest, user: str = Depends(require_non_guest)):
    """
    Return the decrypted value of a single key.
    Used by the playbook execution page to inject SSH credentials.
    Value is NOT logged.
    """
    vm = get_vault_manager()
    try:
        value = vm.get_key(name, req.password, req.key)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError:
        raise HTTPException(status_code=403, detail="Invalid vault password")
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    # Log key name only — never the value
    app_logger.info("User '%s' retrieved key '%s' from vault '%s'", user, req.key, name)
    return {"value": value}
