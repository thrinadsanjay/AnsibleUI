"""
Ansible UI — Licensing System
==============================
Offline license validation using RSA-2048 / PSS signatures.

License file format  (config/license.json):
    {
        "license_key": "XXXX-YYYY",
        "type":        "normal | pro",
        "issued_to":   "Customer Name",
        "expiry":      "YYYY-MM-DD",
        "signature":   "<base64-encoded RSA-PSS signature>"
    }

The signature is computed over the canonical (sorted-key) JSON of all fields
EXCEPT "signature" itself.

To replace the embedded public key:
    1. Run:  python scripts/generate_license.py keygen
    2. Copy the PEM output here into PUBLIC_KEY_PEM.
    3. Keep the private key off the server — it is only used to sign licenses.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import socket
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional, Set

# ---------------------------------------------------------------------------
# Public key embedded in the application
# REPLACE THIS WITH YOUR OWN KEY (run:  python scripts/generate_license.py keygen)
# ---------------------------------------------------------------------------
PUBLIC_KEY_PEM = """\
-----BEGIN PUBLIC KEY-----
REPLACE_WITH_YOUR_PUBLIC_KEY_PEM
-----END PUBLIC KEY-----
"""

# Master public key — used ONLY to verify .lic bundle files.
# Run:  python scripts/generate_license.py master-keygen
# Copy the output public key here and redeploy.
MASTER_PUBLIC_KEY_PEM = """\
-----BEGIN PUBLIC KEY-----
REPLACE_WITH_YOUR_MASTER_PUBLIC_KEY_PEM
-----END PUBLIC KEY-----
"""
# ---------------------------------------------------------------------------

logger = logging.getLogger("ansible_ui.licensing")

CONFIG_DIR   = Path(__file__).parent.parent.parent / "config"
LICENSE_FILE = CONFIG_DIR / "license.json"

# Public key file written by the activate-bundle flow (overrides PUBLIC_KEY_PEM)
LICENSE_PUBLIC_KEY_FILE = CONFIG_DIR / "license_public.pem"

# PEM-like header/footer used to identify .lic bundle files
LIC_BUNDLE_HEADER = "-----BEGIN ANSIBLE UI LICENSE-----"
LIC_BUNDLE_FOOTER = "-----END ANSIBLE UI LICENSE-----"

# ---------------------------------------------------------------------------
# Feature definitions
# ---------------------------------------------------------------------------

NORMAL_FEATURES: Set[str] = {
    "dashboard",
    "playbooks",
    "playbook_view",
    "logs",
    "history",
    "variables",
    "inventory",
    "users",
    "local_execution",
    "settings_general",
}

PRO_FEATURES: Set[str] = NORMAL_FEATURES | {
    "scheduling",
    "approvals",
    "notifications",
    "teams_integration",
    "playbook_edit",
    "playbook_delete",
    "rollback",
    "secrets",
    "insights",
    "tag_execution",
    "advanced_search",
    "remote_execution",
    "keycloak",
    "smtp",
    "settings_notifications",
    "settings_backups",
}

FEATURE_LABELS: Dict[str, str] = {
    "dashboard":             "Dashboard",
    "playbooks":             "Playbooks",
    "playbook_view":         "View Playbooks",
    "playbook_edit":         "Edit / Delete Playbooks",
    "playbook_delete":       "Delete Playbooks",
    "logs":                  "Execution Logs",
    "history":               "Execution History",
    "variables":             "Variables",
    "inventory":             "Inventory",
    "users":                 "User Management",
    "local_execution":       "Local Execution",
    "remote_execution":      "Remote Ansible Server",
    "scheduling":            "Scheduled Jobs",
    "approvals":             "Approval Workflow",
    "notifications":         "Email Notifications",
    "teams_integration":     "Microsoft Teams",
    "rollback":              "Rollback Execution",
    "secrets":               "Secrets Management",
    "insights":              "Smart Playbook Insights",
    "tag_execution":         "Tag-Based Execution",
    "advanced_search":       "Advanced Search & Filters",
    "keycloak":              "Keycloak SSO",
    "smtp":                  "SMTP Configuration",
    "settings_general":      "General Settings",
    "settings_notifications":"Notification Settings",
    "settings_backups":      "Backup Settings",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _canonical(payload: dict) -> bytes:
    """Deterministic, sorted-key JSON bytes for signing/verification."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()


