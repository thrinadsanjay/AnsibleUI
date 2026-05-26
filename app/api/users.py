"""
User management API endpoints.
CRUD operations for local users.
"""

from typing import List, Optional
from fastapi import APIRouter, HTTPException, Depends, Query
from pydantic import BaseModel, EmailStr
from datetime import datetime

from ..auth.utils import get_current_user, require_admin
from ..auth.models import User, Role, AuditLog, get_async_session
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
import bcrypt


router = APIRouter(prefix="/api/users", tags=["users"])


# Pydantic models
class UserCreate(BaseModel):
    username: str
    email: EmailStr
    password: str
    is_admin: bool = False
    roles: List[str] = []


class UserUpdate(BaseModel):
    email: Optional[EmailStr] = None
    is_admin: Optional[bool] = None
    is_active: Optional[bool] = None
    roles: Optional[List[str]] = None


class UserPasswordChange(BaseModel):
    new_password: str


class SelfPasswordResetRequest(BaseModel):
    current_password: str
    new_password: str
    confirm_password: str


class UserResponse(BaseModel):
    id: int
    username: str
    email: str
    auth_provider: str
    is_admin: bool
    is_active: bool
    roles: List[str]
    created_at: datetime
    last_login: Optional[datetime]
    
    class Config:
        from_attributes = True


class UserListResponse(BaseModel):
    users: List[UserResponse]
    total: int
    page: int
    page_size: int


class RoleResponse(BaseModel):
    id: int
    name: str
    description: Optional[str]
    permissions: dict
    
    class Config:
        from_attributes = True


def hash_password(password: str) -> str:
    """Hash a password using bcrypt."""
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(password.encode(), salt).decode()


async def log_audit(session, action: str, user_id: int, target_user_id: int, details: dict = None):
    """Log an audit entry."""
    audit = AuditLog(
        action=action,
        user_id=user_id,
        target_user_id=target_user_id,
        details=details or {}
    )
    session.add(audit)


@router.get("", response_model=UserListResponse)
async def list_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: Optional[str] = None,
    auth_provider: Optional[str] = None,
    current_user: dict = Depends(require_admin)
):
    """
    List all users with pagination.
    Admin only.
    """
    async with get_async_session() as session:
        # Build query
        query = select(User).options(selectinload(User.roles))
        count_query = select(func.count(User.id))
        
        # Apply filters
        if search:
            search_filter = f"%{search}%"
            query = query.where(
                (User.username.ilike(search_filter)) | 
                (User.email.ilike(search_filter))
            )
            count_query = count_query.where(
                (User.username.ilike(search_filter)) | 
                (User.email.ilike(search_filter))
            )
        
        if auth_provider:
            query = query.where(User.auth_provider == auth_provider)
            count_query = count_query.where(User.auth_provider == auth_provider)
        
        # Get total count
        result = await session.execute(count_query)
        total = result.scalar()
        
        # Apply pagination
        offset = (page - 1) * page_size
        query = query.offset(offset).limit(page_size).order_by(User.created_at.desc())
        
        # Execute
        result = await session.execute(query)
        users = result.scalars().all()
        
        return UserListResponse(
            users=[
                UserResponse(
                    id=u.id,
                    username=u.username,
                    email=u.email,
                    auth_provider=u.auth_provider,
                    is_admin=u.is_admin,
                    is_active=u.is_active,
                    roles=[r.name for r in u.roles],
                    created_at=u.created_at,
                    last_login=u.last_login
                )
                for u in users
            ],
            total=total,
            page=page,
            page_size=page_size
        )


@router.get("/current", response_model=UserResponse)
async def get_current_user_profile(current_user: str = Depends(get_current_user)):
    """
    Get current user information (safe static route for profile page).
    """
    async with get_async_session() as session:
        result = await session.execute(
            select(User)
            .options(selectinload(User.roles))
            .where(User.username == current_user)
        )
        user = result.scalar_one_or_none()

        if not user:
            # User from session but not in DB (legacy admin user)
            return UserResponse(
                id=0,
                username=current_user or "admin",
                email="",
                auth_provider="local",
                is_admin=True,
                is_active=True,
                roles=["admin"],
                created_at=datetime.utcnow(),
                last_login=datetime.utcnow()
            )

        return UserResponse(
            id=user.id,
            username=user.username,
            email=user.email,
            auth_provider=user.auth_provider,
            is_admin=user.is_admin,
            is_active=user.is_active,
            roles=[r.name for r in user.roles] if user.roles else [],
            created_at=user.created_at,
            last_login=user.last_login
        )


