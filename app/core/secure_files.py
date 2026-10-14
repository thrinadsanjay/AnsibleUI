"""
Secure credential and configuration file storage.

Security model
──────────────
* Files live only under an allowlist of storage roots (``storage_roots``).
  The API addresses files as ``(root_id, relative_path)``; absolute paths are
  never accepted.
* Every path component is validated (no ``..``, no hidden names, restricted
  character set) and the tree is walked with ``dir_fd`` + ``O_NOFOLLOW`` so a
  symlink planted anywhere below a root cannot redirect a read or write.
* Writes are atomic (temp file + rename) and default to mode 0600; new
  directories are 0700. Existing files are never replaced unless the caller
  explicitly asks to overwrite.
* Roots outside the application's data directory (e.g. ``~/.oci``) are
  *privileged*: callers must pass an explicit confirmation flag.
* Contents of private keys are never returned unless the caller explicitly
  requests a reveal; values of secret-looking keys in config files are masked.
"""

import configparser
import errno
import grp
import hashlib
import io
import json
import os
import pwd
import re
import secrets
import stat
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .redaction import REDACTED, is_secret_key

MAX_FILE_BYTES = 1024 * 1024          # uploads / edits
MAX_TEXT_VIEW_BYTES = 256 * 1024      # files shown in the editor
MAX_DEPTH = 6
NAME_RE = re.compile(r"^[A-Za-z0-9@][A-Za-z0-9._@+=,-]{0,127}$")
FILE_MODES = {0o600, 0o400, 0o640, 0o644}
DIR_MODES = {0o700, 0o750, 0o755}
SENSITIVE_EXTS = {".pem", ".key", ".p12", ".pfx", ".jks", ".kdbx"}
PRIVATE_KEY_MARK = b"PRIVATE KEY-----"


class SecureFileError(Exception):
    status = 400


class NotFound(SecureFileError):
    status = 404


class Conflict(SecureFileError):
    status = 409


class Forbidden(SecureFileError):
    status = 403


# ── Storage roots ─────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class StorageRoot:
    id: str
    label: str
    path: Path
    privileged: bool
    description: str


def storage_roots() -> Dict[str, StorageRoot]:
    """The allowlist. Extra roots can be added with ``CREDENTIAL_EXTRA_ROOTS`` (JSON list)."""
    home = Path("~").expanduser()
    data_dir = Path(os.environ.get("DB_DIR", "./data")).resolve()
    roots = [
        StorageRoot("app", "Application secret store", data_dir / "secrets", False,
                    "Private store inside the persistent data volume (0700). Recommended for keys and configs."),
        StorageRoot("oci", "OCI CLI/SDK directory", home / ".oci", True,
                    "Default location read by the OCI SDK and the oracle.oci collection (~/.oci/config)."),
        StorageRoot("ssh", "SSH directory", home / ".ssh", True,
                    "SSH keys and known_hosts of the service user."),
    ]
    extra = os.environ.get("CREDENTIAL_EXTRA_ROOTS", "").strip()
    if extra:
        try:
            for item in json.loads(extra):
                rid = str(item["id"])
                if re.match(r"^[a-z][a-z0-9_-]{0,31}$", rid) and Path(item["path"]).is_absolute():
                    roots.append(StorageRoot(rid, str(item.get("label") or rid), Path(item["path"]),
                                             bool(item.get("privileged", True)), str(item.get("description", ""))))
        except (ValueError, KeyError, TypeError):
            pass
    return {r.id: r for r in roots}


def get_root(root_id: str) -> StorageRoot:
    roots = storage_roots()
    if root_id not in roots:
        raise NotFound(f"Unknown storage location '{root_id}'")
    return roots[root_id]


