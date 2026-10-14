"""
Python package management for the Ansible execution environment.

pip is always invoked as ``<interpreter> -m pip`` for the interpreter that runs
``ansible-playbook`` (see ``ansible_env.ansible_python``), with argv lists and
validated requirement strings — never through a shell.
"""

import asyncio
import json
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from . import ansible_env
from .admin_jobs import AdminJob, job_manager
from .streaming import SYSTEM

PIP_COMMON = ["--disable-pip-version-check", "--no-input"]
INSTALL_TIMEOUT = 900
QUERY_TIMEOUT = 120
OUTDATED_CACHE_SECONDS = 600

_NAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+!*_-]{0,63}$")
_OPERATORS = {"==", ">=", "<=", ">", "<", "~=", "!="}

# Packages the UI refuses to uninstall: removing them breaks pip, Ansible or this app.
_CORE_PROTECTED = {
    "pip", "setuptools", "wheel", "ansible", "ansible-core", "packaging",
    "fastapi", "starlette", "uvicorn", "pydantic", "pydantic-core", "pydantic-settings",
    "jinja2", "markupsafe", "sqlalchemy", "aiosqlite", "python-multipart", "itsdangerous",
    "bcrypt", "python-jose", "cryptography", "pyyaml", "paramiko", "apscheduler",
    "httpx", "anyio", "authlib", "aiofiles", "python-dotenv", "requests",
}


class PackageError(ValueError):
    """Invalid request (bad name/version, protected package, unsupported env)."""


# ── Validation ────────────────────────────────────────────────────────────────

def build_requirement(name: str, version: Optional[str] = None, operator: str = "==") -> str:
    """
    Return a canonical, validated requirement string.

    ``name`` may itself contain a specifier ("oci==2.160.0", "requests[socks]>=2")
    when ``version`` is empty. URLs, file paths, environment markers and pip
    options are rejected.
    """
    name = (name or "").strip()
    version = (version or "").strip()
    if not name:
        raise PackageError("Package name is required")
    if len(name) > 200 or any(c.isspace() for c in name) or name.startswith("-"):
        raise PackageError("Invalid package name")
    try:
        req = Requirement(name)
    except InvalidRequirement as exc:
        raise PackageError(f"Invalid requirement: {exc}") from None
    if req.url or req.marker:
        raise PackageError("URLs, paths and environment markers are not allowed")
    if not _NAME_RE.match(req.name):
        raise PackageError("Invalid package name")
    for extra in req.extras:
        if not _NAME_RE.match(extra):
            raise PackageError(f"Invalid extra: {extra}")

    spec = str(req.specifier)
    if version:
        if spec:
            raise PackageError("Specify the version either in the name or in the version field, not both")
        if operator not in _OPERATORS:
            raise PackageError("Unsupported version operator")
        if not _VERSION_RE.match(version):
            raise PackageError("Invalid version")
        spec = f"{operator}{version}"
        try:
            Requirement(f"{req.name}{spec}")
        except InvalidRequirement:
            raise PackageError("Invalid version") from None

    extras = f"[{','.join(sorted(req.extras))}]" if req.extras else ""
    return f"{req.name}{extras}{spec}"


def validate_name(name: str) -> str:
    name = (name or "").strip()
    if not _NAME_RE.match(name):
        raise PackageError("Invalid package name")
    return name


def protected_packages() -> set:
    return {canonicalize_name(n) for n in _CORE_PROTECTED}


# ── Environments ──────────────────────────────────────────────────────────────

_INFO_SCRIPT = (
    "import sys, sysconfig, json, os;"
    "p = sysconfig.get_paths();"
    "print(json.dumps({'version': sys.version.split()[0], 'prefix': sys.prefix,"
    " 'base_prefix': sys.base_prefix, 'purelib': p['purelib'], 'stdlib': p['stdlib']}))"
)


async def _run(argv: List[str], timeout: int = QUERY_TIMEOUT) -> Tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return -1, "", f"Timed out after {timeout}s"
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def environments() -> Dict[str, str]:
    """``{env_id: interpreter}`` — "ansible" always, "system" when it is a different interpreter."""
    envs = {"ansible": ansible_env.ansible_python()}
    sys_py = ansible_env.system_python()
    if sys_py and os.path.realpath(sys_py) != os.path.realpath(envs["ansible"]):
        envs["system"] = sys_py
    return envs


def interpreter_for(env_id: str) -> str:
    envs = environments()
    if env_id not in envs:
        raise PackageError(f"Unknown environment '{env_id}'")
    return envs[env_id]


async def describe_environment(env_id: str) -> Dict[str, Any]:
    interp = interpreter_for(env_id)
    info: Dict[str, Any] = {"id": env_id, "interpreter": interp}
    rc, out, err = await _run([interp, "-c", _INFO_SCRIPT], timeout=30)
    if rc != 0:
        info["error"] = (err or out).strip()[-500:]
        return info
    info.update(json.loads(out))
    info["is_venv"] = info["prefix"] != info["base_prefix"]
    info["externally_managed"] = os.path.isfile(os.path.join(info["stdlib"], "EXTERNALLY-MANAGED"))
    # Outside a virtualenv, installs go to the user site in the data volume (survives re-created containers)
    info["persistent_dir"] = None if info["is_venv"] else str(ansible_env.persistent_userbase())
    if info["persistent_dir"]:
        base = ansible_env.persistent_userbase()
        try:
            base.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        info["writable"] = os.access(base, os.W_OK)
    else:
        info["writable"] = os.access(info["purelib"], os.W_OK)
    rc, out, _ = await _run([interp, "-m", "pip", "--version"], timeout=30)
    info["pip_version"] = out.split()[1] if rc == 0 and len(out.split()) > 1 else None
    info["is_app_interpreter"] = os.path.realpath(interp) == os.path.realpath(sys.executable)
    info["runs_ansible"] = env_id == "ansible"

    reasons = []
    if not info["pip_version"]:
        reasons.append("pip is not available for this interpreter")
    if info["externally_managed"] and not info["is_venv"]:
        reasons.append("the interpreter is marked EXTERNALLY-MANAGED (PEP 668); use the OS package manager")
    if not info["writable"]:
        reasons.append(f"{info['persistent_dir'] or info['purelib']} is not writable by the service user")
    if env_id == "ansible" and ansible_env.is_remote_mode():
        reasons.append("execution mode is 'remote'; playbooks do not run in this environment")
    info["manageable"] = not reasons
    info["read_only_reasons"] = reasons
    return info