def _verify_signature(payload: dict, signature_b64: str) -> bool:
    """
    Verify RSA-PSS signature over canonical payload.  Returns False on any error.

    Key resolution order:
      1. config/license_public.pem  — written when a .lic bundle is activated
      2. PUBLIC_KEY_PEM             — hardcoded fallback for plain license.json
    """
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding
        from cryptography.hazmat.backends import default_backend

        if LICENSE_PUBLIC_KEY_FILE.exists():
            pub_key_pem = LICENSE_PUBLIC_KEY_FILE.read_bytes()
        else:
            pub_key_pem = PUBLIC_KEY_PEM.strip().encode()
            if b"REPLACE_WITH_YOUR_PUBLIC_KEY_PEM" in pub_key_pem:
                logger.warning("License: public key not configured — treating as unlicensed.")
                return False

        public_key = serialization.load_pem_public_key(pub_key_pem, backend=default_backend())
        signature  = base64.b64decode(signature_b64)
        canonical  = _canonical(payload)

        public_key.verify(
            signature,
            canonical,
            padding.PSS(
                mgf=padding.MGF1(hashes.SHA256()),
                salt_length=padding.PSS.MAX_LENGTH,
            ),
            hashes.SHA256(),
        )
        return True
    except Exception as exc:
        logger.debug("Signature verification error: %s", exc)
        return False


def decode_bundle(content: str) -> dict:
    """
    Decode a PEM-like .lic bundle text back to a dict.
    Raises ValueError if the content cannot be decoded.
    """
    import base64 as _b64
    lines = [ln for ln in content.strip().splitlines() if not ln.startswith("-----")]
    b64   = "".join(lines).strip()
    try:
        return json.loads(_b64.b64decode(b64).decode())
    except Exception as exc:
        raise ValueError(f"Cannot decode bundle: {exc}") from exc


def verify_bundle(bundle: dict):
    """
    Verify a decoded .lic bundle using the embedded MASTER_PUBLIC_KEY_PEM.

    Returns a 3-tuple: (ok: bool, error: str, license_data: dict | None)
    On success, license_data is the validated license dict (including signature).
    """
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding
        from cryptography.hazmat.backends import default_backend
    except ImportError:
        return False, "cryptography library not installed.", None

    master_pem = MASTER_PUBLIC_KEY_PEM.strip().encode()
    if b"REPLACE_WITH_YOUR_MASTER_PUBLIC_KEY_PEM" in master_pem:
        return False, "Master public key not configured in this application.", None

    version      = bundle.get("version", 0)
    pub_pem_str  = bundle.get("public_key_pem", "")
    license_data = bundle.get("license", {})
    bundle_sig   = bundle.get("bundle_signature", "")

    if version < 1:
        return False, "Unsupported bundle version.", None
    if not pub_pem_str:
        return False, "Bundle missing customer public key.", None
    if not license_data:
        return False, "Bundle missing license payload.", None
    if not bundle_sig:
        return False, "Bundle missing master signature.", None

    # Signed payload = canonical({license, public_key_pem})
    signing_payload = {"license": license_data, "public_key_pem": pub_pem_str}
    try:
        master_pub = serialization.load_pem_public_key(master_pem, backend=default_backend())
        master_pub.verify(
            base64.b64decode(bundle_sig),
            _canonical(signing_payload),
            padding.PSS(
                mgf=padding.MGF1(hashes.SHA256()),
                salt_length=padding.PSS.MAX_LENGTH,
            ),
            hashes.SHA256(),
        )
    except Exception as exc:
        logger.warning("Bundle master-signature verification failed: %s", exc)
        return False, "Bundle signature invalid — possible tampering or wrong master key.", None

    # Master sig OK — also verify the inner license signature using the bundled public key
    lic_sig     = license_data.get("signature", "")
    lic_payload = {k: v for k, v in license_data.items() if k != "signature"}
    try:
        cust_pub = serialization.load_pem_public_key(pub_pem_str.encode(), backend=default_backend())
        cust_pub.verify(
            base64.b64decode(lic_sig),
            _canonical(lic_payload),
            padding.PSS(
                mgf=padding.MGF1(hashes.SHA256()),
                salt_length=padding.PSS.MAX_LENGTH,
            ),
            hashes.SHA256(),
        )
    except Exception as exc:
        return False, f"License payload signature invalid: {exc}", None

    return True, "", license_data