def _read_only_reason(path: Path) -> Optional[str]:
    probe = path if path.exists() else path.parent
    try:
        if os.statvfs(probe).f_flag & os.ST_RDONLY:
            return f"{probe} is on a read-only mount"
    except OSError:
        return None
    if not os.access(probe, os.W_OK | os.X_OK):
        return f"{probe} is not writable by the service user"
    return None


def describe_roots() -> List[Dict[str, Any]]:
    out = []
    for r in storage_roots().values():
        out.append({
            "id": r.id,
            "label": r.label,
            "path": str(r.path),
            "privileged": r.privileged,
            "description": r.description,
            "exists": r.path.is_dir(),
            "read_only_reason": _read_only_reason(r.path),
        })
    return out


# ── Path handling ─────────────────────────────────────────────────────────────

def split_rel_path(rel: str, allow_empty: bool = True) -> List[str]:
    rel = (rel or "").strip()
    if rel.startswith("/") or "\\" in rel or "\x00" in rel:
        raise SecureFileError("Paths must be relative to the storage location")
    parts = [p for p in rel.split("/") if p != ""]
    if not parts and not allow_empty:
        raise SecureFileError("A file or folder name is required")
    if len(parts) > MAX_DEPTH:
        raise SecureFileError("Path is nested too deeply")
    for p in parts:
        validate_name(p)
    return parts


def validate_name(name: str) -> str:
    if not NAME_RE.match(name or "") or name in (".", ".."):
        raise SecureFileError(
            f"Invalid name '{name}'. Use letters, digits and . _ - @ + = , (must not start with '.')"
        )
    return name


def _open_root(root: StorageRoot, create: bool = False) -> int:
    path = str(root.path)
    if create and not root.path.exists():
        try:
            os.makedirs(path, mode=0o700, exist_ok=True)
        except OSError as exc:
            raise _os_error(exc, root.path)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise _os_error(exc, root.path)
    return fd


