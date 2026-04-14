"""
License API endpoints (Simplified - All features enabled).
"""

from fastapi import APIRouter, Depends, Request

from ..auth.middleware import get_current_user
from ..core.licensing import (
    FEATURE_LABELS,
    ALL_FEATURES,
    LicenseManager,
)

router = APIRouter(prefix="/api/license", tags=["license"])


@router.get("/status")
async def license_status(
    request: Request,
    user: str = Depends(get_current_user),
):
    """Return current license details — always Pro with all features."""
    lm = LicenseManager.get()
    return lm.status.to_dict()


@router.get("/features")
async def license_features(request: Request, user: str = Depends(get_current_user)):
    """Return the full feature matrix — all features enabled."""
    features = []
    for feature, label in sorted(FEATURE_LABELS.items(), key=lambda x: x[1]):
        features.append({
            "feature": feature,
            "label": label,
            "normal": True,
            "pro": True,
            "enabled": True,
        })
    return {
        "license_type": "pro",
        "is_pro": True,
        "features": features,
    }
