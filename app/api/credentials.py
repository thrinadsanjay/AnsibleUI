"""
Credentials & configuration files API (Settings → Credentials & Files).

Administrator-only. Files are addressed as ``(root, relative path)`` inside the
allowlisted storage roots of ``core.secure_files``; every mutation and every
reveal/download of sensitive content is written to the audit log (metadata
only — never file contents).
"""

import asyncio
import json
import os
import stat
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..auth.access import client_ip
from ..auth.utils import require_admin
from ..core import ansible_env
from ..core import secure_files as sf
from ..core.audit import audit
from ..core.settings_manager import settings_manager

router = APIRouter(prefix="/api/admin/credentials", tags=["admin-credentials"])


def _err(exc: sf.SecureFileError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))


def _parse_mode(mode: Optional[str]) -> Optional[int]:
    if mode in (None, ""):
        return None
    try:
        return int(mode, 8)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Mode must be an octal string such as 0600")


class PathRequest(BaseModel):
    root: str = Field(..., max_length=32)
    path: str = Field(..., max_length=1024)
    confirm_privileged: bool = False


class WriteRequest(PathRequest):
    content: str = Field(..., max_length=sf.MAX_FILE_BYTES)
    overwrite: bool = False
    expected_etag: Optional[str] = Field(default=None, max_length=64)
    mode: Optional[str] = Field(default=None, max_length=4)
    create_parents: bool = False


class RenameRequest(PathRequest):
    new_name: str = Field(..., max_length=128)


class DeleteRequest(PathRequest):
    confirm_name: str = Field(..., max_length=128)


class ChmodRequest(PathRequest):
    mode: str = Field(..., max_length=4)


class OciConfigRequest(BaseModel):
    root: str = Field(..., max_length=32)
    dir: str = Field(default="", max_length=512)
    filename: str = Field(default="config", max_length=128)
    profile: str = Field(default="DEFAULT", max_length=64)
    user: str = Field(..., max_length=255)
    fingerprint: str = Field(..., max_length=64)
    tenancy: str = Field(..., max_length=255)
    region: str = Field(..., max_length=64)
    key_file: str = Field(..., max_length=1024)
    pass_phrase: Optional[str] = Field(default=None, max_length=256)
    overwrite: bool = False
    confirm_privileged: bool = False


class OciValidateRequest(BaseModel):
    config_path: str = Field(..., max_length=1024)
    profile: str = Field(default="DEFAULT", max_length=64)


class FingerprintRequest(BaseModel):
    root: str = Field(..., max_length=32)
    path: str = Field(..., max_length=1024)
    pass_phrase: Optional[str] = Field(default=None, max_length=256)


class PlaybookOciConfig(BaseModel):
    config_path: str = Field(default="", max_length=1024)


# ── Browsing ──────────────────────────────────────────────────────────────────

@router.get("/roots")
async def list_roots(user: str = Depends(require_admin)):
    return {"roots": sf.describe_roots()}


@router.get("/list")
async def list_files(
    root: str = Query(..., max_length=32),
    path: str = Query("", max_length=1024),
    user: str = Depends(require_admin),
):
    try:
        return await asyncio.to_thread(sf.list_dir, root, path)
    except sf.SecureFileError as exc:
        raise _err(exc)


@router.get("/file")
async def read_file(
    request: Request,
    root: str = Query(..., max_length=32),
    path: str = Query(..., max_length=1024),
    reveal: bool = False,
    user: str = Depends(require_admin),
):
    try:
        data = await asyncio.to_thread(sf.read_text, root, path, reveal)
    except sf.SecureFileError as exc:
        raise _err(exc)
    if reveal and data.get("sensitive"):
        audit(user, "credential.reveal", sf.resolve_abs(root, path), {"kind": data.get("kind")}, client_ip(request))
    return data


@router.get("/download")
async def download_file(
    request: Request,
    root: str = Query(..., max_length=32),
    path: str = Query(..., max_length=1024),
    reveal: bool = False,
    user: str = Depends(require_admin),
):
    try:
        data, meta = await asyncio.to_thread(sf.read_bytes, root, path)
    except sf.SecureFileError as exc:
        raise _err(exc)
    if meta["kind"] == "private-key" and not reveal:
        raise HTTPException(status_code=403, detail="Downloading a private key requires explicit confirmation")
    audit(user, "credential.download", sf.resolve_abs(root, path), {"kind": meta["kind"], "size": len(data)},
          client_ip(request))
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{meta["name"]}"',
            "Cache-Control": "no-store",
        },
    )