def _walk_dirs(root_fd: int, parts: List[str], create: bool = False) -> int:
    """Open directory ``parts`` below ``root_fd`` without following symlinks. Caller closes the fd."""
    fd = os.dup(root_fd)
    try:
        for p in parts:
            if create:
                try:
                    os.mkdir(p, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            try:
                nfd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise SecureFileError(f"'{p}' is not a directory (symlinks are not followed)")
                raise _os_error(exc, Path(p))
            os.close(fd)
            fd = nfd
        return fd
    except BaseException:
        os.close(fd)
        raise


def _os_error(exc: OSError, path: Path) -> SecureFileError:
    if exc.errno == errno.ENOENT:
        return NotFound(f"{path.name or path} does not exist")
    if exc.errno == errno.EROFS:
        return Forbidden(f"{path} is on a read-only filesystem")
    if exc.errno in (errno.EACCES, errno.EPERM):
        return Forbidden(f"Permission denied for {path}")
    if exc.errno == errno.ELOOP:
        return SecureFileError("Symbolic links are not followed")
    return SecureFileError(f"{path}: {exc.strerror}")


class _Location:
    """An opened parent directory plus the final path component."""

    def __init__(self, root: StorageRoot, parts: List[str], create_parents: bool = False,
                 create_root: bool = False):
        self.root = root
        self.parts = parts
        self.name = parts[-1] if parts else ""
        self._root_fd = _open_root(root, create=create_root or create_parents)
        try:
            self.dir_fd = _walk_dirs(self._root_fd, parts[:-1], create=create_parents)
        except BaseException:
            os.close(self._root_fd)
            raise

    @property
    def display_path(self) -> str:
        return str(self.root.path.joinpath(*self.parts)) if self.parts else str(self.root.path)

    def lstat(self) -> Optional[os.stat_result]:
        try:
            return os.stat(self.name, dir_fd=self.dir_fd, follow_symlinks=False)
        except FileNotFoundError:
            return None

    def close(self) -> None:
        os.close(self.dir_fd)
        os.close(self._root_fd)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


# ── Classification ────────────────────────────────────────────────────────────

def classify(name: str, head: bytes) -> str:
    lower = name.lower()
    if PRIVATE_KEY_MARK in head:
        return "private-key"
    if b"-----BEGIN CERTIFICATE-----" in head:
        return "certificate"
    if b"-----BEGIN PUBLIC KEY-----" in head or lower.endswith(".pub") or head.startswith((b"ssh-", b"ecdsa-")):
        return "public-key"
    if lower == "config" and (b"tenancy" in head or b"fingerprint" in head):
        return "oci-config"
    if lower in ("config", "known_hosts", "authorized_keys") or lower.endswith((".cfg", ".conf", ".ini", ".yml", ".yaml", ".json", ".env")):
        return "config"
    if os.path.splitext(lower)[1] in SENSITIVE_EXTS:
        return "private-key"
    if b"\x00" in head:
        return "binary"
    return "text"


def is_sensitive_kind(kind: str) -> bool:
    return kind in ("private-key", "oci-config", "config")


def _owner(uid: int) -> str:
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def _group(gid: int) -> str:
    try:
        return grp.getgrgid(gid).gr_name
    except KeyError:
        return str(gid)


def _perm_warning(kind: str, mode: int) -> Optional[str]:
    if kind in ("private-key", "oci-config") and mode & 0o077:
        return "Readable by group/others — use 0600"
    return None


def _entry(name: str, st: os.stat_result, head: bytes = b"") -> Dict[str, Any]:
    mode = stat.S_IMODE(st.st_mode)
    if stat.S_ISDIR(st.st_mode):
        ftype, kind = "dir", "directory"
    elif stat.S_ISLNK(st.st_mode):
        ftype, kind = "symlink", "symlink"
    elif stat.S_ISREG(st.st_mode):
        ftype, kind = "file", classify(name, head)
    else:
        ftype, kind = "other", "special"
    return {
        "name": name,
        "type": ftype,
        "kind": kind,
        "size": st.st_size,
        "mode": f"{mode:04o}",
        "owner": _owner(st.st_uid),
        "group": _group(st.st_gid),
        "modified": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
        "sensitive": ftype == "file" and is_sensitive_kind(kind),
        "warning": _perm_warning(kind, mode) if ftype == "file" else None,
    }


def _read_head(dir_fd: int, name: str, size: int = 4096) -> bytes:
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    except OSError:
        return b""
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return b""
        return os.read(fd, size)
    finally:
        os.close(fd)


# ── Read operations ───────────────────────────────────────────────────────────

def list_dir(root_id: str, rel: str = "") -> Dict[str, Any]:
    root = get_root(root_id)
    parts = split_rel_path(rel)
    if not root.path.exists():
        return {"root": root_id, "path": "/".join(parts), "abs_path": str(root.path), "entries": [], "exists": False}
    root_fd = _open_root(root)
    try:
        dfd = _walk_dirs(root_fd, parts)
    finally:
        os.close(root_fd)
    try:
        entries = []
        for name in sorted(os.listdir(dfd), key=str.lower):
            if name.startswith("."):
                continue
            try:
                st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
            except OSError:
                continue
            head = _read_head(dfd, name) if stat.S_ISREG(st.st_mode) else b""
            entries.append(_entry(name, st, head))
        entries.sort(key=lambda e: (e["type"] != "dir", e["name"].lower()))
    finally:
        os.close(dfd)
    return {
        "root": root_id,
        "path": "/".join(parts),
        "abs_path": str(root.path.joinpath(*parts)),
        "entries": entries,
        "exists": True,
    }


def _open_regular(loc: _Location, flags: int = os.O_RDONLY) -> Tuple[int, os.stat_result]:
    try:
        fd = os.open(loc.name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=loc.dir_fd)
    except OSError as exc:
        raise _os_error(exc, Path(loc.display_path))
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        raise SecureFileError("Only regular files can be opened")
    return fd, st


def read_bytes(root_id: str, rel: str, limit: int = MAX_FILE_BYTES) -> Tuple[bytes, Dict[str, Any]]:
    parts = split_rel_path(rel, allow_empty=False)
    with _Location(get_root(root_id), parts) as loc:
        fd, st = _open_regular(loc)
        try:
            if st.st_size > limit:
                raise SecureFileError(f"File is larger than {limit // 1024} KiB")
            data = b""
            while len(data) <= limit:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                data += chunk
        finally:
            os.close(fd)
        return data, _entry(loc.name, st, data[:4096])


_KV_LINE = re.compile(r"^(\s*[\"']?)([A-Za-z0-9_.\-]+)([\"']?\s*[:=]\s*)(.+?)(\s*)$")


def mask_config_text(text: str) -> str:
    """Mask values of secret-looking keys in INI / YAML / dotenv style text."""
    out = []
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        nl = line[len(body):]
        m = _KV_LINE.match(body)
        if m and is_secret_key(m.group(2)) and m.group(4).strip() not in ("", "''", '""'):
            body = f"{m.group(1)}{m.group(2)}{m.group(3)}{REDACTED}{m.group(5)}"
        out.append(body + nl)
    return "".join(out)


def etag_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:32]


