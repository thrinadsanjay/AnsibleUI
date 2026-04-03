"""
License API endpoints.

GET  /api/license/status   — current license status + feature list
GET  /api/license/features — feature matrix (what's allowed in normal vs pro)
POST /api/license/activate — upload a license.json file to activate
DELETE /api/license        — remove license (revert to Normal)
"""

import logging
import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse

from ..auth.middleware import get_current_user, require_non_guest
from ..core.licensing import (
    CONFIG_DIR,
    FEATURE_LABELS,
    LIC_BUNDLE_HEADER,
    LICENSE_FILE,
    LICENSE_PUBLIC_KEY_FILE,
    NORMAL_FEATURES,
    PRO_FEATURES,
    LicenseManager,
    decode_bundle,
    verify_bundle,
)

logger = logging.getLogger("ansible_ui.api.license")

router = APIRouter(prefix="/api/license", tags=["license"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _lm(request: Request) -> LicenseManager:
    """Extract the LicenseManager from app.state."""
    return request.app.state.license_manager


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/status")
async def license_status(
    request: Request,
    user: str = Depends(get_current_user),
):
    """Return current license details and active features."""
    lm = _lm(request)
    return lm.status.to_dict()


@router.get("/features")
async def license_features(request: Request, user: str = Depends(get_current_user)):
    """Return the full feature matrix for both Normal and Pro."""
    lm = _lm(request)
    features = []
    for feature, label in sorted(FEATURE_LABELS.items(), key=lambda x: x[1]):
        features.append({
            "feature": feature,
            "label":   label,
            "normal":  feature in NORMAL_FEATURES,
            "pro":     feature in PRO_FEATURES,
            "enabled": lm.is_feature_enabled(feature),
        })
    return {
        "license_type": lm.license_type,
        "is_pro":       lm.is_pro,
        "features":     features,
    }


@router.post("/activate")
async def activate_license(
    request: Request,
    file: UploadFile = File(...),
    user: str = Depends(require_non_guest),
):
    """
    Upload a license file to activate.  Accepts two formats:
      • .lic bundle  — encoded package produced by generate_license.py
      • license.json — plain signed JSON (legacy / manual activation)
    """
    import json as _json

    content = await file.read()
    if len(content) > 128 * 1024:
        raise HTTPException(status_code=400, detail="License file too large.")

    lm = _lm(request)
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)

    text_content = content.decode(errors="replace")
    is_bundle    = LIC_BUNDLE_HEADER in text_content

    if is_bundle:
        # ── .lic bundle path ─────────────────────────────────────────────────
        try:
            bundle = decode_bundle(text_content)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Cannot decode bundle: {exc}")

        ok, err, license_data = verify_bundle(bundle)
        if not ok:
            logger.warning("Bundle activation failed: %s (user=%s)", err, user)
            raise HTTPException(status_code=422, detail=err)

        # Save the customer public key extracted from the bundle
        try:
            LICENSE_PUBLIC_KEY_FILE.write_text(bundle["public_key_pem"])
        except OSError as e:
            raise HTTPException(status_code=500, detail=f"Cannot write public key: {e}")

        # Serialise license payload back to bytes for the shared save path
        license_json_bytes = _json.dumps(license_data, indent=2).encode()
    else:
        # ── Plain license.json path ───────────────────────────────────────────
        try:
            _json.loads(content)
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid JSON in license file.")
        license_json_bytes = content

    # ── Write to temp, validate, then commit ────────────────────────────────
    tmp_path = LICENSE_FILE.with_suffix(".json.tmp")
    try:
        tmp_path.write_bytes(license_json_bytes)
    except OSError as e:
        if is_bundle:
            LICENSE_PUBLIC_KEY_FILE.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"Cannot write license file: {e}")

    status = lm._validate(tmp_path)
    if not status.valid:
        tmp_path.unlink(missing_ok=True)
        if is_bundle:
            LICENSE_PUBLIC_KEY_FILE.unlink(missing_ok=True)
        logger.warning("License validation failed: %s (user=%s)", status.message, user)
        raise HTTPException(status_code=422, detail=status.message)

    # Commit
    backup = LICENSE_FILE.with_suffix(".json.bak")
    if LICENSE_FILE.exists():
        shutil.copy2(LICENSE_FILE, backup)
    shutil.move(str(tmp_path), str(LICENSE_FILE))
    lm.reload()

    logger.info(
        "License activated: type=%s issued_to=%s expiry=%s bundle=%s user=%s",
        status.license_type, status.issued_to, status.expiry, is_bundle, user,
    )
    return {
        "message": f"License {'bundle ' if is_bundle else ''}activated successfully.",
        "license": lm.status.to_dict(),
    }


@router.delete("")
async def remove_license(
    request: Request,
    user: str = Depends(require_non_guest),
):
    """Remove the current license file (and any extracted public key) and revert to Normal mode."""
    lm = _lm(request)

    if LICENSE_FILE.exists():
        backup = LICENSE_FILE.with_suffix(".json.removed")
        shutil.copy2(LICENSE_FILE, backup)
        LICENSE_FILE.unlink()
        # Remove the bundle-extracted public key so the app reverts to hardcoded fallback
        LICENSE_PUBLIC_KEY_FILE.unlink(missing_ok=True)
        lm.reload()
        logger.info("License removed by user=%s — reverting to Normal.", user)
        return {"message": "License removed. Application reverted to Normal mode."}

    return {"message": "No license file present."}
