"""
Ansible Galaxy role / collection management.

Installs go to an explicit target (``ansible_env.galaxy_target``) with
``ansible-galaxy ... -p <target>`` and the same environment playbook runs use,
so a newly installed role or collection is resolvable by the next execution.
Only items inside that target directory can be removed from the UI.
"""

import asyncio
import json
import os
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from ..config import get_settings
from . import ansible_env
from .admin_jobs import AdminJob, job_manager

INSTALL_TIMEOUT = 900
LIST_TIMEOUT = 90

ROLE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}\.[A-Za-z0-9][A-Za-z0-9_-]{0,99}$")
COLLECTION_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_]{0,63}\.[a-z0-9][a-z0-9_]{0,63}$")
VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+_-]{0,63}$")
COLLECTION_OPERATORS = {"==", ">=", "<=", ">", "<", "!="}


class GalaxyError(ValueError):
    pass


# ── Helpers ───────────────────────────────────────────────────────────────────

def _galaxy_bin() -> str:
    path = ansible_env.find_ansible_binary("ansible-galaxy")
    if not path:
        raise GalaxyError("ansible-galaxy was not found on PATH. Install ansible-core in the execution environment.")
    return path


def _work_dir() -> Optional[str]:
    base = get_settings().base_dir
    return str(base) if base.is_dir() else None


def _env() -> Dict[str, str]:
    # Playbooks run from their own directory, so a project-level ansible.cfg in the
    # base path does not apply to them; resolve paths the way a playbook run sees them.
    return ansible_env.build_ansible_env(None)


def _ensure_target_writable(path: Path) -> None:
    try:
        path.mkdir(parents=True, exist_ok=True)
    except PermissionError:
        raise GalaxyError(f"Cannot create {path}: permission denied for the service user") from None
    except OSError as exc:
        raise GalaxyError(f"Cannot create {path}: {exc.strerror}") from None
    if not os.access(path, os.W_OK | os.X_OK):
        raise GalaxyError(f"{path} is not writable by the service user")


def _check_mode() -> None:
    if ansible_env.is_remote_mode():
        raise GalaxyError(
            "Execution mode is 'remote': playbooks run on the remote server, so roles and collections "
            "must be installed there."
        )


def validate_role(name: str, version: str = "") -> str:
    name, version = (name or "").strip(), (version or "").strip()
    if not ROLE_NAME_RE.match(name):
        raise GalaxyError("Role names must look like 'namespace.role' (letters, digits, '-', '_')")
    if version:
        if not VERSION_RE.match(version):
            raise GalaxyError("Invalid role version")
        return f"{name},{version}"
    return name


def validate_collection(name: str, version: str = "", operator: str = "==") -> str:
    name, version = (name or "").strip(), (version or "").strip()
    if not COLLECTION_NAME_RE.match(name):
        raise GalaxyError("Collection names must look like 'namespace.collection' (lowercase letters, digits, '_')")
    if version:
        if operator not in COLLECTION_OPERATORS:
            raise GalaxyError("Unsupported version operator")
        if not VERSION_RE.match(version):
            raise GalaxyError("Invalid collection version")
        return f"{name}:{operator}{version}"
    return name


async def _run(argv: List[str], timeout: int = LIST_TIMEOUT):
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=_env(),
        cwd=_work_dir(),
        start_new_session=True,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise GalaxyError(f"ansible-galaxy timed out after {timeout}s") from None
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


# ── Overview ──────────────────────────────────────────────────────────────────

def overview() -> Dict[str, Any]:
    paths = ansible_env.effective_search_paths(None)
    target = ansible_env.galaxy_target()
    galaxy = ansible_env.find_ansible_binary("ansible-galaxy")
    ui = ansible_env.settings_manager.get()
    problems = []
    if not galaxy:
        problems.append("ansible-galaxy was not found on PATH")
    if ansible_env.is_remote_mode():
        problems.append("Execution mode is 'remote'; installs here would not reach the remote Ansible server")
    return {
        "target": target.to_dict(),
        "shared_dir": ui.galaxy_shared_dir,
        "base_path": str(get_settings().base_dir),
        "user_home": str(Path("~").expanduser()),
        "ansible_galaxy": galaxy,
        "ansible_cfg": str(paths["config_file"]) if paths["config_file"] else None,
        "roles_paths": [{"path": str(p), "exists": p.is_dir(), "target": p == target.roles_path} for p in paths["roles"]],
        "collections_paths": [
            {"path": str(p), "exists": p.is_dir(), "target": p == target.collections_path}
            for p in paths["collections"]
        ],
        "problems": problems,
    }


# ── Roles ─────────────────────────────────────────────────────────────────────

def _role_version(role_dir: Path) -> str:
    info = role_dir / "meta" / ".galaxy_install_info"
    try:
        data = yaml.safe_load(info.read_text(encoding="utf-8")) or {}
        return str(data.get("version") or "")
    except (OSError, yaml.YAMLError, AttributeError):
        return ""


