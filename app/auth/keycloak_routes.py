"""
Keycloak OAuth routes for SSO authentication.
"""

import secrets
from typing import Optional
from fastapi import APIRouter, Request, HTTPException, Depends
from fastapi.responses import RedirectResponse
from datetime import datetime

from .keycloak import get_keycloak_client, get_keycloak_config, KeycloakClient
from .utils import create_session_token
from .models import User, Role, get_async_session
from sqlalchemy import select
from sqlalchemy.orm import selectinload


router = APIRouter(prefix="/auth/keycloak", tags=["keycloak"])


def require_keycloak_enabled():
    """Dependency to check if Keycloak is enabled."""
    config = get_keycloak_config()
    if not config.enabled:
        raise HTTPException(status_code=400, detail="Keycloak authentication is not enabled")
    return config


@router.get("/login")
async def keycloak_login(request: Request, config=Depends(require_keycloak_enabled)):
    """
    Initiate Keycloak OAuth2 login flow.
    Redirects to Keycloak authorization endpoint.
    """
    client = get_keycloak_client()
    if not client:
        raise HTTPException(status_code=500, detail="Keycloak client not configured")
    
    # Generate state for CSRF protection
    state = secrets.token_urlsafe(32)
    
    # Store state in session
    request.session["oauth_state"] = state
    
    # Build redirect URI
    redirect_uri = str(request.url_for("keycloak_callback"))
    
    # Get authorization URL
    auth_url = await client.get_authorization_url(redirect_uri, state)
    
    return RedirectResponse(url=auth_url)


@router.get("/callback")
async def keycloak_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
    error_description: Optional[str] = None
):
    """
    Handle Keycloak OAuth2 callback.
    Exchange authorization code for tokens and create session.
    """
    # Check for errors
    if error:
        return RedirectResponse(
            url=f"/login?error={error_description or error}",
            status_code=303
        )
    
    # Validate state
    stored_state = request.session.get("oauth_state")
    if not stored_state or stored_state != state:
        return RedirectResponse(
            url="/login?error=Invalid state parameter",
            status_code=303
        )
    
    # Clear state from session
    request.session.pop("oauth_state", None)
    
    if not code:
        return RedirectResponse(
            url="/login?error=No authorization code received",
            status_code=303
        )
    
    client = get_keycloak_client()
    if not client:
        return RedirectResponse(
            url="/login?error=Keycloak not configured",
            status_code=303
        )
    
    try:
        # Exchange code for tokens
        redirect_uri = str(request.url_for("keycloak_callback"))
        tokens = await client.exchange_code(code, redirect_uri)
        
        # Get user info
        userinfo = await client.get_userinfo(tokens["access_token"])
        
        # Get or create user in local database
        user = await get_or_create_keycloak_user(userinfo, tokens)
        
        if not user:
            return RedirectResponse(
                url="/login?error=Failed to create user account",
                status_code=303
            )
        
        # Create session
        session_token = create_session_token(user.username)
        
        # Store session info
        request.session["user"] = user.username
        request.session["auth_provider"] = "keycloak"
        request.session["access_token"] = tokens["access_token"]
        request.session["refresh_token"] = tokens.get("refresh_token")
        request.session["id_token"] = tokens.get("id_token")
        
        # Redirect to dashboard
        response = RedirectResponse(url="/dashboard", status_code=303)
        response.set_cookie(
            key="session_token",
            value=session_token,
            httponly=True,
            samesite="lax",
            max_age=86400  # 24 hours
        )
        
        return response
        
    except Exception as e:
        return RedirectResponse(
            url=f"/login?error={str(e)}",
            status_code=303
        )


@router.get("/logout")
async def keycloak_logout(request: Request):
    """
    Logout from Keycloak and local session.
    """
    client = get_keycloak_client()
    
    # Get refresh token for Keycloak logout
    refresh_token = request.session.get("refresh_token")
    
    # Clear local session
    request.session.clear()
    
    # Logout from Keycloak
    if client and refresh_token:
        try:
            await client.logout(refresh_token)
        except Exception:
            pass  # Ignore logout errors
    
    # Clear session cookie
    response = RedirectResponse(url="/login", status_code=303)
    response.delete_cookie("session_token")
    
    return response


@router.get("/config")
async def get_keycloak_status():
    """
    Get current Keycloak configuration status.
    """
    config = get_keycloak_config()
    
    return {
        "enabled": config.enabled,
        "server_url": config.server_url,
        "realm": config.realm,
        "client_id": config.client_id
    }


@router.post("/test")
async def test_keycloak_connection(config=Depends(require_keycloak_enabled)):
    """
    Test connection to Keycloak server.
    """
    client = get_keycloak_client()
    if not client:
        return {"status": "error", "message": "Keycloak client not configured"}
    
    return await client.test_connection()


async def get_or_create_keycloak_user(userinfo: dict, tokens: dict) -> Optional[User]:
    """
    Get or create a local user record for a Keycloak user.
    """
    provider_user_id = userinfo.get("sub")
    username = userinfo.get("preferred_username") or userinfo.get("email")
    email = userinfo.get("email", "")
    
    if not provider_user_id or not username:
        return None
    
    async with get_async_session() as session:
        # Look for existing user by provider ID
        result = await session.execute(
            select(User)
            .options(selectinload(User.roles))
            .where(
                User.auth_provider == "keycloak",
                User.provider_user_id == provider_user_id
            )
        )
        user = result.scalar_one_or_none()
        
        if user:
            # Update last login
            user.last_login = datetime.utcnow()
            await session.commit()
            return user
        
        # Check if username exists with different auth provider
        result = await session.execute(
            select(User).where(User.username == username)
        )
        existing_user = result.scalar_one_or_none()
        
        if existing_user:
            if existing_user.auth_provider == "keycloak":
                # Same provider, different provider_id - update it
                existing_user.provider_user_id = provider_user_id
                existing_user.last_login = datetime.utcnow()
                await session.commit()
                return existing_user
            else:
                # Different auth provider - append suffix to username
                username = f"{username}_kc"
        
        # Create new user
        # Check Keycloak groups/roles for admin status
        kc_roles = userinfo.get("groups", []) + userinfo.get("realm_access", {}).get("roles", [])
        is_admin = "admin" in kc_roles or "Admin" in kc_roles or "realm-admin" in kc_roles
        
        # Get default role
        result = await session.execute(
            select(Role).where(Role.name == "admin" if is_admin else "user")
        )
        role = result.scalar_one_or_none()
        
        user = User(
            username=username,
            email=email,
            auth_provider="keycloak",
            provider_user_id=provider_user_id,
            is_active=True,
            is_admin=is_admin
        )
        
        if role:
            user.roles.append(role)
        
        session.add(user)
        await session.commit()
        await session.refresh(user)
        
        return user