# ── Mutations ─────────────────────────────────────────────────────────────────

@router.put("/file")
async def write_file(req: WriteRequest, request: Request, user: str = Depends(require_admin)):
    try:
        result = await asyncio.to_thread(
            lambda: sf.write_file(
                req.root, req.path, req.content.encode("utf-8"),
                overwrite=req.overwrite, expected_etag=req.expected_etag, mode=_parse_mode(req.mode),
                privileged_confirmed=req.confirm_privileged, create_parents=req.create_parents,
            )
        )
    except sf.SecureFileError as exc:
        raise _err(exc)
    audit(user, "credential.update" if result["replaced"] else "credential.create", result["abs_path"],
          {"kind": result["kind"], "mode": result["mode"], "size": result["size"]}, client_ip(request))
    return result


@router.post("/upload")
async def upload_file(
    request: Request,
    root: str = Form(..., max_length=32),
    path: str = Form("", max_length=1024),
    name: str = Form("", max_length=128),
    overwrite: bool = Form(False),
    mode: str = Form("", max_length=4),
    confirm_privileged: bool = Form(False),
    file: UploadFile = File(...),
    user: str = Depends(require_admin),
):
    filename = (name or os.path.basename(file.filename or "")).strip()
    try:
        sf.validate_name(filename)
        target = "/".join(sf.split_rel_path(path) + [filename])
    except sf.SecureFileError as exc:
        raise _err(exc)

    data = await file.read(sf.MAX_FILE_BYTES + 1)
    await file.close()
    if len(data) > sf.MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail=f"Files are limited to {sf.MAX_FILE_BYTES // 1024} KiB")
    try:
        result = await asyncio.to_thread(
            lambda: sf.write_file(
                root, target, data, overwrite=overwrite, mode=_parse_mode(mode),
                privileged_confirmed=confirm_privileged,
            )
        )
    except sf.SecureFileError as exc:
        raise _err(exc)
    audit(user, "credential.upload", result["abs_path"],
          {"kind": result["kind"], "mode": result["mode"], "size": result["size"], "replaced": result["replaced"]},
          client_ip(request))
    return result


@router.post("/mkdir")
async def make_dir(req: PathRequest, request: Request, user: str = Depends(require_admin)):
    try:
        result = await asyncio.to_thread(sf.make_dir, req.root, req.path, req.confirm_privileged)
    except sf.SecureFileError as exc:
        raise _err(exc)
    audit(user, "credential.mkdir", result["abs_path"], {}, client_ip(request))
    return result


@router.post("/rename")
async def rename(req: RenameRequest, request: Request, user: str = Depends(require_admin)):
    try:
        result = await asyncio.to_thread(sf.rename, req.root, req.path, req.new_name, req.confirm_privileged)
    except sf.SecureFileError as exc:
        raise _err(exc)
    audit(user, "credential.rename", sf.resolve_abs(req.root, req.path), {"new_name": req.new_name}, client_ip(request))
    return result


@router.post("/delete")
async def delete(req: DeleteRequest, request: Request, user: str = Depends(require_admin)):
    try:
        result = await asyncio.to_thread(sf.delete, req.root, req.path, req.confirm_name, req.confirm_privileged)
    except sf.SecureFileError as exc:
        raise _err(exc)
    audit(user, "credential.delete", result["deleted"], {"type": result["type"]}, client_ip(request))
    return result


@router.post("/chmod")
async def chmod(req: ChmodRequest, request: Request, user: str = Depends(require_admin)):
    try:
        result = await asyncio.to_thread(sf.set_mode, req.root, req.path, _parse_mode(req.mode), req.confirm_privileged)
    except sf.SecureFileError as exc:
        raise _err(exc)
    audit(user, "credential.chmod", sf.resolve_abs(req.root, req.path), {"mode": result["mode"]}, client_ip(request))
    return result


# ── OCI guided setup ──────────────────────────────────────────────────────────

