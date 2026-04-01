"""
Authentication utilities.
Provides password hashing and session token management.
"""

import secrets
import hashlib
import hmac
from datetime import datetime, timedelta
from typing import Optional, Dict, Any
from dataclasses import dataclass

try:
    import bcrypt
    BCRYPT_AVAILABLE = True
except ImportError:
    BCRYPT_AVAILABLE = False

from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

from ..config import get_settings


@dataclass
class SessionData:
    """Session data stored in the token."""
    username: str
    created_at: datetime
    expires_at: datetime
    
    def is_expired(self) -> bool:
        """Check if the session has expired."""
        return datetime.now() > self.expires_at
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for serialization."""
        return {
            "username": self.username,
            "created_at": self.created_at.isoformat(),
            "expires_at": self.expires_at.isoformat()
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SessionData":
        """Create SessionData from dictionary."""
        return cls(
            username=data["username"],
            created_at=datetime.fromisoformat(data["created_at"]),
            expires_at=datetime.fromisoformat(data["expires_at"])
        )


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """
    Verify a plain password against a hashed password.
    
    Args:
        plain_password: The plain text password to verify
        hashed_password: The bcrypt hashed password to compare against
    
    Returns:
        True if the password matches, False otherwise
    """
    if not hashed_password:
        return False
    
    try:
        if BCRYPT_AVAILABLE and hashed_password.startswith("$2"):
            # Use bcrypt directly for bcrypt hashes
            return bcrypt.checkpw(
                plain_password.encode('utf-8'),
                hashed_password.encode('utf-8')
            )
        else:
            # Fallback: simple comparison (for plain text passwords in dev)
            return hmac.compare_digest(plain_password, hashed_password)
    except Exception as e:
        print(f"Password verification error: {e}")
        return False


def get_password_hash(password: str) -> str:
    """
    Hash a password using bcrypt.
    
    Args:
        password: The plain text password to hash
    
    Returns:
        The bcrypt hashed password
    """
    if BCRYPT_AVAILABLE:
        salt = bcrypt.gensalt(rounds=12)
        return bcrypt.hashpw(password.encode('utf-8'), salt).decode('utf-8')
    else:
        # Fallback: SHA256 (not recommended for production)
        return hashlib.sha256(password.encode('utf-8')).hexdigest()


def create_session_token(username: str, expire_minutes: Optional[int] = None) -> str:
    """
    Create a signed session token.
    
    Args:
        username: The username to include in the token
        expire_minutes: Optional expiration time in minutes
    
    Returns:
        A signed session token string
    """
    settings = get_settings()
    
    if expire_minutes is None:
        expire_minutes = settings.session_expire_minutes
    
    serializer = URLSafeTimedSerializer(settings.secret_key)
    
    session_data = SessionData(
        username=username,
        created_at=datetime.now(),
        expires_at=datetime.now() + timedelta(minutes=expire_minutes)
    )
    
    return serializer.dumps(session_data.to_dict())


def verify_session_token(token: str) -> Optional[SessionData]:
    """
    Verify and decode a session token.
    
    Args:
        token: The session token to verify
    
    Returns:
        SessionData if valid, None otherwise
    """
    settings = get_settings()
    serializer = URLSafeTimedSerializer(settings.secret_key)
    
    try:
        # Max age in seconds (add some buffer for clock skew)
        max_age = settings.session_expire_minutes * 60 + 60
        
        data = serializer.loads(token, max_age=max_age)
        session = SessionData.from_dict(data)
        
        # Additional expiration check
        if session.is_expired():
            return None
        
        return session
        
    except (BadSignature, SignatureExpired, KeyError, ValueError):
        return None


def generate_secure_token(length: int = 32) -> str:
    """Generate a cryptographically secure random token."""
    return secrets.token_urlsafe(length)


# User store (in production, replace with database)
class UserStore:
    """
    Simple user store for authentication.
    In production, replace with a proper database.
    """
    
    def __init__(self):
        self._users: Dict[str, Dict[str, Any]] = {}
        self._initialize_default_user()
    
    def _initialize_default_user(self) -> None:
        """Initialize the default admin user from settings."""
        settings = get_settings()
        
        if settings.admin_username:
            # Use password hash if provided, otherwise hash the plain password
            if settings.admin_password_hash:
                password_hash = settings.admin_password_hash
            elif settings.admin_password:
                password_hash = get_password_hash(settings.admin_password)
            else:
                # Default fallback
                password_hash = get_password_hash("admin123")
            
            self._users[settings.admin_username] = {
                "username": settings.admin_username,
                "password_hash": password_hash,
                "role": "admin",
                "created_at": datetime.now()
            }
    
    def get_user(self, username: str) -> Optional[Dict[str, Any]]:
        """Get user by username."""
        return self._users.get(username)
    
    def verify_user(self, username: str, password: str) -> bool:
        """Verify user credentials."""
        user = self.get_user(username)
        if not user:
            return False
        return verify_password(password, user["password_hash"])
    
    def add_user(
        self,
        username: str,
        password: str,
        role: str = "user"
    ) -> bool:
        """Add a new user."""
        if username in self._users:
            return False
        
        self._users[username] = {
            "username": username,
            "password_hash": get_password_hash(password),
            "role": role,
            "created_at": datetime.now()
        }
        return True
    
    def update_password(self, username: str, new_password: str) -> bool:
        """Update user password."""
        if username not in self._users:
            return False
        
        self._users[username]["password_hash"] = get_password_hash(new_password)
        return True
    
    def delete_user(self, username: str) -> bool:
        """Delete a user."""
        if username in self._users:
            del self._users[username]
            return True
        return False
    
    def list_users(self) -> list:
        """List all users (without password hashes)."""
        return [
            {
                "username": u["username"],
                "role": u["role"],
                "created_at": u["created_at"].isoformat()
            }
            for u in self._users.values()
        ]


# Global user store instance
user_store = UserStore()


# FastAPI Dependencies
from fastapi import Request, HTTPException, status, Depends


# Cookie name - must match middleware.py
SESSION_COOKIE_NAME = "ansible_session"


async def get_current_user(request: Request) -> str:
    """
    FastAPI dependency to get the current authenticated user.
    Raises HTTPException if not authenticated.
    Returns the username as a string.
    """
    # Check session token from cookie
    session_token = request.cookies.get(SESSION_COOKIE_NAME)
    
    if session_token:
        session = verify_session_token(session_token)
        if session:
            return session.username
    
    # Check for Keycloak session from starlette session middleware
    try:
        if 'session' in request.scope:
            username = request.session.get("user")
            if username:
                return username
    except Exception:
        pass
    
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated"
    )


async def require_admin(user: str = Depends(get_current_user)) -> str:
    """
    FastAPI dependency to require admin privileges.
    Must be used after get_current_user.
    """
    username = user
    settings = get_settings()
    
    # Check if it's the configured admin user
    if username == settings.admin_username:
        return user
    
    # Check user store
    stored_user = user_store.get_user(username)
    if stored_user and stored_user.get("role") == "admin":
        return user
    
    # Check database for admin role
    try:
        from .models import User, get_async_session
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload
        
        # Use sync session for simplicity in dependency
        from .models import SessionLocal
        with SessionLocal() as session:
            from sqlalchemy import select
            result = session.execute(
                select(User).where(User.username == username)
            )
            db_user = result.scalar_one_or_none()
            
            if db_user and db_user.is_admin:
                return user
    except Exception:
        pass
    
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Admin privileges required"
    )