def list_roles() -> List[Dict[str, Any]]:
    paths = ansible_env.effective_search_paths(None)["roles"]
    target = ansible_env.galaxy_target().roles_path
    roles: List[Dict[str, Any]] = []
    seen = set()
    for base in paths:
        if not base.is_dir():
            continue
        try:
            entries = sorted(base.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        for d in entries:
            if not d.is_dir() or d.name.startswith("."):
                continue
            if not ((d / "tasks").is_dir() or (d / "meta").is_dir()):
                continue
            version = _role_version(d)
            roles.append({
                "name": d.name,
                "version": version,
                "path": str(base),
                "galaxy": bool(version) or (d / "meta" / ".galaxy_install_info").exists(),
                "managed": base == target,
                "shadowed": d.name in seen,   # an earlier path provides a role with the same name
            })
            seen.add(d.name)
    return roles


async def install_role(name: str, version: str, user: str, force: bool = False) -> AdminJob:
    _check_mode()
    spec = validate_role(name, version)
    target = ansible_env.galaxy_target().roles_path
    _ensure_target_writable(target)
    argv = [_galaxy_bin(), "role", "install", "--roles-path", str(target), "--timeout", "60"]
    if force:
        argv.append("--force")
    argv.append(spec)
    return job_manager.start(
        kind="galaxy", action="reinstall role" if force else "install role", target=spec,
        command=argv, user=user, timeout=INSTALL_TIMEOUT, env=_env(), cwd=_work_dir(),
    )


async def remove_role(name: str, user: str) -> AdminJob:
    _check_mode()
    name = (name or "").strip()
    if not ROLE_NAME_RE.match(name) and not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$", name):
        raise GalaxyError("Invalid role name")
    target = ansible_env.galaxy_target().roles_path
    role_dir = target / name
    if role_dir.is_symlink() or not role_dir.is_dir():
        raise GalaxyError(f"Role '{name}' is not installed in the managed roles path ({target})")
    argv = [_galaxy_bin(), "role", "remove", "--roles-path", str(target), name]
    return job_manager.start(
        kind="galaxy", action="remove role", target=name, command=argv, user=user,
        timeout=LIST_TIMEOUT, env=_env(), cwd=_work_dir(),
    )


# ── Collections ───────────────────────────────────────────────────────────────

async def list_collections() -> List[Dict[str, Any]]:
    rc, out, err = await _run([_galaxy_bin(), "collection", "list", "--format", "json"])
    if rc != 0:
        msg = (err or out).strip().splitlines()
        raise GalaxyError(msg[-1] if msg else "ansible-galaxy collection list failed")
    try:
        data = json.loads(out or "{}")
    except json.JSONDecodeError:
        raise GalaxyError("Unexpected output from ansible-galaxy collection list") from None
    target = ansible_env.galaxy_target().collections_path
    managed_root = target / "ansible_collections"
    items: List[Dict[str, Any]] = []
    seen = set()
    for path, colls in data.items():
        p = Path(path)
        for fqcn, meta in sorted((colls or {}).items()):
            items.append({
                "name": fqcn,
                "version": str((meta or {}).get("version") or ""),
                "path": path,
                "managed": p == managed_root,
                "shadowed": fqcn in seen,
            })
            seen.add(fqcn)
    return items


async def install_collection(name: str, version: str, operator: str, user: str, force: bool = False) -> AdminJob:
    _check_mode()
    spec = validate_collection(name, version, operator)
    target = ansible_env.galaxy_target().collections_path
    _ensure_target_writable(target)
    argv = [_galaxy_bin(), "collection", "install", "--collections-path", str(target), "--timeout", "60"]
    if force:
        argv.append("--force")
    argv.append(spec)
    return job_manager.start(
        kind="galaxy", action="reinstall collection" if force else "install collection", target=spec,
        command=argv, user=user, timeout=INSTALL_TIMEOUT, env=_env(), cwd=_work_dir(),
    )


def remove_collection(name: str) -> Dict[str, Any]:
    """
    Delete a collection from the managed collections path. ``ansible-galaxy``
    has no uninstall command, so the directory and its ``.info`` metadata are
    removed after strict containment checks.
    """
    _check_mode()
    name = (name or "").strip()
    if not COLLECTION_NAME_RE.match(name):
        raise GalaxyError("Invalid collection name")
    ns, coll = name.split(".", 1)
    root = (ansible_env.galaxy_target().collections_path / "ansible_collections").resolve()
    coll_dir = root / ns / coll
    if coll_dir.is_symlink() or not coll_dir.is_dir():
        raise GalaxyError(f"Collection '{name}' is not installed in the managed collections path")
    if coll_dir.resolve().parent.parent != root:
        raise GalaxyError("Refusing to remove a path outside the managed collections directory")

    removed = [str(coll_dir)]
    shutil.rmtree(coll_dir)
    for info in root.glob(f"{ns}.{coll}-*.info"):
        if info.is_dir() and not info.is_symlink() and info.parent == root:
            shutil.rmtree(info)
            removed.append(str(info))
    ns_dir = root / ns
    try:
        ns_dir.rmdir()   # only succeeds when empty
    except OSError:
        pass
    return {"removed": removed}
