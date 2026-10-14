"""
Audit trail for administrative actions (package, Galaxy and credential management).

Entries go to the ``audit_logs`` table and to app.log. Callers must only pass
metadata — never file contents, passwords or keys.
"""

from typing import Any, Dict, Optional

from .logging_utils import app_logger, error_logger


def audit(username: str, action: str, resource: str, details: Optional[Dict[str, Any]] = None,
          ip_address: Optional[str] = None) -> None:
    from ..auth.models import AuditLog, SessionLocal, User

    details = details or {}
    app_logger.info("AUDIT user=%s action=%s resource=%s details=%s", username, action, resource, details)
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        db.add(AuditLog(
            user_id=user.id if user else None,
            username=username,
            action=action,
            resource=resource[:255],
            details=details,
            ip_address=ip_address,
        ))
        db.commit()
    except Exception as exc:  # auditing must never break the operation itself
        db.rollback()
        error_logger.error("Failed to write audit log (%s %s): %s", action, resource, exc)
    finally:
        db.close()
