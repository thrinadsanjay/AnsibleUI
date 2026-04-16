"""
Access Control API - Unified endpoints for managing Users, Groups, and Roles
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from typing import List, Dict, Any, Optional
from pydantic import BaseModel
from datetime import datetime

from app.auth.models import User, Role, Group, App, get_db
from app.auth.utils import get_current_user
from app.auth.rbac import Permissions, require_permission, log_permission_denial, get_user_permissions

router = APIRouter(prefix="/api/access-control", tags=["Access Control"])


# ===== Request/Response Models =====

class GroupCreate(BaseModel):
    name: str
    description: Optional[str] = None
    app_id: Optional[int] = None


class GroupUpdate(BaseModel):
    description: Optional[str] = None
    app_id: Optional[int] = None
    is_active: Optional[bool] = None


class GroupUsersRequest(BaseModel):
    group_name: str
    usernames: List[str]


class GroupRolesRequest(BaseModel):
    group_name: str
    role_names: List[str]


class RoleCreate(BaseModel):
    name: str
    display_name: str
    description: Optional[str] = None
    permissions: List[str]
    is_global: bool = True
    app_id: Optional[int] = None
    ui_config: Optional[Dict[str, Any]] = None


# ===== Group Management Endpoints =====

@router.get("/groups")
def list_groups(
    app_id: Optional[int] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """List all groups with optional app filtering."""
    query = db.query(Group)
    
    # Filter by app if specified
    if app_id is not None:
        query = query.filter((Group.app_id == app_id) | (Group.app_id == None))
    
    groups = query.all()
    return {"groups": [g.to_dict() for g in groups]}


@router.post("/groups")
def create_group(
    group_data: GroupCreate,
    current_username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Create a new group."""
    # Check if group name already exists
    existing = db.query(Group).filter(Group.name == group_data.name).first()
    if existing:
        raise HTTPException(status_code=400, detail="Group name already exists")
    
    # Validate app_id if provided
    if group_data.app_id:
        app = db.query(App).filter(App.id == group_data.app_id).first()
        if not app:
            raise HTTPException(status_code=404, detail="App not found")
    
    # Create group
    group = Group(
        name=group_data.name,
        description=group_data.description,
        app_id=group_data.app_id,
        is_active=True,
        created_by=current_username
    )
    
    db.add(group)
    db.commit()
    db.refresh(group)
    
    return {"message": "Group created successfully", "group": group.to_dict()}