@router.post("/current/password")
async def reset_current_user_password(
    payload: SelfPasswordResetRequest,
    current_user: str = Depends(get_current_user)
):
    """
    Reset password for the currently logged-in user.
    """
    if payload.new_password != payload.confirm_password:
        raise HTTPException(status_code=400, detail="New password and confirmation do not match")

    if len(payload.new_password) < 8:
        raise HTTPException(status_code=400, detail="New password must be at least 8 characters")

    async with get_async_session() as session:
        result = await session.execute(
            select(User).where(User.username == current_user)
        )
        user = result.scalar_one_or_none()

        if not user:
            raise HTTPException(
                status_code=404,
                detail="Current user was not found in the local database"
            )

        if user.auth_provider != "local":
            raise HTTPException(
                status_code=400,
                detail="Password can only be changed for local users"
            )

        if not user.password_hash:
            raise HTTPException(status_code=400, detail="Current password is not configured")

        if not bcrypt.checkpw(payload.current_password.encode(), user.password_hash.encode()):
            raise HTTPException(status_code=400, detail="Current password is incorrect")

        user.password_hash = hash_password(payload.new_password)
        user.updated_at = datetime.utcnow()
        await session.commit()

    return {"message": "Password updated successfully"}


@router.get("/{user_id}", response_model=UserResponse)
async def get_user(
    user_id: int,
    current_user: dict = Depends(require_admin)
):
    """
    Get a specific user by ID.
    Admin only.
    """
    async with get_async_session() as session:
        result = await session.execute(
            select(User)
            .options(selectinload(User.roles))
            .where(User.id == user_id)
        )
        user = result.scalar_one_or_none()
        
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        
        return UserResponse(
            id=user.id,
            username=user.username,
            email=user.email,
            auth_provider=user.auth_provider,
            is_admin=user.is_admin,
            is_active=user.is_active,
            roles=[r.name for r in user.roles],
            created_at=user.created_at,
            last_login=user.last_login
        )


@router.post("", response_model=UserResponse, status_code=201)
async def create_user(
    user_data: UserCreate,
    current_user: dict = Depends(require_admin)
):
    """
    Create a new local user.
    Admin only.
    """
    async with get_async_session() as session:
        # Check if username exists
        result = await session.execute(
            select(User).where(User.username == user_data.username)
        )
        if result.scalar_one_or_none():
            raise HTTPException(status_code=400, detail="Username already exists")
        
        # Check if email exists
        result = await session.execute(
            select(User).where(User.email == user_data.email)
        )
        if result.scalar_one_or_none():
            raise HTTPException(status_code=400, detail="Email already exists")
        
        # Get roles
        roles = []
        for role_name in user_data.roles:
            result = await session.execute(
                select(Role).where(Role.name == role_name)
            )
            role = result.scalar_one_or_none()
            if role:
                roles.append(role)
        
        # Create user
        user = User(
            username=user_data.username,
            email=user_data.email,
            password_hash=hash_password(user_data.password),
            auth_provider="local",
            is_admin=user_data.is_admin,
            is_active=True,
            roles=roles
        )
        
        session.add(user)
        
        # Audit log
        await log_audit(
            session, 
            "user_created", 
            user_id=0,  # Admin user ID would go here
            target_user_id=0,
            details={"username": user_data.username}
        )
        
        await session.commit()
        await session.refresh(user)
        
        return UserResponse(
            id=user.id,
            username=user.username,
            email=user.email,
            auth_provider=user.auth_provider,
            is_admin=user.is_admin,
            is_active=user.is_active,
            roles=[r.name for r in user.roles] if user.roles else [],
            created_at=user.created_at,
            last_login=user.last_login
        )