@router.post("/oci/config")
async def write_oci_config(req: OciConfigRequest, request: Request, user: str = Depends(require_admin)):
    """Create or update one profile of an OCI config file (other profiles are preserved)."""
    try:
        rel = "/".join(sf.split_rel_path(req.dir) + [sf.validate_name(req.filename)])
        existing = ""
        try:
            raw, _ = await asyncio.to_thread(sf.read_bytes, req.root, rel)
            existing = raw.decode("utf-8")
            if not req.overwrite:
                raise sf.Conflict(f"{sf.resolve_abs(req.root, rel)} already exists. Confirm to update the "
                                  f"[{req.profile}] profile in place.")
        except sf.NotFound:
            pass
        except UnicodeDecodeError:
            raise sf.SecureFileError("The existing config file is not valid UTF-8 text")
        text = sf.build_oci_config(existing, req.profile, req.model_dump())
        result = await asyncio.to_thread(
            lambda: sf.write_file(
                req.root, rel, text.encode("utf-8"), overwrite=bool(existing), mode=0o600,
                privileged_confirmed=req.confirm_privileged, create_parents=True,
            )
        )
    except sf.SecureFileError as exc:
        raise _err(exc)
    audit(user, "credential.oci_config", result["abs_path"], {"profile": req.profile, "region": req.region},
          client_ip(request))
    return result


@router.post("/oci/fingerprint")
async def key_fingerprint(req: FingerprintRequest, user: str = Depends(require_admin)):
    """Fingerprint of a stored API key (derived from the public key; the key itself is never returned)."""
    try:
        data, meta = await asyncio.to_thread(sf.read_bytes, req.root, req.path)
        if meta["kind"] != "private-key":
            raise sf.SecureFileError("The selected file is not a PEM private key")
        return {"fingerprint": sf.public_key_fingerprint(data, req.pass_phrase),
                "key_file": sf.resolve_abs(req.root, req.path)}
    except sf.SecureFileError as exc:
        raise _err(exc)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=f"The key could not be loaded: {str(exc)[:160]}")


_OCI_SDK_CHECK = r"""
import json, sys
try:
    import oci
except Exception as exc:
    print(json.dumps({"sdk": None, "error": str(exc)[:200]})); sys.exit(0)
try:
    cfg = oci.config.from_file(sys.argv[1], sys.argv[2])
    oci.config.validate_config(cfg)
    print(json.dumps({"sdk": oci.__version__, "ok": True}))
except Exception as exc:
    print(json.dumps({"sdk": oci.__version__, "ok": False, "error": (type(exc).__name__ + ": " + str(exc))[:300]}))
"""


def _check(name: str, ok: Optional[bool], detail: str) -> Dict[str, Any]:
    return {"name": name, "status": "pass" if ok else ("warn" if ok is None else "fail"), "detail": detail}


def _file_checks(label: str, path: str) -> List[Dict[str, Any]]:
    checks = []
    try:
        st = os.stat(path, follow_symlinks=False)
    except FileNotFoundError:
        return [_check(f"{label} exists", False, f"{path} does not exist")]
    except OSError as exc:
        return [_check(f"{label} exists", False, f"{path}: {exc.strerror}")]
    if stat.S_ISLNK(st.st_mode):
        checks.append(_check(f"{label} is a regular file", None, f"{path} is a symbolic link"))
    elif not stat.S_ISREG(st.st_mode):
        return [_check(f"{label} is a regular file", False, f"{path} is not a regular file")]
    checks.append(_check(f"{label} readable by the execution process", os.access(path, os.R_OK), path))
    mode = stat.S_IMODE(st.st_mode)
    checks.append(_check(f"{label} permissions", None if mode & 0o077 else True,
                         f"mode {mode:04o}" + (" — should be 0600" if mode & 0o077 else "")))
    return checks


