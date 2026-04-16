# Access Control Refactoring - Implementation Guide

## Overview
This document outlines the complete refactoring of Users, Groups, and RBAC into a unified **Access Control** module.

## ✅ Completed

### 1. Database Models
- ✅ Added `Group` model with app_id support
- ✅ Created `user_groups` association table
- ✅ Created `group_roles` association table
- ✅ Updated `User` model with groups relationship
- ✅ Migration script created: `migrate_groups.py`

## 🔄 Implementation Steps

### Phase 1: Run Migration & Update Backend

```bash
# 1. Run groups migration
docker exec ansible-ui python /app/migrate_groups.py

# 2. Restart container
docker restart ansible-ui
```

### Phase 2: Update Permission Checking (app/auth/rbac.py)

Replace `get_user_permissions()` to include group roles:

```python
def get_user_permissions(username: str, db: Session = None) -> Set[str]:
    """Get all permissions for a user from direct roles + group roles."""
    if db is None:
        db = SessionLocal()
        close_db = True
    else:
        close_db = False
    
    try:
        user = db.query(User).filter(User.username == username).first()
        if not user:
            return set()
        
        # Legacy admin check
        if user.is_admin:
            return {Permissions.ALL}
        
        # Collect permissions from direct roles
        permissions = set()
        for role in user.roles:
            if role.permissions:
                permissions.update(role.permissions)
        
        # Add permissions from group roles (INHERITANCE)
        for group in user.groups:
            if group.is_active:
                for role in group.roles:
                    if role.permissions:
                        permissions.update(role.permissions)
        
        return permissions
    finally:
        if close_db:
            db.close()
```

### Phase 3: Create Group Management API (app/api/access_control.py)

```python
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List, Optional
from pydantic import BaseModel

from ..auth.models import User, Role, Group, App, get_db
from ..auth.utils import get_current_user

router = APIRouter(prefix="/api/access-control", tags=["Access Control"])

# === Pydantic Models ===

class GroupCreate(BaseModel):
    name: str
    description: Optional[str] = None
    app_id: Optional[int] = None

class GroupUpdate(BaseModel):
    description: Optional[str] = None
    app_id: Optional[int] = None
    is_active: Optional[bool] = None

class GroupAddUsers(BaseModel):
    group_name: str
    usernames: List[str]

class GroupAssignRoles(BaseModel):
    group_name: str
    role_names: List[str]

# === Group CRUD ===

@router.get("/groups")
async def list_groups(
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """List all groups."""
    groups = db.query(Group).all()
    return [g.to_dict() for g in groups]

@router.post("/groups")
async def create_group(
    group_data: GroupCreate,
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Create a new group."""
    existing = db.query(Group).filter(Group.name == group_data.name).first()
    if existing:
        raise HTTPException(400, f"Group '{group_data.name}' already exists")
    
    group = Group(
        name=group_data.name,
        description=group_data.description,
        app_id=group_data.app_id,
        created_by=username
    )
    db.add(group)
    db.commit()
    db.refresh(group)
    
    return group.to_dict()

@router.put("/groups/{group_name}")
async def update_group(
    group_name: str,
    group_data: GroupUpdate,
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Update group details."""
    group = db.query(Group).filter(Group.name == group_name).first()
    if not group:
        raise HTTPException(404, f"Group '{group_name}' not found")
    
    if group_data.description is not None:
        group.description = group_data.description
    if group_data.app_id is not None:
        group.app_id = group_data.app_id
    if group_data.is_active is not None:
        group.is_active = group_data.is_active
    
    db.commit()
    db.refresh(group)
    return group.to_dict()

@router.delete("/groups/{group_name}")
async def delete_group(
    group_name: str,
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Delete a group."""
    group = db.query(Group).filter(Group.name == group_name).first()
    if not group:
        raise HTTPException(404, f"Group '{group_name}' not found")
    
    db.delete(group)
    db.commit()
    return {"message": f"Group '{group_name}' deleted"}

# === Group User Management ===

@router.post("/groups/add-users")
async def add_users_to_group(
    data: GroupAddUsers,
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Add users to a group."""
    group = db.query(Group).filter(Group.name == data.group_name).first()
    if not group:
        raise HTTPException(404, f"Group '{data.group_name}' not found")
    
    users = db.query(User).filter(User.username.in_(data.usernames)).all()
    if len(users) != len(data.usernames):
        found = {u.username for u in users}
        missing = set(data.usernames) - found
        raise HTTPException(404, f"Users not found: {', '.join(missing)}")
    
    for user in users:
        if user not in group.users:
            group.users.append(user)
    
    db.commit()
    return {"message": f"Added {len(users)} users to {data.group_name}"}

@router.post("/groups/remove-users")
async def remove_users_from_group(
    data: GroupAddUsers,
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Remove users from a group."""
    group = db.query(Group).filter(Group.name == data.group_name).first()
    if not group:
        raise HTTPException(404, f"Group '{data.group_name}' not found")
    
    users = db.query(User).filter(User.username.in_(data.usernames)).all()
    
    for user in users:
        if user in group.users:
            group.users.remove(user)
    
    db.commit()
    return {"message": f"Removed {len(users)} users from {data.group_name}"}

# === Group Role Management ===

@router.post("/groups/assign-roles")
async def assign_roles_to_group(
    data: GroupAssignRoles,
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Assign roles to a group."""
    group = db.query(Group).filter(Group.name == data.group_name).first()
    if not group:
        raise HTTPException(404, f"Group '{data.group_name}' not found")
    
    roles = db.query(Role).filter(Role.name.in_(data.role_names)).all()
    if len(roles) != len(data.role_names):
        found = {r.name for r in roles}
        missing = set(data.role_names) - found
        raise HTTPException(404, f"Roles not found: {', '.join(missing)}")
    
    group.roles = roles
    db.commit()
    
    return {"message": f"Assigned {len(roles)} roles to {data.group_name}"}

# === Dynamic Role Creation ===

class RoleCreateRequest(BaseModel):
    name: str
    description: Optional[str] = None
    role_type: str = 'global'
    app_id: Optional[int] = None
    permissions: List[str]
    ui_config: Optional[dict] = None

@router.post("/roles/create")
async def create_custom_role(
    role_data: RoleCreateRequest,
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Create a custom role with selected permissions."""
    existing = db.query(Role).filter(Role.name == role_data.name).first()
    if existing:
        raise HTTPException(400, f"Role '{role_data.name}' already exists")
    
    role = Role(
        name=role_data.name,
        description=role_data.description,
        role_type=role_data.role_type,
        app_id=role_data.app_id,
        permissions=role_data.permissions,
        ui_config=role_data.ui_config or {}
    )
    db.add(role)
    db.commit()
    db.refresh(role)
    
    return role.to_dict()
```