@router.put("/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: int,
    user_data: UserUpdate,
    current_user: dict = Depends(require_admin)
):
    """
    Update a user.
    Admin only.
    """
    async with get_async_session() as session:
        result = await session.execute(
            select(User)
            .options(selectinload(User.roles))
            .where(User.id == user_id)
        )
        user = result.scalar_one_or_none()
        
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        
        # Update fields
        if user_data.email is not None:
            # Check if email exists for another user
            result = await session.execute(
                select(User).where(User.email == user_data.email, User.id != user_id)
            )
            if result.scalar_one_or_none():
                raise HTTPException(status_code=400, detail="Email already in use")
            user.email = user_data.email
        
        if user_data.is_admin is not None:
            user.is_admin = user_data.is_admin
        
        if user_data.is_active is not None:
            user.is_active = user_data.is_active
        
        if user_data.roles is not None:
            # Update roles
            user.roles = []
            for role_name in user_data.roles:
                result = await session.execute(
                    select(Role).where(Role.name == role_name)
                )
                role = result.scalar_one_or_none()
                if role:
                    user.roles.append(role)
        
        user.updated_at = datetime.utcnow()
        
        await session.commit()
        await session.refresh(user)
        
        return UserResponse(
            id=user.id,
            username=user.username,
            email=user.email,
            auth_provider=user.auth_provider,
            is_admin=user.is_admin,
            is_active=user.is_active,
            roles=[r.name for r in user.roles] if user.roles else [],
            created_at=user.created_at,
            last_login=user.last_login
        )


@router.delete("/{user_id}")
async def delete_user(
    user_id: int,
    current_user: str = Depends(require_admin)
):
    """
    Delete a user.
    Admin only.
    """
    async with get_async_session() as session:
        result = await session.execute(
            select(User).where(User.id == user_id)
        )
        user = result.scalar_one_or_none()
        
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        
        # Don't allow deleting yourself
        if user.username == current_user:
            raise HTTPException(status_code=400, detail="Cannot delete your own account")
        
        # OAuth-managed users should be deleted from the identity provider
        if user.auth_provider in ("keycloak", "oauth"):
            raise HTTPException(
                status_code=400, 
                detail="OAuth users must be deleted from the identity provider admin console"
            )
        
        await session.delete(user)
        await session.commit()
        
        return {"message": "User deleted successfully"}


@router.post("/{user_id}/password")
async def change_user_password(
    user_id: int,
    password_data: UserPasswordChange,
    current_user: dict = Depends(require_admin)
):
    """
    Change a user's password.
    Admin only. Only for local users.
    """
    async with get_async_session() as session:
        result = await session.execute(
            select(User).where(User.id == user_id)
        )
        user = result.scalar_one_or_none()
        
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        
        if user.auth_provider != "local":
            raise HTTPException(
                status_code=400,
                detail="Password can only be changed for local users"
            )
        
        user.password_hash = hash_password(password_data.new_password)
        user.updated_at = datetime.utcnow()
        
        await session.commit()
        
        return {"message": "Password changed successfully"}


@router.get("/roles/all", response_model=List[RoleResponse])
async def list_roles(current_user: dict = Depends(require_admin)):
    """
    List all available roles.
    Admin only.
    """
    async with get_async_session() as session:
        result = await session.execute(select(Role))
        roles = result.scalars().all()
        
        return [
            RoleResponse(
                id=r.id,
                name=r.name,
                description=r.description,
                permissions=r.permissions or {}
            )
            for r in roles
        ]


@router.get("/me", response_model=UserResponse)
async def get_current_user_info(current_user: str = Depends(get_current_user)):
    """
    Get current user information.
    """
    async with get_async_session() as session:
        result = await session.execute(
            select(User)
            .options(selectinload(User.roles))
            .where(User.username == current_user)
        )
        user = result.scalar_one_or_none()
        
        if not user:
            # User from session but not in DB (legacy admin user)
            return UserResponse(
                id=0,
                username=current_user or "admin",
                email="",
                auth_provider="local",
                is_admin=True,
                is_active=True,
                roles=["admin"],
                created_at=datetime.utcnow(),
                last_login=datetime.utcnow()
            )
        
        return UserResponse(
            id=user.id,
            username=user.username,
            email=user.email,
            auth_provider=user.auth_provider,
            is_admin=user.is_admin,
            is_active=user.is_active,
            roles=[r.name for r in user.roles] if user.roles else [],
            created_at=user.created_at,
            last_login=user.last_login
        )
