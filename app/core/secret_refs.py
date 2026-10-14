"""
Key and password fields of the run form (types ``public_key``, ``private_key``
and ``password``) can point at a secret instead of carrying it:

    {"source": "store",  "id": "app:keys/id_ed25519"}          saved in Settings → Credentials & Files
    {"source": "inline", "content": "-----BEGIN OPENSSH…"}      pasted / uploaded for this run only
    {"source": "vault",  "vault": "prod", "key": "db_password", "password": "…"}

The browser sends these references with the run request; they are resolved
here, on the server, so saved private keys and vault secrets never travel to the
browser. A reference may ask for the secret as ``content`` (the variable gets the
text) or as ``path`` (the variable gets the path of a 0600 temp file that the
executor deletes after the run).

Saved keys are listed for any signed-in, non-guest user *by name only*; only
public keys can be read back (``public_key_text``).
"""

import base64
import hashlib
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from . import secure_files as sf

MAX_INLINE = 64 * 1024
KEY_ROOTS = ("app", "ssh", "oci")              # Credentials & Files roots that may hold keys
MAX_DEPTH = 3
KINDS = {"public_key": "public-key", "private_key": "private-key"}
_PUBLIC_RE = re.compile(r"^(ssh-(rsa|ed25519|dss)|ecdsa-sha2-nistp\d+|sk-(ssh|ecdsa)-\S+)\s+[A-Za-z0-9+/=]+")


class SecretRefError(ValueError):
    pass


# ── Catalog of saved keys ─────────────────────────────────────────────────────

def _walk(root: str, rel: str, depth: int, out: List[Dict[str, Any]]) -> None:
    try:
        listing = sf.list_dir(root, rel)
    except sf.SecureFileError:
        return
    for e in listing.get("entries", []):
        path = f"{rel}/{e['name']}" if rel else e["name"]
        if e.get("type") == "dir" and depth < MAX_DEPTH:
            _walk(root, path, depth + 1, out)
        elif e.get("type") == "file" and e.get("kind") in ("public-key", "private-key"):
            out.append({"id": f"{root}:{path}", "root": root, "path": path, "name": e["name"], "kind": e["kind"],
                        "size": e.get("size"), "modified": e.get("modified")})


def fingerprint(public_text: str) -> Optional[str]:
    """OpenSSH-style SHA256 fingerprint of an ``ssh-…`` public key line."""
    m = _PUBLIC_RE.match(public_text.strip())
    if not m:
        return None
    try:
        blob = base64.b64decode(public_text.split()[1], validate=True)
    except (ValueError, IndexError):
        return None
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")


def catalog() -> List[Dict[str, Any]]:
    roots = sf.storage_roots()
    out: List[Dict[str, Any]] = []
    for root in KEY_ROOTS:
        if root in roots:
            _walk(root, "", 1, out)
    for item in out:
        item["root_label"] = roots[item["root"]].label
        if item["kind"] == "public-key":
            try:
                text = sf.read_bytes(item["root"], item["path"], limit=16 * 1024)[0].decode("utf-8", "replace")
                item["fingerprint"] = fingerprint(text)
                parts = text.split()
                item["key_type"] = parts[0] if parts else None
                item["comment"] = " ".join(parts[2:])[:80] if len(parts) > 2 else None
            except (sf.SecureFileError, OSError):
                pass
    return out


def _find(ref_id: str) -> Dict[str, Any]:
    root, _, path = str(ref_id or "").partition(":")
    for item in catalog():
        if item["root"] == root and item["path"] == path:
            return item
    raise SecretRefError("That saved key no longer exists")


def public_key_text(ref_id: str) -> str:
    item = _find(ref_id)
    if item["kind"] != "public-key":
        raise SecretRefError("Only public keys can be shown")
    return sf.read_bytes(item["root"], item["path"], limit=16 * 1024)[0].decode("utf-8", "replace").strip()


# ── Resolution ────────────────────────────────────────────────────────────────

def _check_key(text: str, kind: str) -> str:
    text = text.replace("\r\n", "\n").strip()
    if not text:
        raise SecretRefError("The key is empty")
    if kind == "private_key":
        if "PRIVATE KEY-----" not in text:
            raise SecretRefError("That is not a private key (expected -----BEGIN … PRIVATE KEY-----)")
        return text + "\n"
    if kind == "public_key":
        if "PRIVATE KEY-----" in text:
            raise SecretRefError("A private key was given where a public key is expected")
        if not (_PUBLIC_RE.match(text) or text.startswith("-----BEGIN PUBLIC KEY-----")):
            raise SecretRefError("That is not a public key (expected ssh-ed25519 / ssh-rsa / ecdsa-… or a PEM public key)")
        return text
    return text


def resolve(refs: Dict[str, Dict[str, Any]], field_kinds: Optional[Dict[str, str]] = None
            ) -> Tuple[Dict[str, str], Dict[str, str], Set[str]]:
    """
    Turn references into ``(values, files, secret_names)``:
      values        variable → text to pass as an extra var
      files         variable → content to write to a 0600 temp file (variable gets its path)
      secret_names  variables whose values must be masked in logs, history and output
    """
    values: Dict[str, str] = {}
    files: Dict[str, str] = {}
    secret: Set[str] = set()
    for var, ref in (refs or {}).items():
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]{0,99}$", var or ""):
            raise SecretRefError(f"Invalid variable name: {var!r}")
        if not isinstance(ref, dict):
            raise SecretRefError(f"{var}: invalid reference")
        # the schema decides; a client-supplied kind is only a fallback for fields the scanner doesn't know yet
        kind = (field_kinds or {}).get(var) or (ref.get("kind") if ref.get("kind") in ("public_key", "private_key", "password") else "password")
        source = ref.get("source")
        if source == "store":
            item = _find(ref.get("id"))
            want = KINDS.get(kind)
            if want and item["kind"] != want:
                raise SecretRefError(f"{var}: {item['name']} is a {item['kind'].replace('-', ' ')}, not a {want.replace('-', ' ')}")
            try:
                text = sf.read_bytes(item["root"], item["path"])[0].decode("utf-8")
            except UnicodeDecodeError:
                raise SecretRefError(f"{var}: {item['name']} is not a text key file")
            text = _check_key(text, kind)
        elif source == "inline":
            text = str(ref.get("content") or "")
            if len(text) > MAX_INLINE:
                raise SecretRefError(f"{var}: the key is larger than 64 KiB")
            text = _check_key(text, kind) if kind in KINDS else text
        elif source == "vault":
            from .ansible_vault import get_ansible_vault_manager
            try:
                text = get_ansible_vault_manager().get_variable(str(ref.get("vault") or ""), str(ref.get("password") or ""),
                                                                str(ref.get("key") or ""))
            except PermissionError:
                raise SecretRefError(f"{var}: wrong password for vault {ref.get('vault')}")
            except (FileNotFoundError, KeyError) as exc:
                raise SecretRefError(f"{var}: {exc}")
            text = "" if text is None else str(text)
            if kind in KINDS:
                text = _check_key(text, kind)
        else:
            raise SecretRefError(f"{var}: unknown source {source!r}")

        if kind != "public_key":
            secret.add(var)
        if ref.get("as") == "path" or (kind == "private_key" and ref.get("as") != "content"):
            files[var] = text
        else:
            values[var] = text
    return values, files, secret