@router.put("/groups/{group_name}")
def update_group(
    group_name: str,
    group_data: GroupUpdate,
    current_username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Update an existing group."""
    group = db.query(Group).filter(Group.name == group_name).first()
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    
    # Update fields
    if group_data.description is not None:
        group.description = group_data.description
    if group_data.app_id is not None:
        # Validate app exists
        app = db.query(App).filter(App.id == group_data.app_id).first()
        if not app:
            raise HTTPException(status_code=404, detail="App not found")
        group.app_id = group_data.app_id
    if group_data.is_active is not None:
        group.is_active = group_data.is_active
    
    group.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(group)
    
    return {"message": "Group updated successfully", "group": group.to_dict()}


@router.delete("/groups/{group_name}")
def delete_group(
    group_name: str,
    current_username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Delete a group (soft delete by deactivating)."""
    group = db.query(Group).filter(Group.name == group_name).first()
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    
    # Soft delete - deactivate instead of removing
    group.is_active = False
    group.updated_at = datetime.utcnow()
    db.commit()
    
    return {"message": "Group deactivated successfully"}


@router.post("/groups/add-users")
def add_users_to_group(
    request: GroupUsersRequest,
    current_username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Add multiple users to a group."""
    group = db.query(Group).filter(Group.name == request.group_name).first()
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    
    added = []
    already_member = []
    not_found = []
    
    for username in request.usernames:
        user = db.query(User).filter(User.username == username).first()
        if not user:
            not_found.append(username)
            continue
        
        if user in group.users:
            already_member.append(username)
            continue
        
        group.users.append(user)
        added.append(username)
    
    group.updated_at = datetime.utcnow()
    db.commit()
    
    return {
        "message": f"Added {len(added)} user(s) to group",
        "added": added,
        "already_member": already_member,
        "not_found": not_found
    }


@router.post("/groups/remove-users")
def remove_users_from_group(
    request: GroupUsersRequest,
    current_username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Remove multiple users from a group."""
    group = db.query(Group).filter(Group.name == request.group_name).first()
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    
    removed = []
    not_member = []
    not_found = []
    
    for username in request.usernames:
        user = db.query(User).filter(User.username == username).first()
        if not user:
            not_found.append(username)
            continue
        
        if user not in group.users:
            not_member.append(username)
            continue
        
        group.users.remove(user)
        removed.append(username)
    
    group.updated_at = datetime.utcnow()
    db.commit()
    
    return {
        "message": f"Removed {len(removed)} user(s) from group",
        "removed": removed,
        "not_member": not_member,
        "not_found": not_found
    }


@router.post("/groups/assign-roles")
def assign_roles_to_group(
    request: GroupRolesRequest,
    current_username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Assign multiple roles to a group."""
    group = db.query(Group).filter(Group.name == request.group_name).first()
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    
    assigned = []
    already_assigned = []
    not_found = []
    
    for role_name in request.role_names:
        role = db.query(Role).filter(Role.name == role_name).first()
        if not role:
            not_found.append(role_name)
            continue
        
        if role in group.roles:
            already_assigned.append(role_name)
            continue
        
        group.roles.append(role)
        assigned.append(role_name)
    
    group.updated_at = datetime.utcnow()
    db.commit()
    
    return {
        "message": f"Assigned {len(assigned)} role(s) to group",
        "assigned": assigned,
        "already_assigned": already_assigned,
        "not_found": not_found
    }


@router.post("/groups/remove-roles")
def remove_roles_from_group(
    request: GroupRolesRequest,
    current_username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Remove multiple roles from a group."""
    group = db.query(Group).filter(Group.name == request.group_name).first()
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    
    removed = []
    not_assigned = []
    not_found = []
    
    for role_name in request.role_names:
        role = db.query(Role).filter(Role.name == role_name).first()
        if not role:
            not_found.append(role_name)
            continue
        
        if role not in group.roles:
            not_assigned.append(role_name)
            continue
        
        group.roles.remove(role)
        removed.append(role_name)
    
    group.updated_at = datetime.utcnow()
    db.commit()
    
    return {
        "message": f"Removed {len(removed)} role(s) from group",
        "removed": removed,
        "not_assigned": not_assigned,
        "not_found": not_found
    }


# ===== Dynamic Role Management =====

@router.post("/roles/create")
def create_role(
    role_data: RoleCreate,
    current_username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Create a new custom role with selected permissions."""
    # Check if role name already exists
    existing = db.query(Role).filter(Role.name == role_data.name).first()
    if existing:
        raise HTTPException(status_code=400, detail="Role name already exists")
    
    # Validate app_id if provided
    if role_data.app_id:
        app = db.query(App).filter(App.id == role_data.app_id).first()
        if not app:
            raise HTTPException(status_code=404, detail="App not found")
    
    # Create role
    role = Role(
        name=role_data.name,
        display_name=role_data.display_name,
        description=role_data.description or f"Custom role: {role_data.display_name}",
        permissions=role_data.permissions,
        role_type='global' if role_data.is_global else 'app_scoped',
        app_id=role_data.app_id,
        ui_config=role_data.ui_config or {}
    )
    
    db.add(role)
    db.commit()
    db.refresh(role)
    
    return {"message": "Role created successfully", "role": role.to_dict()}


@router.get("/roles")
def list_roles(
    app_id: Optional[int] = None,
    include_global: bool = True,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """List all roles with optional app filtering."""
    query = db.query(Role)
    
    # Filter by app
    if app_id is not None:
        if include_global:
            query = query.filter((Role.app_id == app_id) | (Role.is_global == True))
        else:
            query = query.filter(Role.app_id == app_id)
    elif not include_global:
        query = query.filter(Role.is_global == False)
    
    roles = query.all()
    return {"roles": [r.to_dict() for r in roles]}


@router.get("/permissions")
def list_permissions(
    current_user: User = Depends(get_current_user)
):
    """List all available permissions."""
    # Get all permission constants from Permissions class
    perms = []
    for attr in dir(Permissions):
        if not attr.startswith('_') and attr.isupper():
            value = getattr(Permissions, attr)
            if isinstance(value, str) and ':' in value:
                category, action = value.split(':')
                perms.append({
                    "name": value,
                    "category": category,
                    "action": action,
                    "display_name": value.replace(':', ' - ').replace('_', ' ').title()
                })
    
    return {"permissions": perms}


# ===== User Management (moved from users.py) =====

@router.get("/users")
def list_users(
    app_id: Optional[int] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """List all users with their groups and roles."""
    users = db.query(User).all()
    
    return {
        "users": [
            {
                **u.to_dict(),
                "groups": [g.name for g in u.groups],
                "roles": [r.name for r in u.roles],
                "effective_permissions": list(get_user_permissions(u.username, db))
            }
            for u in users
        ]
    }


@router.get("/users/{username}/details")
def get_user_details(
    username: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get detailed information about a user including inherited permissions."""
    user = db.query(User).filter(User.username == username).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    # Get direct role permissions
    direct_permissions = set()
    for role in user.roles:
        if role.permissions:
            direct_permissions.update(role.permissions)
    
    # Get group role permissions
    group_permissions = {}
    for group in user.groups:
        if group.is_active:
            group_perms = set()
            for role in group.roles:
                if role.permissions:
                    group_perms.update(role.permissions)
            if group_perms:
                group_permissions[group.name] = list(group_perms)
    
    return {
        "user": user.to_dict(),
        "direct_roles": [r.to_dict() for r in user.roles],
        "groups": [g.to_dict() for g in user.groups],
        "direct_permissions": list(direct_permissions),
        "group_permissions": group_permissions,
        "effective_permissions": list(get_user_permissions(username, db))
    }


# ===== User Creation =====

class UserCreate(BaseModel):
    username: str
    email: str
    password: str
    full_name: Optional[str] = None
    is_admin: bool = False


@router.post("/users/create")
def create_user(
    user_data: UserCreate,
    current_username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Create a new local user. Requires authenticated user."""
    # Check if username exists
    existing_user = db.query(User).filter(User.username == user_data.username).first()
    if existing_user:
        raise HTTPException(status_code=400, detail="Username already exists")
    
    # Check if email exists
    if user_data.email:
        existing_email = db.query(User).filter(User.email == user_data.email).first()
        if existing_email:
            raise HTTPException(status_code=400, detail="Email already exists")
    
    # Hash password
    import bcrypt
    password_hash = bcrypt.hashpw(user_data.password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
    
    # Create user
    new_user = User(
        username=user_data.username,
        email=user_data.email,
        full_name=user_data.full_name,
        password_hash=password_hash,
        is_admin=user_data.is_admin,
        is_active=True,
        auth_provider='local'
    )
    
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    
    return {
        "message": "User created successfully",
        "user": new_user.to_dict()
    }


@router.post("/users/{username}/reset-password")
def reset_user_password(
    username: str,
    password_data: Dict[str, str],
    current_username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Reset a user's password."""
    user = db.query(User).filter(User.username == username).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    if user.auth_provider != 'local':
        raise HTTPException(status_code=400, detail="Cannot reset password for SSO users")
    
    new_password = password_data.get('new_password')
    if not new_password or len(new_password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
    
    # Hash password
    import bcrypt
    password_hash = bcrypt.hashpw(new_password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
    
    user.password_hash = password_hash
    db.commit()
    
    return {"message": "Password reset successfully"}


@router.put("/users/{username}")
def update_user(
    username: str,
    user_data: Dict[str, Any],
    current_username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Update user details (status, etc)."""
    user = db.query(User).filter(User.username == username).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    if 'is_active' in user_data:
        user.is_active = user_data['is_active']
    
    if 'is_admin' in user_data:
        user.is_admin = user_data['is_admin']
    
    db.commit()
    db.refresh(user)
    
    return {"message": "User updated successfully", "user": user.to_dict()}


@router.delete("/users/{username}")
def delete_user(
    username: str,
    current_username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Delete a user."""
    user = db.query(User).filter(User.username == username).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    db.delete(user)
    db.commit()
    
    return {"message": "User deleted successfully"}