# ---------------------------------------------------------------------------
# LicenseStatus dataclass-style object
# ---------------------------------------------------------------------------

class LicenseStatus:
    def __init__(
        self,
        valid: bool,
        license_type: str,
        issued_to: str,
        license_key: str,
        expiry: Optional[str],
        features: Set[str],
        message: str,
        days_remaining: Optional[int] = None,
    ):
        self.valid         = valid
        self.license_type  = license_type   # "normal" | "pro"
        self.issued_to     = issued_to
        self.license_key   = license_key
        self.expiry        = expiry
        self.features      = features
        self.message       = message
        self.days_remaining = days_remaining

    def to_dict(self) -> dict:
        return {
            "valid":          self.valid,
            "license_type":   self.license_type,
            "issued_to":      self.issued_to,
            "license_key":    self.license_key,
            "expiry":         self.expiry,
            "days_remaining": self.days_remaining,
            "message":        self.message,
            "features":       sorted(self.features),
        }


def _unlicensed_status() -> LicenseStatus:
    """No license file — grant all Pro features (internal build)."""
    return LicenseStatus(
        valid=True,
        license_type="pro",
        issued_to="Internal Build",
        license_key="",
        expiry=None,
        features=PRO_FEATURES,
        message="All features active (internal build — no license required).",
    )


def _normal_status(msg: str) -> LicenseStatus:
    return LicenseStatus(
        valid=False,
        license_type="normal",
        issued_to="",
        license_key="",
        expiry=None,
        features=NORMAL_FEATURES,
        message=msg,
    )


# ---------------------------------------------------------------------------
# LicenseManager
# ---------------------------------------------------------------------------