def read_text(root_id: str, rel: str, reveal: bool = False) -> Dict[str, Any]:
    """
    Return file metadata and (possibly masked) text content.

    * private keys: content omitted unless ``reveal``
    * config files: secret values masked unless ``reveal``
    """
    data, meta = read_bytes(root_id, rel, limit=MAX_TEXT_VIEW_BYTES)
    kind = meta["kind"]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return {**meta, "editable": False, "content": None, "masked": False, "etag": etag_of(data),
                "message": "Binary file — download it instead"}
    result = {**meta, "editable": True, "etag": etag_of(data), "masked": False}
    if kind == "private-key" and not reveal:
        result.update(content=None, masked=True, message="Private key content is hidden. Reveal it explicitly to edit.")
    elif is_sensitive_kind(kind) and not reveal:
        masked = mask_config_text(text)
        result.update(content=masked, masked=masked != text,
                      message="Secret values are masked." if masked != text else None)
        if masked != text:
            result["editable"] = False
    else:
        result.update(content=text, message=None)
    return result


# ── Write operations ──────────────────────────────────────────────────────────

def _require_privilege(root: StorageRoot, confirmed: bool) -> None:
    if root.privileged and not confirmed:
        raise Forbidden(
            f"'{root.label}' ({root.path}) is a privileged location. Confirm the privileged write to continue."
        )


def _check_writable(root: StorageRoot) -> None:
    reason = _read_only_reason(root.path)
    if reason:
        raise Forbidden(f"Cannot write to {root.label}: {reason}")


def _publish_new(tmp: str, loc: "_Location") -> None:
    """Move *tmp* to ``loc.name`` only if that name does not exist yet."""
    try:
        # link() fails if the name appeared meanwhile, so nothing is clobbered silently
        os.link(tmp, loc.name, src_dir_fd=loc.dir_fd, dst_dir_fd=loc.dir_fd, follow_symlinks=False)
    except OSError as exc:
        if exc.errno not in (errno.EPERM, errno.EOPNOTSUPP, errno.EXDEV, errno.EMLINK):
            raise
        # Filesystem without hard links: fall back to a checked rename.
        if loc.lstat() is not None:
            raise FileExistsError(errno.EEXIST, "exists")
        os.rename(tmp, loc.name, src_dir_fd=loc.dir_fd, dst_dir_fd=loc.dir_fd)
        return
    os.unlink(tmp, dir_fd=loc.dir_fd)


