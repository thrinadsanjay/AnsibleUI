"""
Ansible execution environment resolution.

One place that answers "which Python / ansible binaries do playbooks use, where
do Galaxy roles and collections get installed, and which environment does a
playbook subprocess receive". The package manager, the Galaxy manager and the
playbook executor all use it so that what the UI installs is exactly what the
next playbook run sees.
"""

import configparser
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from ..config import get_settings
from .settings_manager import settings_manager

DEFAULT_ROLES_PATHS = ["~/.ansible/roles", "/usr/share/ansible/roles", "/etc/ansible/roles"]
DEFAULT_COLLECTIONS_PATHS = ["~/.ansible/collections", "/usr/share/ansible/collections"]


# ── Binaries / interpreter ────────────────────────────────────────────────────

def find_ansible_binary(name: str) -> Optional[str]:
    """Locate an ansible CLI (ansible-playbook, ansible-galaxy, ...) on PATH."""
    return shutil.which(name)


def _shebang_interpreter(script: str) -> Optional[str]:
    try:
        with open(script, "rb") as fh:
            first = fh.readline(512).decode("utf-8", "replace").strip()
    except OSError:
        return None
    if not first.startswith("#!"):
        return None
    parts = first[2:].strip().split()
    if not parts:
        return None
    if os.path.basename(parts[0]) == "env" and len(parts) > 1:
        return shutil.which(parts[1])
    return parts[0] if os.path.isfile(parts[0]) else None


def ansible_python() -> str:
    """
    The interpreter that runs ``ansible-playbook`` (the Ansible controller).

    Packages must be installed here to be importable by playbooks that run
    modules with ``ansible_python_interpreter: "{{ ansible_playbook_python }}"``
    (e.g. the OCI SDK for oracle.oci). Falls back to the web app's interpreter.
    """
    playbook_bin = find_ansible_binary("ansible-playbook")
    if playbook_bin:
        interp = _shebang_interpreter(os.path.realpath(playbook_bin))
        if interp:
            return interp
    return sys.executable


def persistent_userbase() -> Path:
    """
    Where Settings → Python Packages installs packages (``pip install --user``):
    inside the data volume, so they survive a re-created container.
    """
    return Path(os.environ.get("DB_DIR", "./data")).resolve() / "python"


def enable_persistent_packages() -> Path:
    """
    Point Python's user site at the data volume for this process and every
    subprocess (pip, ansible-playbook and the modules it runs locally), and make
    packages already installed there importable by the app itself.
    """
    import site
    base = persistent_userbase()
    os.environ["PYTHONUSERBASE"] = str(base)
    user_site = base / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
    if user_site.is_dir() and str(user_site) not in sys.path:
        site.addsitedir(str(user_site))
    return base


def system_python() -> Optional[str]:
    """The distribution interpreter (what Ansible's auto-discovery picks on localhost)."""
    for candidate in ("/usr/bin/python3",):
        if os.path.isfile(candidate):
            return candidate
    return None


# ── Paths ─────────────────────────────────────────────────────────────────────

def _expand(path: str, relative_to: Optional[Path] = None) -> Path:
    p = Path(os.path.expandvars(os.path.expanduser(path.strip())))
    if not p.is_absolute() and relative_to is not None:
        p = relative_to / p
    return p


def find_ansible_cfg(cwd: Optional[Path]) -> Optional[Path]:
    """Replicate Ansible's config search order for a run started in *cwd*."""
    env_cfg = os.environ.get("ANSIBLE_CONFIG")
    candidates: List[Path] = []
    if env_cfg:
        candidates.append(_expand(env_cfg))
    if cwd is not None:
        candidates.append(Path(cwd) / "ansible.cfg")
    candidates += [Path("~/.ansible.cfg").expanduser(), Path("/etc/ansible/ansible.cfg")]
    for c in candidates:
        if c.is_file():
            return c
    return None


def _cfg_paths(cfg: Optional[Path], *keys: str) -> List[Path]:
    if cfg is None:
        return []
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(cfg, encoding="utf-8")
    except (configparser.Error, OSError, UnicodeDecodeError):
        return []
    for key in keys:
        raw = parser.get("defaults", key, fallback="").strip()
        if raw:
            return [_expand(p, cfg.parent) for p in raw.split(os.pathsep) if p.strip()]
    return []


