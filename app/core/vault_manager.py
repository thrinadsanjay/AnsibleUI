"""
Vault Manager — pure-Python AES-256-GCM secret store.

Encryption: AES-256-GCM  (authenticated — wrong password raises PermissionError)
KDF:        PBKDF2-HMAC-SHA256, 600,000 iterations, 32-byte random salt
Storage:    JSON file per vault  (*.vault)

Security rules:
  - NEVER log or persist plaintext secret values
  - NEVER store vault passwords beyond the scope of a single operation
  - Decrypted content lives only in memory (Python dict) during a request
"""

import base64
import json
import os
import re
import secrets
import shutil
import string
from pathlib import Path
from typing import Any, Dict, List, Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes
from cryptography.exceptions import InvalidTag

from .logging_utils import app_logger, error_logger


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
SECRET_TYPES = ("password", "text", "token", "json", "key")
_VAULT_VERSION = 1
_KDF_ITERATIONS = 600_000
_SALT_BYTES = 32
_IV_BYTES   = 12   # 96-bit nonce — recommended for AES-GCM


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def generate_password(length: int = 32) -> str:
    """Generate a cryptographically strong random password."""
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*()-_=+[]"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def _vault_dir(base_dir: Path) -> Path:
    d = base_dir / "vaults"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _backup_dir(base_dir: Path) -> Path:
    d = base_dir / "vaults" / ".backup"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _vault_path(base_dir: Path, name: str) -> Path:
    _validate_name(name)
    return _vault_dir(base_dir) / f"{name}.vault"


def _validate_name(name: str) -> None:
    if not name or not re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", name):
        raise ValueError(
            "Vault name must be 1–64 alphanumeric/underscore/hyphen characters"
        )


# ---------------------------------------------------------------------------
# Crypto
# ---------------------------------------------------------------------------

def _derive_key(password: str, salt: bytes) -> bytes:
    """Derive a 256-bit AES key from a password via PBKDF2-HMAC-SHA256."""
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=_KDF_ITERATIONS,
    )
    return kdf.derive(password.encode("utf-8"))


def _encrypt(plaintext: bytes, password: str) -> Dict[str, Any]:
    """
    Encrypt *plaintext* bytes with the given password.
    Returns a JSON-serialisable dict (the vault blob).
    """
    salt = os.urandom(_SALT_BYTES)
    iv   = os.urandom(_IV_BYTES)
    key  = _derive_key(password, salt)
    ciphertext = AESGCM(key).encrypt(iv, plaintext, None)  # includes 16-byte GCM tag
    return {
        "v":     _VAULT_VERSION,
        "kdf":   "pbkdf2-sha256",
        "iters": _KDF_ITERATIONS,
        "salt":  base64.b64encode(salt).decode(),
        "iv":    base64.b64encode(iv).decode(),
        "data":  base64.b64encode(ciphertext).decode(),
    }


def _decrypt(blob: Dict[str, Any], password: str) -> bytes:
    """
    Decrypt a vault blob.
    Raises PermissionError if the password is wrong (GCM tag mismatch).
    """
    try:
        salt       = base64.b64decode(blob["salt"])
        iv         = base64.b64decode(blob["iv"])
        ciphertext = base64.b64decode(blob["data"])
        key        = _derive_key(password, salt)
        return AESGCM(key).decrypt(iv, ciphertext, None)
    except InvalidTag:
        raise PermissionError("Invalid vault password")
    except (KeyError, ValueError) as exc:
        raise PermissionError("Corrupted vault file") from exc


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