def write_file(
    root_id: str,
    rel: str,
    data: bytes,
    *,
    overwrite: bool = False,
    expected_etag: Optional[str] = None,
    mode: Optional[int] = None,
    privileged_confirmed: bool = False,
    create_parents: bool = False,
) -> Dict[str, Any]:
    root = get_root(root_id)
    _require_privilege(root, privileged_confirmed)
    _check_writable(root)
    parts = split_rel_path(rel, allow_empty=False)
    if len(data) > MAX_FILE_BYTES:
        raise SecureFileError(f"File exceeds the {MAX_FILE_BYTES // 1024} KiB limit")
    if mode is not None and mode not in FILE_MODES:
        raise SecureFileError("Unsupported file mode")
    is_private_key = PRIVATE_KEY_MARK in data[:65536]
    if is_private_key and mode is not None and mode & 0o077:
        raise SecureFileError("Private keys must not be readable by group or others (use 0600 or 0400)")

    with _Location(root, parts, create_parents=create_parents, create_root=True) as loc:
        existing = loc.lstat()
        if existing is not None:
            if stat.S_ISLNK(existing.st_mode) or not stat.S_ISREG(existing.st_mode):
                raise Conflict(f"'{loc.name}' exists and is not a regular file")
            if not overwrite:
                raise Conflict(f"'{loc.name}' already exists. Confirm the overwrite to replace it.")
            if expected_etag:
                current, _ = read_bytes(root_id, rel)
                if etag_of(current) != expected_etag:
                    raise Conflict("The file changed since it was opened. Reload it and try again.")
        final_mode = mode if mode is not None else (
            stat.S_IMODE(existing.st_mode) if existing is not None and not is_private_key else 0o600
        )
        if is_private_key:
            final_mode &= 0o700

        tmp = f".tmp-{secrets.token_hex(8)}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=loc.dir_fd)
        try:
            try:
                view = memoryview(data)
                while view:
                    n = os.write(fd, view)
                    view = view[n:]
                if existing is not None:
                    try:
                        os.fchown(fd, existing.st_uid, existing.st_gid)   # preserve ownership
                    except PermissionError:
                        pass
                os.fchmod(fd, final_mode)
                os.fsync(fd)
            finally:
                os.close(fd)
            if existing is not None:
                os.replace(tmp, loc.name, src_dir_fd=loc.dir_fd, dst_dir_fd=loc.dir_fd)
            else:
                _publish_new(tmp, loc)
        except FileExistsError:
            os.unlink(tmp, dir_fd=loc.dir_fd)
            raise Conflict(f"'{loc.name}' already exists")
        except OSError as exc:
            try:
                os.unlink(tmp, dir_fd=loc.dir_fd)
            except OSError:
                pass
            raise _os_error(exc, Path(loc.display_path))
        st = os.stat(loc.name, dir_fd=loc.dir_fd, follow_symlinks=False)
        return {**_entry(loc.name, st, data[:4096]), "path": "/".join(parts), "abs_path": loc.display_path,
                "replaced": existing is not None}


def make_dir(root_id: str, rel: str, privileged_confirmed: bool = False) -> Dict[str, Any]:
    root = get_root(root_id)
    _require_privilege(root, privileged_confirmed)
    _check_writable(root)
    parts = split_rel_path(rel, allow_empty=False)
    with _Location(root, parts, create_parents=True) as loc:
        try:
            os.mkdir(loc.name, 0o700, dir_fd=loc.dir_fd)
        except FileExistsError:
            raise Conflict(f"'{loc.name}' already exists")
        except OSError as exc:
            raise _os_error(exc, Path(loc.display_path))
        st = os.stat(loc.name, dir_fd=loc.dir_fd, follow_symlinks=False)
        return {**_entry(loc.name, st), "abs_path": loc.display_path}


