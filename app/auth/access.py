"""
Small authorization helpers shared by the execution, package and credential APIs.
"""

from typing import Optional

from fastapi import HTTPException, Request

from .rbac import Permissions, has_permission
from .utils import require_admin


async def user_is_admin(username: str) -> bool:
    """True for the configured admin, legacy admins and DB users flagged is_admin."""
    try:
        await require_admin(username)
        return True
    except HTTPException:
        return False


async def can_view_execution(username: str, owner: Optional[str]) -> bool:
    if owner and username == owner:
        return True
    if await user_is_admin(username):
        return True
    return any(has_permission(username, p) for p in (Permissions.HISTORY_READ, Permissions.LOGS_READ))


async def can_control_execution(username: str, owner: Optional[str]) -> bool:
    """Cancelling is limited to the user who started the run and administrators."""
    if owner and username == owner and username != "guest":
        return True
    return await user_is_admin(username)


def client_ip(request: Optional[Request]) -> Optional[str]:
    if request is None or request.client is None:
        return None
    return request.client.host