class VaultManager:
    """
    Manages AES-256-GCM encrypted vault files.

    Each vault file is a JSON blob produced by _encrypt().
    The plaintext is a JSON-encoded dict:
        {"notes": "...", "entries": [{"key": ..., "value": ..., "type": ..., "description": ...}]}
    """

    def __init__(self, base_dir: Path):
        self._base = base_dir

    # ── Vault lifecycle ──────────────────────────────────────────────────────

    def list_vaults(self) -> List[Dict[str, Any]]:
        """Return metadata for all vaults (no decryption)."""
        vd = _vault_dir(self._base)
        result = []
        for p in sorted(vd.glob("*.vault")):
            if ".backup" in p.parts:
                continue
            st = p.stat()
            result.append({
                "name":     p.stem,
                "path":     str(p.relative_to(self._base)),
                "size":     st.st_size,
                "modified": st.st_mtime,
            })
        return result

    def create_vault(self, name: str, password: str, notes: str = "") -> None:
        """Create a new encrypted vault with an empty entries list."""
        _validate_name(name)
        path = _vault_path(self._base, name)
        if path.exists():
            raise ValueError(f"Vault '{name}' already exists")
        self._write(path, {"notes": notes, "entries": []}, password)
        app_logger.info("Vault created: %s", name)

    def delete_vault(self, name: str) -> None:
        """Move vault file to .backup/ (non-destructive)."""
        path = _vault_path(self._base, name)
        if not path.exists():
            raise FileNotFoundError(f"Vault '{name}' not found")
        dest = _backup_dir(self._base) / path.name
        shutil.move(str(path), str(dest))
        app_logger.info("Vault deleted (backed up): %s", name)

    # ── Decrypt / Encrypt ────────────────────────────────────────────────────

    def open_vault(self, name: str, password: str) -> Dict[str, Any]:
        """
        Decrypt vault and return its content dict.
        Raises PermissionError on wrong password, FileNotFoundError if missing.
        """
        path = _vault_path(self._base, name)
        if not path.exists():
            raise FileNotFoundError(f"Vault '{name}' not found")

        blob    = json.loads(path.read_text("utf-8"))
        raw     = _decrypt(blob, password)
        content = json.loads(raw.decode("utf-8"))

        if "entries" not in content:
            content["entries"] = []
        for e in content["entries"]:
            if e.get("type") not in SECRET_TYPES:
                e["type"] = "text"
        app_logger.info("Vault opened: %s", name)
        return content

    def save_vault(self, name: str, password: str, content: Dict[str, Any]) -> None:
        """Re-encrypt vault with updated content (password must be correct)."""
        path = _vault_path(self._base, name)
        if not path.exists():
            raise FileNotFoundError(f"Vault '{name}' not found")

        # Verify password is correct before overwriting
        self.open_vault(name, password)

        entries = []
        for e in content.get("entries", []):
            entries.append({
                "key":         str(e.get("key", "")).strip(),
                "value":       str(e.get("value", "")),
                "type":        e.get("type", "text") if e.get("type") in SECRET_TYPES else "text",
                "description": str(e.get("description", "")),
            })
        safe = {"notes": content.get("notes", ""), "entries": entries}
        self._write(path, safe, password)
        app_logger.info("Vault saved: %s (%d entries)", name, len(entries))

    def change_password(self, name: str, old_password: str, new_password: str) -> None:
        """Re-encrypt vault with a new password."""
        content = self.open_vault(name, old_password)   # verifies old password
        path    = _vault_path(self._base, name)
        self._write(path, content, new_password)
        app_logger.info("Vault password changed: %s", name)

    # ── Key-level helpers ────────────────────────────────────────────────────

    def get_key(self, name: str, password: str, key: str) -> str:
        """Decrypt vault, return single key value (for SSH injection)."""
        content = self.open_vault(name, password)
        for e in content.get("entries", []):
            if e.get("key") == key:
                return e["value"]
        raise KeyError(f"Key '{key}' not found in vault '{name}'")

    def list_keys(self, name: str, password: str) -> List[Dict[str, str]]:
        """Return key metadata (name, type, description) without values."""
        content = self.open_vault(name, password)
        return [
            {"key": e["key"], "type": e["type"], "description": e.get("description", "")}
            for e in content.get("entries", [])
        ]

    # ── Internal ─────────────────────────────────────────────────────────────

    def _write(self, path: Path, content: Dict[str, Any], password: str) -> None:
        """Encrypt *content* and atomically write to *path*."""
        plaintext = json.dumps(content, ensure_ascii=False).encode("utf-8")
        blob      = _encrypt(plaintext, password)
        tmp       = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(blob, indent=2), encoding="utf-8")
        tmp.replace(path)   # atomic on POSIX; near-atomic on Windows


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------
_manager: Optional[VaultManager] = None


def get_vault_manager() -> VaultManager:
    global _manager
    if _manager is None:
        from ..config import get_settings
        _manager = VaultManager(get_settings().base_dir)
    return _manager