@router.post("/oci/validate")
async def validate_oci(req: OciValidateRequest, user: str = Depends(require_admin)):
    """
    Check an OCI config end to end without contacting OCI: file access, profile
    keys, key file, fingerprint match, and that the OCI SDK of the Ansible
    interpreter accepts the configuration.
    """
    cfg_path = os.path.expanduser(req.config_path.strip())
    if not os.path.isabs(cfg_path):
        raise HTTPException(status_code=400, detail="config_path must be absolute")
    located = sf.locate_abs(cfg_path)
    if located is None:
        raise HTTPException(status_code=400, detail="config_path must be inside one of the managed storage locations")

    checks = _file_checks("Config file", cfg_path)
    profile_values: Dict[str, str] = {}
    try:
        raw, _ = await asyncio.to_thread(sf.read_bytes, *located)
        profiles = sf.parse_oci_config(raw.decode("utf-8"))
        if req.profile not in profiles:
            checks.append(_check("Profile present", False, f"[{req.profile}] not found (have: {', '.join(profiles) or 'none'})"))
        else:
            # Like the OCI SDK, a named profile inherits keys it does not set from [DEFAULT]
            profile_values = {**profiles.get("DEFAULT", {}), **profiles[req.profile]}
            missing = [k for k in ("user", "fingerprint", "tenancy", "region", "key_file") if not profile_values.get(k)]
            checks.append(_check("Required keys", not missing,
                                 "user, fingerprint, tenancy, region, key_file present" if not missing
                                 else "missing: " + ", ".join(missing)))
    except sf.SecureFileError as exc:
        checks.append(_check("Config file parse", False, str(exc)))
    except Exception as exc:
        checks.append(_check("Config file parse", False, f"Could not parse the config: {type(exc).__name__}"))

    key_file = os.path.expanduser(profile_values.get("key_file", ""))
    if key_file:
        checks += _file_checks("Key file", key_file)
        key_loc = sf.locate_abs(key_file)
        if key_loc is None:
            checks.append(_check("Key fingerprint", None, "Key file is outside the managed locations; fingerprint not verified"))
        else:
            try:
                key_pem, _ = await asyncio.to_thread(sf.read_bytes, *key_loc)
                actual = sf.public_key_fingerprint(key_pem, profile_values.get("pass_phrase"))
                expected = (profile_values.get("fingerprint") or "").lower()
                checks.append(_check("Key fingerprint", actual == expected,
                                     "matches the configured fingerprint" if actual == expected
                                     else f"key fingerprint is {actual}, config says {expected}"))
            except sf.SecureFileError as exc:
                checks.append(_check("Key fingerprint", False, str(exc)))
            except (ValueError, TypeError) as exc:
                checks.append(_check("Key fingerprint", False, f"Key could not be loaded: {str(exc)[:120]}"))

    interp = ansible_env.ansible_python()
    try:
        proc = await asyncio.create_subprocess_exec(
            interp, "-c", _OCI_SDK_CHECK, cfg_path, req.profile,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=60)
        sdk = json.loads(out.decode() or "{}")
        if sdk.get("sdk") is None:
            checks.append(_check("OCI SDK in Ansible's Python", False,
                                 f"'oci' is not importable by {interp}. Install it from Settings → Python Packages."))
        else:
            checks.append(_check(f"OCI SDK {sdk['sdk']} accepts the config", sdk.get("ok"),
                                 f"validated with {interp}" if sdk.get("ok") else sdk.get("error", "")))
    except (asyncio.TimeoutError, ValueError, OSError) as exc:
        checks.append(_check("OCI SDK in Ansible's Python", False, f"Check could not run: {type(exc).__name__}"))

    default_cfg = os.path.expanduser("~/.oci/config")
    playbook_cfg = settings_manager.get().playbook_oci_config_file or os.environ.get("OCI_CONFIG_FILE") or default_cfg
    used = os.path.realpath(playbook_cfg) == os.path.realpath(cfg_path)
    checks.append(_check("Used by playbook runs", True if used else None,
                         "playbooks read this file" if used else
                         f"playbooks currently read {playbook_cfg}; use 'Use for playbook runs' or set config_file_location"))
    ok = all(c["status"] != "fail" for c in checks)
    return {"ok": ok, "checks": checks}


@router.get("/oci/playbook-config")
async def get_playbook_oci_config(user: str = Depends(require_admin)):
    configured = settings_manager.get().playbook_oci_config_file
    return {
        "configured": configured,
        "environment": os.environ.get("OCI_CONFIG_FILE"),
        "default": os.path.expanduser("~/.oci/config"),
        "effective": os.environ.get("OCI_CONFIG_FILE") or configured or os.path.expanduser("~/.oci/config"),
    }


@router.put("/oci/playbook-config")
async def set_playbook_oci_config(req: PlaybookOciConfig, request: Request, user: str = Depends(require_admin)):
    """Export OCI_CONFIG_FILE=<path> to playbook runs (empty string restores the SDK default)."""
    path = os.path.expanduser(req.config_path.strip())
    if path:
        if not os.path.isabs(path) or sf.locate_abs(path) is None:
            raise HTTPException(status_code=400, detail="The config must be inside one of the managed storage locations")
        if not os.path.isfile(path):
            raise HTTPException(status_code=400, detail=f"{path} does not exist")
    settings_manager.update({"playbook_oci_config_file": path}, updated_by=user)
    audit(user, "credential.oci_playbook_config", path or "(default)", {}, client_ip(request))
    return await get_playbook_oci_config(user)