class LicenseManager:
    """
    Singleton-style manager — call load() at application startup.
    Use is_feature_enabled(feature) to check access anywhere in the app.
    """

    _instance: Optional["LicenseManager"] = None

    def __init__(self):
        self._status: LicenseStatus = _normal_status("License not loaded.")

    # -- class-level singleton access ----------------------------------------

    @classmethod
    def get(cls) -> "LicenseManager":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    # -- public API -----------------------------------------------------------

    @property
    def status(self) -> LicenseStatus:
        return self._status

    @property
    def license_type(self) -> str:
        return self._status.license_type

    @property
    def is_pro(self) -> bool:
        return self._status.license_type == "pro" and self._status.valid

    def is_feature_enabled(self, feature: str) -> bool:
        return feature in self._status.features

    def load(self, license_file: Optional[Path] = None) -> LicenseStatus:
        """
        Load and validate the license file.
        Always returns a LicenseStatus — never raises.
        """
        path = license_file or LICENSE_FILE
        self._status = self._validate(path)
        self._log_result()
        return self._status

    def reload(self) -> LicenseStatus:
        """Re-read the license file (e.g. after uploading a new one)."""
        return self.load()

    # -- internal validation --------------------------------------------------

    def _validate(self, path: Path) -> LicenseStatus:
        if not path.exists():
            logger.info("License file not found at %s — running in internal (all-features) mode.", path)
            return _unlicensed_status()

        try:
            raw = path.read_text(encoding="utf-8")
            data: dict = json.loads(raw)
        except Exception as exc:
            logger.warning("License: failed to read/parse license file: %s", exc)
            return _normal_status("License file unreadable or malformed.")

        # Extract + remove signature
        sig_b64 = data.get("signature")
        if not sig_b64:
            logger.warning("License: no signature field in license file.")
            return _normal_status("License signature missing — falling back to Normal.")

        payload = {k: v for k, v in data.items() if k != "signature"}

        # Verify signature
        if not _verify_signature(payload, sig_b64):
            logger.error("License: INVALID signature detected — possible tampering.")
            return _normal_status("License signature invalid — falling back to Normal.")

        # Signature valid — parse fields
        lic_type   = payload.get("type", "normal").lower()
        issued_to  = payload.get("issued_to", "")
        lic_key    = payload.get("license_key", "")
        expiry_str = payload.get("expiry", "")

        # Optional machine binding
        machine_id = payload.get("machine_id")
        if machine_id:
            current_machine = socket.gethostname()
            if current_machine != machine_id:
                logger.error(
                    "License: machine mismatch (license=%s, current=%s).",
                    machine_id, current_machine
                )
                return _normal_status(
                    f"License not valid for this machine ({current_machine})."
                )

        # Check expiry
        days_remaining: Optional[int] = None
        if expiry_str:
            try:
                exp_date = datetime.strptime(expiry_str, "%Y-%m-%d").date()
                today    = date.today()
                if exp_date < today:
                    logger.warning(
                        "License EXPIRED on %s for %s — downgrading to Normal.",
                        expiry_str, issued_to
                    )
                    return LicenseStatus(
                        valid=False,
                        license_type="normal",
                        issued_to=issued_to,
                        license_key=lic_key,
                        expiry=expiry_str,
                        days_remaining=0,
                        features=NORMAL_FEATURES,
                        message=f"License expired on {expiry_str}. Downgraded to Normal.",
                    )
                days_remaining = (exp_date - today).days
            except ValueError:
                logger.warning("License: invalid expiry date format '%s'.", expiry_str)

        # Assign feature set
        features = PRO_FEATURES if lic_type == "pro" else NORMAL_FEATURES

        logger.info(
            "License VALID — type=%s  issued_to=%s  expires=%s  (%s days)",
            lic_type, issued_to, expiry_str, days_remaining
        )

        msg = (
            f"Pro license active — {days_remaining} days remaining."
            if lic_type == "pro"
            else "Normal license active."
        )

        return LicenseStatus(
            valid=True,
            license_type=lic_type,
            issued_to=issued_to,
            license_key=lic_key,
            expiry=expiry_str,
            days_remaining=days_remaining,
            features=features,
            message=msg,
        )

    def _log_result(self):
        s = self._status
        if s.valid:
            logger.info(
                "🔑 License: %s | Issued to: %s | Expires: %s | Features: %d",
                s.license_type.upper(), s.issued_to or "—", s.expiry or "—",
                len(s.features),
            )
        else:
            logger.warning("⚠️  License: %s", s.message)


# ---------------------------------------------------------------------------
# FastAPI dependency
# ---------------------------------------------------------------------------

from fastapi import HTTPException, Request


def require_feature(feature: str):
    """
    FastAPI dependency factory.

    Usage:
        @router.get("/some-pro-endpoint", dependencies=[Depends(require_feature("scheduling"))])
    """
    def _check(request: Request):
        lm: LicenseManager = request.app.state.license_manager
        if not lm.is_feature_enabled(feature):
            label = FEATURE_LABELS.get(feature, feature)
            logger.warning(
                "Feature '%s' access denied (license_type=%s, path=%s)",
                feature, lm.license_type, request.url.path
            )
            raise HTTPException(
                status_code=403,
                detail=f"'{label}' is a Pro feature. Upgrade your license to access it."
            )
    return _check


# ---------------------------------------------------------------------------
# Module-level convenience (delegates to the singleton)
# ---------------------------------------------------------------------------

def get_license_manager() -> LicenseManager:
    return LicenseManager.get()


def is_feature_enabled(feature: str) -> bool:
    return LicenseManager.get().is_feature_enabled(feature)