def _env_paths(*names: str) -> List[Path]:
    for name in names:
        raw = os.environ.get(name, "").strip()
        if raw:
            return [_expand(p) for p in raw.split(os.pathsep) if p.strip()]
    return []


def _dedupe(paths: List[Path]) -> List[Path]:
    seen, out = set(), []
    for p in paths:
        key = str(p)
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


@dataclass
class GalaxyTarget:
    scope: str             # "shared" | "user"
    roles_path: Path
    collections_path: Path  # parent of the ansible_collections/ directory

    def to_dict(self) -> Dict[str, str]:
        return {
            "scope": self.scope,
            "roles_path": str(self.roles_path),
            "collections_path": str(self.collections_path),
        }


class InvalidGalaxyDir(ValueError):
    pass


def validate_shared_dir(rel: str) -> str:
    """The shared Galaxy directory must be a plain relative path inside the base path."""
    rel = (rel or "").strip()
    if rel.startswith("/"):
        raise InvalidGalaxyDir("Use a relative directory inside the Ansible base path")
    rel = rel.rstrip("/")
    if not rel:
        raise InvalidGalaxyDir("Directory name is required")
    parts = Path(rel).parts
    if any(p in ("..", ".") or p.startswith(".") for p in parts):
        raise InvalidGalaxyDir("Use a relative directory inside the Ansible base path (no '..' or hidden parts)")
    if any(not all(ch.isalnum() or ch in "-_" for ch in p) for p in parts):
        raise InvalidGalaxyDir("Only letters, digits, '-' and '_' are allowed in directory names")
    return "/".join(parts)


def galaxy_target() -> GalaxyTarget:
    """Where the UI installs roles and collections (Settings → Roles & Collections)."""
    ui = settings_manager.get()
    if ui.galaxy_install_scope == "user":
        home = Path("~").expanduser()
        return GalaxyTarget("user", home / ".ansible" / "roles", home / ".ansible" / "collections")
    try:
        rel = validate_shared_dir(ui.galaxy_shared_dir or "galaxy")
    except InvalidGalaxyDir:
        rel = "galaxy"
    base = get_settings().base_dir / rel
    return GalaxyTarget("shared", base / "roles", base / "collections")


def effective_search_paths(cwd: Optional[Path] = None) -> Dict[str, List[Path]]:
    """
    Role and collection search paths for a run started in *cwd*:
    ansible.cfg / environment first (so existing behaviour is preserved), then
    the UI's install target, then Ansible's built-in defaults.
    """
    cfg = find_ansible_cfg(cwd)
    target = galaxy_target()
    roles = (
        _cfg_paths(cfg, "roles_path")
        + _env_paths("ANSIBLE_ROLES_PATH")
        + [target.roles_path]
        + [_expand(p) for p in DEFAULT_ROLES_PATHS]
    )
    collections = (
        _cfg_paths(cfg, "collections_path", "collections_paths")
        + _env_paths("ANSIBLE_COLLECTIONS_PATH", "ANSIBLE_COLLECTIONS_PATHS")
        + [target.collections_path]
        + [_expand(p) for p in DEFAULT_COLLECTIONS_PATHS]
    )
    return {"roles": _dedupe(roles), "collections": _dedupe(collections), "config_file": cfg}


def build_ansible_env(cwd: Optional[Path] = None) -> Dict[str, str]:
    """Environment for ansible-playbook / ansible-galaxy subprocesses."""
    env = os.environ.copy()
    paths = effective_search_paths(cwd)
    env["ANSIBLE_ROLES_PATH"] = os.pathsep.join(str(p) for p in paths["roles"])
    env["ANSIBLE_COLLECTIONS_PATH"] = os.pathsep.join(str(p) for p in paths["collections"])
    env.pop("ANSIBLE_COLLECTIONS_PATHS", None)  # deprecated alias would conflict
    env["PYTHONUNBUFFERED"] = "1"
    env.setdefault("PYTHONUSERBASE", str(persistent_userbase()))   # packages installed from the UI

    oci_cfg = (settings_manager.get().playbook_oci_config_file or "").strip()
    if oci_cfg and not os.environ.get("OCI_CONFIG_FILE"):
        env["OCI_CONFIG_FILE"] = oci_cfg
    return env


def is_remote_mode() -> bool:
    return settings_manager.get().execution_mode == "remote"
