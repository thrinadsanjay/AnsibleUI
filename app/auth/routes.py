"""
Authentication routes.
Handles login, logout, and session management.
"""

from fastapi import APIRouter, Request, Form, HTTPException, status, Depends
from fastapi.responses import RedirectResponse, HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from .utils import create_session_token, user_store
from .middleware import SESSION_COOKIE_NAME
from ..config import get_settings
from .models import User, get_db
import bcrypt

router = APIRouter(tags=["authentication"])

# Templates will be set by main app
templates: Jinja2Templates = None


def set_templates(t: Jinja2Templates):
    """Set the templates instance from main app."""
    global templates
    templates = t


@router.get("/api/auth/config")
async def get_auth_config():
    """Get authentication configuration (guest mode status)."""
    settings = get_settings()
    return {
        "guest_mode": settings.guest_mode
    }


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, error: str = None, next: str = "/"):
    """Render the login page."""
    return templates.TemplateResponse(
        "auth/login.html",
        {
            "request": request,
            "error": error,
            "next": next
        }
    )


@router.post("/login")
async def login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    next: str = Form("/"),
    db: Session = Depends(get_db)
):
    """
    Handle login form submission.
    
    Creates a session and sets the session cookie on success.
    Checks both in-memory user store and database users.
    """
    authenticated = False
    user_obj = None
    
    # First try in-memory user store (for legacy admin user)
    if user_store.verify_user(username, password):
        authenticated = True
    else:
        # Check database for local users
        user_obj = db.query(User).filter(User.username == username).first()
        if user_obj and user_obj.auth_provider == 'local' and user_obj.is_active:
            # Verify password using bcrypt
            if user_obj.password_hash:
                try:
                    authenticated = bcrypt.checkpw(
                        password.encode('utf-8'),
                        user_obj.password_hash.encode('utf-8')
                    )
                except Exception:
                    authenticated = False
    
    if not authenticated:
        return templates.TemplateResponse(
            "auth/login.html",
            {
                "request": request,
                "error": "Invalid username or password",
                "next": next
            },
            status_code=status.HTTP_401_UNAUTHORIZED
        )
    
    # Create session token
    session_token = create_session_token(username)
    
    # Create redirect response
    response = RedirectResponse(
        url=next if next.startswith("/") else "/",
        status_code=status.HTTP_303_SEE_OTHER
    )
    
    # Set session cookie
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=session_token,
        httponly=True,
        secure=False,  # Set to True in production with HTTPS
        samesite="lax",
        max_age=3600,  # 1 hour
        path="/"  # Ensure cookie is sent for all paths
    )
    
    return response


@router.get("/logout")
@router.post("/logout")
async def logout(request: Request):
    """
    Handle logout.
    
    Clears the session cookie and redirects to login.
    """
    response = RedirectResponse(
        url="/login",
        status_code=status.HTTP_303_SEE_OTHER
    )
    
    response.delete_cookie(SESSION_COOKIE_NAME)
    
    return response


@router.get("/guest")
async def guest_login(request: Request):
    """
    Handle guest login.
    Creates a guest session with read-only access.
    """
    settings = get_settings()
    
    if not settings.guest_mode:
        return RedirectResponse(
            url="/login?error=Guest+mode+is+disabled",
            status_code=status.HTTP_303_SEE_OTHER
        )
    
    # Create guest session token
    session_token = create_session_token("guest", expire_minutes=settings.session_expire_minutes)
    
    response = RedirectResponse(
        url="/",
        status_code=status.HTTP_303_SEE_OTHER
    )
    
    # Set session cookie
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=session_token,
        httponly=True,
        secure=False,
        samesite="lax",
        max_age=3600,
        path="/"
    )
    
    return response