### Phase 4: Create Unified Access Control UI

Create `app/templates/access_control.html`:

```html
{% extends "base.html" %}

{% block title %}Access Control - Ansible UI{% endblock %}

{% block page_header %}
<div class="d-flex align-items-center justify-content-between">
    <div>
        <h4 class="mb-1">
            <i class="bi bi-shield-check me-2"></i>Access Control
        </h4>
        <p class="text-muted mb-0">Manage users, groups, and roles</p>
    </div>
</div>
{% endblock %}

{% block content %}
<div class="row">
    <div class="col-12">
        <!-- Tabs -->
        <ul class="nav nav-tabs mb-4" role="tablist">
            <li class="nav-item">
                <button class="nav-link active" data-bs-toggle="tab" data-bs-target="#users-tab">
                    <i class="bi bi-people me-1"></i>Users
                </button>
            </li>
            <li class="nav-item">
                <button class="nav-link" data-bs-toggle="tab" data-bs-target="#groups-tab">
                    <i class="bi bi-diagram-3 me-1"></i>Groups
                </button>
            </li>
            <li class="nav-item">
                <button class="nav-link" data-bs-toggle="tab" data-bs-target="#roles-tab">
                    <i class="bi bi-person-badge me-1"></i>Roles
                </button>
            </li>
        </ul>

        <div class="tab-content">
            <!-- Users Tab -->
            <div class="tab-pane fade show active" id="users-tab">
                <div class="d-flex justify-content-between mb-3">
                    <input type="search" class="form-control w-50" placeholder="Search users..." id="users-search">
                    <button class="btn btn-primary" onclick="showCreateUserModal()">
                        <i class="bi bi-plus-lg me-1"></i>Create User
                    </button>
                </div>
                
                <div class="card">
                    <div class="table-responsive">
                        <table class="table table-hover mb-0">
                            <thead>
                                <tr>
                                    <th>User</th>
                                    <th>Email</th>
                                    <th>Groups</th>
                                    <th>Roles</th>
                                    <th>Status</th>
                                    <th class="text-end">Actions</th>
                                </tr>
                            </thead>
                            <tbody id="users-table">
                                <tr><td colspan="6" class="text-center">Loading...</td></tr>
                            </tbody>
                        </table>
                    </div>
                </div>
            </div>

            <!-- Groups Tab -->
            <div class="tab-pane fade" id="groups-tab">
                <div class="d-flex justify-content-between mb-3">
                    <input type="search" class="form-control w-50" placeholder="Search groups..." id="groups-search">
                    <button class="btn btn-primary" onclick="showCreateGroupModal()">
                        <i class="bi bi-plus-lg me-1"></i>Create Group
                    </button>
                </div>
                
                <div class="card">
                    <div class="table-responsive">
                        <table class="table table-hover mb-0">
                            <thead>
                                <tr>
                                    <th>Group</th>
                                    <th>App</th>
                                    <th>Roles</th>
                                    <th>Users</th>
                                    <th>Status</th>
                                    <th class="text-end">Actions</th>
                                </tr>
                            </thead>
                            <tbody id="groups-table">
                                <tr><td colspan="6" class="text-center">Loading...</td></tr>
                            </tbody>
                        </table>
                    </div>
                </div>
            </div>

            <!-- Roles Tab -->
            <div class="tab-pane fade" id="roles-tab">
                <div class="d-flex justify-content-between mb-3">
                    <input type="search" class="form-control w-50" placeholder="Search roles..." id="roles-search">
                    <button class="btn btn-primary" onclick="showCreateRoleModal()">
                        <i class="bi bi-plus-lg me-1"></i>Create Role
                    </button>
                </div>
                
                <div class="row" id="roles-grid">
                    <div class="col-12 text-center">Loading...</div>
                </div>
            </div>
        </div>
    </div>
</div>

<!-- Modals and JavaScript omitted for brevity -->
{% endblock %}
```

