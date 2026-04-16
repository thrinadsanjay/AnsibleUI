"""
Ansible UI — Licensing System (Disabled)
=========================================
All features are enabled by default. No license required.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Set

# ---------------------------------------------------------------------------
# Feature definitions — ALL features enabled
# ---------------------------------------------------------------------------

ALL_FEATURES: Set[str] = {
    "dashboard",
    "playbooks",
    "playbook_view",
    "playbook_edit",
    "playbook_delete",
    "playbook_create",
    "role_create",
    "logs",
    "history",
    "variables",
    "inventory",
    "users",
    "local_execution",
    "remote_execution",
    "scheduling",
    "approvals",
    "notifications",
    "teams_integration",
    "rollback",
    "secrets",
    "insights",
    "tag_execution",
    "advanced_search",
    "keycloak",
    "smtp",
    "settings_general",
    "settings_notifications",
    "settings_backups",
}

# For backwards compatibility
NORMAL_FEATURES = ALL_FEATURES
PRO_FEATURES = ALL_FEATURES

FEATURE_LABELS: Dict[str, str] = {
    "dashboard":             "Dashboard",
    "playbooks":             "Playbooks",
    "playbook_view":         "View Playbooks",
    "playbook_edit":         "Edit / Delete Playbooks",
    "playbook_delete":       "Delete Playbooks",
    "playbook_create":       "Create Playbooks",
    "role_create":           "Create Roles",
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
    "settings_notifications": "Notification Settings",
    "settings_backups":      "Backup Settings",
}


@dataclass
class LicenseStatus:
    """License status info."""
    valid: bool = True
    message: str = "All Features Enabled"
    license_type: str = "pro"
    issued_to: str = "Internal Build"
    expiry: str = "Never"
    features: Set[str] = field(default_factory=lambda: ALL_FEATURES)

    def to_dict(self) -> dict:
        return {
            "valid": self.valid,
            "message": self.message,
            "license_type": self.license_type,
            "issued_to": self.issued_to,
            "expiry": self.expiry,
            "features": list(self.features),
        }


class LicenseManager:
    """
    Simplified license manager — all features always enabled.
    """
    _instance = None

    def __init__(self):
        self.status = LicenseStatus()

    @classmethod
    def get(cls) -> "LicenseManager":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def load(self) -> None:
        """No-op for compatibility."""
        pass

    def reload(self) -> None:
        """No-op for compatibility."""
        pass

    @property
    def license_type(self) -> str:
        return "pro"

    @property
    def is_pro(self) -> bool:
        return True

    @property
    def is_valid(self) -> bool:
        return True

    def is_feature_enabled(self, feature: str) -> bool:
        """All features are enabled."""
        return True

    def get_enabled_features(self) -> Set[str]:
        return ALL_FEATURES

    def activate_bundle(self, content: str) -> dict:
        """No-op — returns success for compatibility."""
        return {"success": True, "message": "Licensing disabled — all features enabled"}


# ---------------------------------------------------------------------------
# Helper functions for feature gating (all features enabled)
# ---------------------------------------------------------------------------

def is_feature_enabled(feature: str) -> bool:
    """Check if a feature is enabled. Always returns True."""
    return True


def require_feature(feature: str):
    """
    FastAPI dependency that checks if a feature is enabled.
    Since all features are enabled, this is a no-op dependency.
    """
    async def _check():
        # All features are enabled, no check needed
        pass
    return _check