def rename(root_id: str, rel: str, new_name: str, privileged_confirmed: bool = False) -> Dict[str, Any]:
    root = get_root(root_id)
    _require_privilege(root, privileged_confirmed)
    _check_writable(root)
    parts = split_rel_path(rel, allow_empty=False)
    validate_name(new_name)
    with _Location(root, parts) as loc:
        st = loc.lstat()
        if st is None:
            raise NotFound(f"'{loc.name}' does not exist")
        if stat.S_ISLNK(st.st_mode):
            raise SecureFileError("Symbolic links cannot be renamed here")
        try:
            os.stat(new_name, dir_fd=loc.dir_fd, follow_symlinks=False)
            raise Conflict(f"'{new_name}' already exists")
        except FileNotFoundError:
            pass
        try:
            os.rename(loc.name, new_name, src_dir_fd=loc.dir_fd, dst_dir_fd=loc.dir_fd)
        except OSError as exc:
            raise _os_error(exc, Path(loc.display_path))
        st = os.stat(new_name, dir_fd=loc.dir_fd, follow_symlinks=False)
        return _entry(new_name, st)


def delete(root_id: str, rel: str, confirm_name: str, privileged_confirmed: bool = False) -> Dict[str, Any]:
    root = get_root(root_id)
    _require_privilege(root, privileged_confirmed)
    _check_writable(root)
    parts = split_rel_path(rel, allow_empty=False)
    if confirm_name != parts[-1]:
        raise SecureFileError("Type the exact file name to confirm the deletion")
    with _Location(root, parts) as loc:
        st = loc.lstat()
        if st is None:
            raise NotFound(f"'{loc.name}' does not exist")
        try:
            if stat.S_ISDIR(st.st_mode):
                os.rmdir(loc.name, dir_fd=loc.dir_fd)
            else:
                os.unlink(loc.name, dir_fd=loc.dir_fd)
        except OSError as exc:
            if exc.errno == errno.ENOTEMPTY:
                raise Conflict("Only empty folders can be deleted")
            raise _os_error(exc, Path(loc.display_path))
        return {"deleted": loc.display_path, "type": "dir" if stat.S_ISDIR(st.st_mode) else "file"}


def set_mode(root_id: str, rel: str, mode: int, privileged_confirmed: bool = False) -> Dict[str, Any]:
    root = get_root(root_id)
    _require_privilege(root, privileged_confirmed)
    _check_writable(root)
    parts = split_rel_path(rel, allow_empty=False)
    with _Location(root, parts) as loc:
        st = loc.lstat()
        if st is None:
            raise NotFound(f"'{loc.name}' does not exist")
        if stat.S_ISLNK(st.st_mode):
            raise SecureFileError("Symbolic links are not supported")
        is_dir = stat.S_ISDIR(st.st_mode)
        if mode not in (DIR_MODES if is_dir else FILE_MODES):
            raise SecureFileError("Unsupported mode for this item")
        if not is_dir and mode & 0o077 and PRIVATE_KEY_MARK in _read_head(loc.dir_fd, loc.name, 65536):
            raise SecureFileError("Private keys must not be readable by group or others")
        flags = os.O_RDONLY | os.O_NOFOLLOW | (os.O_DIRECTORY if is_dir else os.O_NONBLOCK)
        fd = os.open(loc.name, flags, dir_fd=loc.dir_fd)
        try:
            os.fchmod(fd, mode)
            st = os.fstat(fd)
        finally:
            os.close(fd)
        return _entry(loc.name, st, b"" if is_dir else _read_head(loc.dir_fd, loc.name))


def resolve_abs(root_id: str, rel: str) -> str:
    """Absolute path of a stored item (for display / config references only)."""
    root = get_root(root_id)
    return str(root.path.joinpath(*split_rel_path(rel)))


def locate_abs(abs_path: str) -> Optional[Tuple[str, str]]:
    """Map an absolute path back to ``(root_id, rel)`` if it lies inside an allowlisted root."""
    p = Path(os.path.expanduser(abs_path))
    if not p.is_absolute():
        return None
    for r in storage_roots().values():
        try:
            rel = p.relative_to(r.path)
        except ValueError:
            continue
        try:
            split_rel_path(str(rel), allow_empty=False)
        except SecureFileError:
            return None
        return r.id, str(rel)
    return None