### Phase 5: Update Navigation

In `app/main.py`, add route:

```python
@app.get("/access-control", response_class=HTMLResponse)
async def access_control_page(request: Request, user: str = Depends(get_current_user)):
    """Render the unified access control page."""
    return templates.TemplateResponse(
        "access_control.html",
        {
            "request": request,
            "user": user,
            "active_page": "access_control"
        }
    )
```

In `base.html` navigation, replace Users and RBAC with single item:

```html
<li class="nav-item">
    <a href="/access-control" class="nav-link {% if active_page == 'access_control' %}active{% endif %}" 
       data-tooltip="Access Control" onclick="closePanelsAndNavigate(event, '/access-control')">
        <i class="bi bi-shield-check"></i>
        <span class="nav-text">Access Control</span>
    </a>
</li>
```

## File Structure

```
AnsibleUI/
├── app/
│   ├── auth/
│   │   ├── models.py (✅ Updated with Group model)
│   │   └── rbac.py (⏳ Update permission checking)
│   ├── api/
│   │   ├── access_control.py (⏳ New - Group & Role management)
│   │   └── rbac_api.py (existing)
│   ├── templates/
│   │   ├── access_control.html (⏳ New - Unified UI)
│   │   ├── rbac.html (can be deprecated)
│   │   └── users.html (can be deprecated)
│   └── main.py (⏳ Add access_control route)
├── migrate_groups.py (✅ Created)
└── RBAC_IMPLEMENTATION.md (existing)
```

## Next Steps

1. **Run Migration**: `docker exec ansible-ui python /app/migrate_groups.py`
2. **Update rbac.py**: Add group inheritance to permission checking
3. **Create access_control.py**: Implement group management APIs
4. **Create access_control.html**: Build unified UI
5. **Update navigation**: Replace Users/RBAC with Access Control
6. **Test**: Create groups, assign roles, verify inheritance

## Benefits

- ✅ Unified interface for all access management
- ✅ Group-based role inheritance
- ✅ App-level group isolation
- ✅ Dynamic role creation
- ✅ Scalable permission model
- ✅ Enterprise IAM-like experience
