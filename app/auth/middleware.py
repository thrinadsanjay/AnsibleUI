"""
Authentication middleware and dependencies.
Handles session verification and route protection.
"""

from typing import Optional
from functools import wraps

from fastapi import Request, HTTPException, status, Depends
from fastapi.responses import RedirectResponse, JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from .utils import verify_session_token, SessionData
from .models import User, SessionLocal
from .rbac import get_user_permissions


# Routes that don't require authentication
PUBLIC_ROUTES = {
    "/login",
    "/guest",
    "/static",
    "/favicon.ico",
    "/health",
    "/api/auth",       # Auth config endpoints
    "/auth/oauth",     # Generic OAuth callbacks
    "/auth/keycloak",  # Backward compatibility aliases
}

# Cookie name for session
SESSION_COOKIE_NAME = "ansible_session"


class AuthMiddleware(BaseHTTPMiddleware):
    """
    Middleware to check authentication for protected routes.
    Redirects unauthenticated users to login page.
    """
    
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        
        # Allow public routes
        if self._is_public_route(path):
            return await call_next(request)
        
        # Check for session cookie (local auth)
        session_token = request.cookies.get(SESSION_COOKIE_NAME)
        
        if session_token:
            # Verify local session
            session = verify_session_token(session_token)
            
            if session:
                # Add session to request state for access in routes
                request.state.session = session
                request.state.user = session.username
                return await call_next(request)
        
        # Check for OAuth session (from starlette session middleware)
        try:
            if 'session' in request.scope and request.session.get('user'):
                # OAuth user is authenticated
                request.state.user = request.session.get('user')
                request.state.auth_provider = request.session.get('auth_provider', 'oauth')
                return await call_next(request)
        except Exception:
            pass
        
        # Not authenticated — return JSON 401 for API routes, redirect for UI routes
        if request.url.path.startswith('/api/'):
            return JSONResponse(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content={"detail": "Not authenticated", "redirect": "/login"}
            )
        response = self._redirect_to_login(request)
        if session_token:
            response.delete_cookie(SESSION_COOKIE_NAME)
        return response
    
    def _is_public_route(self, path: str) -> bool:
        """Check if the route is public."""
        for route in PUBLIC_ROUTES:
            if path.startswith(route):
                return True
        return False
    
    def _redirect_to_login(self, request: Request) -> RedirectResponse:
        """Create redirect response to login page."""
        # Store the original URL for redirect after login
        next_url = str(request.url.path)
        if request.url.query:
            next_url += f"?{request.url.query}"
        
        return RedirectResponse(
            url=f"/login?next={next_url}",
            status_code=status.HTTP_303_SEE_OTHER
        )


async def get_current_user(request: Request) -> str:
    """
    Dependency to get the current authenticated user.
    Verifies the session cookie directly - does not rely on middleware state.
    VERSION: 2
    """
    # Verify cookie directly
    session_token = request.cookies.get(SESSION_COOKIE_NAME)
    if session_token:
        session = verify_session_token(session_token)
        if session:
            return session.username
    
    # Check for OAuth session
    try:
        if 'session' in request.scope and request.session.get('user'):
            return request.session.get('user')
    except Exception:
        pass
    
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated"
    )


def is_guest_user(request: Request) -> bool:
    """Check if the current user is a guest (read-only mode)."""
    session_token = request.cookies.get(SESSION_COOKIE_NAME)
    if session_token:
        session = verify_session_token(session_token)
        if session and session.username == "guest":
            return True
    return False


async def require_non_guest(request: Request, user: str = Depends(get_current_user)) -> str:
    """
    Dependency that ensures the user is not a guest.
    Use this for write operations (execute, delete, modify).
    """
    if user == "guest":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Guest users cannot perform this action"
        )
    return user


async def get_optional_user(request: Request) -> Optional[str]:
    """
    Dependency to get the current user if authenticated, None otherwise.
    """
    # Check for user set by middleware
    user = getattr(request.state, "user", None)
    
    if user:
        return user
    
    # Fallback: check session directly
    session: Optional[SessionData] = getattr(request.state, "session", None)
    
    if session:
        return session.username
    
    return None


def require_auth(func):
    """
    Decorator to require authentication for a route.
    
    Usage:
        @app.get("/protected")
        @require_auth
        async def protected_route(request: Request):
            return {"user": request.state.user}
    """
    @wraps(func)
    async def wrapper(request: Request, *args, **kwargs):
        if not hasattr(request.state, "session") or request.state.session is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required"
            )
        return await func(request, *args, **kwargs)
    
    return wrapper


def get_user_context(request: Request) -> dict:
    """
    Get full user context including permissions for templates.
    This is NOT a FastAPI dependency - call it directly in routes.
    
    Returns:
        dict with: username, is_admin, permissions, is_guest
    """
    session_token = request.cookies.get(SESSION_COOKIE_NAME)
    if not session_token:
        # Check Keycloak session
        try:
            if 'session' in request.scope and request.session.get('user'):
                username = request.session.get('user')
            else:
                return None
        except Exception:
            return None
    else:
        session = verify_session_token(session_token)
        if not session:
            return None
        username = session.username
    
    # Check if user is in the legacy in-memory store (e.g., admin user)
    from .utils import user_store
    legacy_user = user_store.get_user(username)
    if legacy_user and legacy_user.get('role') == 'admin':
        # Legacy admin has full access
        return {
            "username": username,
            "is_admin": True,
            "is_guest": False,
            "permissions": {"manage_all"},
            "has_permission": lambda p: True
        }
    
    # Get user from database
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        
        if not user:
            # Guest or user without DB entry
            return {
                "username": username,
                "is_admin": False,
                "is_guest": username == "guest",
                "permissions": set(),
                "has_permission": lambda p: False
            }
        
        # Get permissions
        permissions = get_user_permissions(username, db)
        
        return {
            "username": username,
            "is_admin": user.is_admin,
            "is_guest": username == "guest",
            "permissions": permissions,
            "has_permission": lambda p: user.is_admin or p in permissions or "manage_all" in permissions
        }
    finally:
        db.close()