async def list_packages(env_id: str) -> List[Dict[str, str]]:
    interp = interpreter_for(env_id)
    rc, out, err = await _run([interp, "-m", "pip", "list", "--format=json", *PIP_COMMON])
    if rc != 0:
        raise PackageError((err or out).strip()[-1000:] or "pip list failed")
    return sorted(
        ({"name": p["name"], "version": p["version"]} for p in json.loads(out or "[]")),
        key=lambda p: p["name"].lower(),
    )


_outdated_cache: Dict[str, Tuple[float, List[Dict[str, str]]]] = {}


async def list_outdated(env_id: str, refresh: bool = False) -> Dict[str, Any]:
    """Query the index for newer versions (network; cached for 10 minutes)."""
    cached = _outdated_cache.get(env_id)
    if cached and not refresh and time.time() - cached[0] < OUTDATED_CACHE_SECONDS:
        return {"checked_at": cached[0], "packages": cached[1]}
    interp = interpreter_for(env_id)
    rc, out, err = await _run(
        [interp, "-m", "pip", "list", "--outdated", "--format=json", "--timeout", "20", *PIP_COMMON],
        timeout=QUERY_TIMEOUT,
    )
    if rc != 0:
        raise PackageError(_summarize_pip_error(err or out) or "Could not check for updates")
    pkgs = [
        {"name": p["name"], "version": p["version"], "latest_version": p.get("latest_version", "")}
        for p in json.loads(out or "[]")
    ]
    _outdated_cache[env_id] = (time.time(), pkgs)
    return {"checked_at": _outdated_cache[env_id][0], "packages": pkgs}


async def reverse_dependencies(env_id: str, name: str) -> List[str]:
    interp = interpreter_for(env_id)
    rc, out, _ = await _run([interp, "-m", "pip", "show", *PIP_COMMON, name], timeout=60)
    if rc != 0:
        return []
    for line in out.splitlines():
        if line.lower().startswith("required-by:"):
            return [p.strip() for p in line.split(":", 1)[1].split(",") if p.strip()]
    return []


def _summarize_pip_error(text: str) -> str:
    lines = [l for l in (text or "").strip().splitlines() if l.strip()]
    errors = [l for l in lines if l.startswith("ERROR")]
    return (errors[-1] if errors else (lines[-1] if lines else ""))[:500]


# ── Mutating operations (background jobs) ─────────────────────────────────────

async def _require_manageable(env_id: str) -> Dict[str, Any]:
    info = await describe_environment(env_id)
    if not info.get("manageable"):
        raise PackageError("This environment is read-only: " + "; ".join(info.get("read_only_reasons") or ["unknown"]))
    return info


async def _pip_check_after(job: AdminJob) -> None:
    """Append ``pip check`` results so dependency conflicts are visible in the job log."""
    interp = job.command[0]
    _outdated_cache.clear()
    if job.status != "success":
        return
    rc, out, err = await _run([interp, "-m", "pip", "check", *PIP_COMMON], timeout=60)
    job.buffer.append(SYSTEM, "\n$ pip check\n")
    job.buffer.append(SYSTEM, (out or err or "No broken requirements found.\n"))
    if rc != 0:
        job.buffer.append(SYSTEM, "[WARNING] The environment has dependency conflicts (see above).\n")


async def install(env_id: str, requirement: str, user: str, upgrade: bool = False) -> AdminJob:
    info = await _require_manageable(env_id)
    interp = interpreter_for(env_id)
    argv = [interp, "-m", "pip", "install", *PIP_COMMON, "--progress-bar", "off", "--timeout", "30"]
    if info.get("persistent_dir"):
        argv.append("--user")            # → $PYTHONUSERBASE in the data volume
    if upgrade:
        argv.append("--upgrade")
    argv.append(requirement)
    return job_manager.start(
        kind="pip", action="upgrade" if upgrade else "install", target=requirement,
        command=argv, user=user, timeout=INSTALL_TIMEOUT, on_finish=_pip_check_after,
    )


async def uninstall(env_id: str, name: str, user: str, force: bool = False) -> AdminJob:
    name = validate_name(name)
    info = await _require_manageable(env_id)
    if info.get("is_app_interpreter") and canonicalize_name(name) in protected_packages():
        raise PackageError(f"'{name}' is required by Ansible or the web application and cannot be removed here")
    dependants = await reverse_dependencies(env_id, name)
    if dependants and not force:
        raise PackageError(
            f"'{name}' is required by: {', '.join(dependants)}. Confirm the forced uninstall to proceed."
        )
    interp = interpreter_for(env_id)
    argv = [interp, "-m", "pip", "uninstall", *PIP_COMMON, "-y", name]
    return job_manager.start(
        kind="pip", action="uninstall", target=name, command=argv, user=user,
        timeout=QUERY_TIMEOUT, on_finish=_pip_check_after,
    )