# ── OCI helpers ───────────────────────────────────────────────────────────────

OCI_PROFILE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
OCI_USER_RE = re.compile(r"^ocid1\.user\.[a-z0-9-]+\.[a-z0-9-]*\.[A-Za-z0-9._-]+$")
OCI_TENANCY_RE = re.compile(r"^ocid1\.tenancy\.[a-z0-9-]+\.[a-z0-9-]*\.[A-Za-z0-9._-]+$")
OCI_FINGERPRINT_RE = re.compile(r"^([0-9a-f]{2}:){15}[0-9a-f]{2}$")
OCI_REGION_RE = re.compile(r"^[a-z]{2,}(-[a-z0-9]+){1,3}$")


def build_oci_config(existing_text: str, profile: str, values: Dict[str, str]) -> str:
    """Add or replace one profile in an OCI config file (other profiles are kept)."""
    if not OCI_PROFILE_RE.match(profile or ""):
        raise SecureFileError("Invalid profile name")
    checks = {
        "user": (OCI_USER_RE, "user must be a user OCID (ocid1.user...)"),
        "tenancy": (OCI_TENANCY_RE, "tenancy must be a tenancy OCID (ocid1.tenancy...)"),
        "fingerprint": (OCI_FINGERPRINT_RE, "fingerprint must be 16 colon-separated hex pairs"),
        "region": (OCI_REGION_RE, "region must look like ap-hyderabad-1"),
    }
    clean: Dict[str, str] = {}
    for key, (regex, msg) in checks.items():
        val = (values.get(key) or "").strip()
        if key == "fingerprint":
            val = val.lower()
        if not regex.match(val):
            raise SecureFileError(msg)
        clean[key] = val
    key_file = (values.get("key_file") or "").strip()
    if not key_file.startswith(("/", "~/")) or any(c in key_file for c in "\r\n\x00"):
        raise SecureFileError("key_file must be an absolute path")
    clean["key_file"] = key_file
    pass_phrase = values.get("pass_phrase")
    if pass_phrase:
        if any(c in pass_phrase for c in "\r\n\x00"):
            raise SecureFileError("Invalid pass phrase")
        clean["pass_phrase"] = pass_phrase

    parser = configparser.ConfigParser(interpolation=None, default_section="__oci_none__")
    parser.optionxform = str  # keep key case
    if existing_text.strip():
        try:
            parser.read_string(existing_text)
        except configparser.Error as exc:
            raise SecureFileError(f"The existing config file could not be parsed: {exc}")
    if parser.has_section(profile):
        parser.remove_section(profile)
    parser.add_section(profile)
    for k in ("user", "fingerprint", "tenancy", "region", "key_file", "pass_phrase"):
        if k in clean:
            parser.set(profile, k, clean[k])
    buf = io.StringIO()
    parser.write(buf, space_around_delimiters=False)
    return buf.getvalue()


def parse_oci_config(text: str) -> Dict[str, Dict[str, str]]:
    parser = configparser.ConfigParser(interpolation=None, default_section="__oci_none__")
    parser.optionxform = str
    parser.read_string(text)
    return {s: dict(parser.items(s)) for s in parser.sections()}


def public_key_fingerprint(key_pem: bytes, pass_phrase: Optional[str]) -> str:
    """OCI API key fingerprint: MD5 of the DER-encoded public key."""
    from cryptography.hazmat.primitives import serialization

    key = serialization.load_pem_private_key(
        key_pem, password=pass_phrase.encode() if pass_phrase else None
    )
    der = key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    digest = hashlib.md5(der).hexdigest()  # noqa: S324 - OCI defines the fingerprint as MD5
    return ":".join(digest[i:i + 2] for i in range(0, 32, 2))
