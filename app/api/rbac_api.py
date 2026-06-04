"""
API endpoints for Role-Based Access Control (RBAC) management.

Provides endpoints for managing apps, roles, and user role assignments.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from typing import List, Optional
from pydantic import BaseModel
from datetime import datetime

from ..auth.models import User, Role, App, AuditLog, SessionLocal, playbook_apps, playbook_tags, playbook_mappings, get_db
from ..auth.rbac import (
    Permissions, require_permission, get_user_permissions,
    get_user_apps, get_user_ui_config, create_app_role, ROLE_TEMPLATES
)
from ..auth.utils import get_current_user
from ..core.playbook_mapping_sync import get_current_server_name
import logging

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/rbac", tags=["RBAC"])


def _normalize_tags(tags: List[str]) -> List[str]:
    normalized: List[str] = []
    for raw in tags:
        tag = str(raw).strip()
        if tag:
            normalized.append(tag)
    return sorted(set(normalized))


# ===== Pydantic Models =====

class AppCreate(BaseModel):
    name: str
    display_name: str
    description: Optional[str] = None
    icon: str = 'bi-folder'
    color: str = 'primary'


class AppUpdate(BaseModel):
    display_name: Optional[str] = None
    description: Optional[str] = None
    icon: Optional[str] = None
    color: Optional[str] = None
    is_active: Optional[bool] = None


class RoleAssignment(BaseModel):
    username: str
    role_names: List[str]


class PlaybookAppAssignment(BaseModel):
    playbook_names: List[str]
    app_name: str


class PlaybookTagsUpdate(BaseModel):
    tags: List[str]


class UserPermissionsResponse(BaseModel):
    username: str
    permissions: List[str]
    apps: List[str]
    ui_config: dict
    roles: List[str]


# ===== App Management Endpoints =====

@router.get("/apps")
async def list_apps(
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """List all active apps with global playbook assignments."""
    from sqlalchemy import select
    server_name = get_current_server_name()

    # Applications and playbook-to-app mappings are global UI metadata,
    # so every authenticated user should see the same catalog.
    apps = db.query(App).filter(App.is_active == True).all()

    app_ids = [app.id for app in apps]
    assignments_by_app_id = {app_id: [] for app_id in app_ids}

    if app_ids:
        stmt = select(playbook_mappings.c.app_id, playbook_mappings.c.playbook_name).where(
            playbook_mappings.c.server_name == server_name,
            playbook_mappings.c.app_id.in_(app_ids)
        )
        for app_id, playbook_name in db.execute(stmt).all():
            assignments_by_app_id.setdefault(app_id, []).append(playbook_name)

    enriched_apps = []
    for app in apps:
        app_dict = app.to_dict()
        playbook_names = assignments_by_app_id.get(app.id, [])
        app_dict['playbooks'] = playbook_names
        app_dict['playbook_count'] = len(playbook_names)
        enriched_apps.append(app_dict)

    return {"apps": enriched_apps}


@router.post("/apps")
async def create_app(
    app_data: AppCreate,
    db: Session = Depends(get_db),
    username: str = Depends(get_current_user)
):
    """Create a new app."""
    # Check if app name already exists
    existing = db.query(App).filter(App.name == app_data.name).first()
    if existing:
        if not existing.is_active:
            raise HTTPException(
                status_code=409,
                detail=f"App '{app_data.name}' already exists in Recycle Bin. Restore it from Settings > Recycle Bin or reactivate it."
            )
        raise HTTPException(status_code=400, detail=f"App '{app_data.name}' already exists")
    
    app = App(
        name=app_data.name,
        display_name=app_data.display_name,
        description=app_data.description,
        icon=app_data.icon,
        color=app_data.color,
        created_by=username
    )
    
    db.add(app)
    db.commit()
    db.refresh(app)
    
    # Create default app roles
    try:
        create_app_role(app.id, 'app_admin', db)
        create_app_role(app.id, 'app_runner', db)
    except Exception as e:
        logger.error(f"Failed to create default roles for app {app.name}: {e}")
    
    # Log action
    user = db.query(User).filter(User.username == username).first()
    if user:
        audit = AuditLog(
            user_id=user.id,
            username=username,
            action='app_created',
            resource=f"app:{app.name}",
            details={'app_id': app.id, 'app_name': app.name}
        )
        db.add(audit)
        db.commit()
    
    return app.to_dict()


@router.get("/apps/deleted")
async def list_deleted_apps(
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """List soft-deleted apps for the recycle bin."""
    apps = (
        db.query(App)
        .filter(App.is_active == False)
        .order_by(App.updated_at.desc(), App.name.asc())
        .all()
    )
    return [app.name for app in apps]


@router.get("/apps/{app_name}")
async def get_app(
    app_name: str,
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get app details."""
    app = db.query(App).filter(App.name == app_name).first()
    if not app:
        raise HTTPException(status_code=404, detail=f"App '{app_name}' not found")
    
    # Check access
    user_apps = get_user_apps(username, db)
    permissions = get_user_permissions(username, db)
    
    if Permissions.ALL not in permissions and app_name not in user_apps:
        raise HTTPException(status_code=403, detail=f"Access denied to app '{app_name}'")
    
    # Get playbooks assigned to this app
    from sqlalchemy import select
    server_name = get_current_server_name()
    stmt = select(playbook_mappings.c.playbook_name).where(
        playbook_mappings.c.server_name == server_name,
        playbook_mappings.c.app_id == app.id
    )
    result = db.execute(stmt)
    playbooks = [row[0] for row in result]
    
    app_dict = app.to_dict()
    app_dict['playbooks'] = playbooks
    app_dict['playbook_count'] = len(playbooks)
    
    return app_dict


@router.put("/apps/{app_name}")
async def update_app(
    app_name: str,
    app_data: AppUpdate,
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Update app details."""
    app = db.query(App).filter(App.name == app_name).first()
    if not app:
        raise HTTPException(status_code=404, detail=f"App '{app_name}' not found")
    
    # Update fields
    if app_data.display_name is not None:
        app.display_name = app_data.display_name
    if app_data.description is not None:
        app.description = app_data.description
    if app_data.icon is not None:
        app.icon = app_data.icon
    if app_data.color is not None:
        app.color = app_data.color
    if app_data.is_active is not None:
        app.is_active = app_data.is_active
    
    app.updated_at = datetime.utcnow()
    
    db.commit()
    db.refresh(app)
    
    # Log action
    audit = AuditLog(
        user_id=db.query(User).filter(User.username == username).first().id,
        username=username,
        action='app_updated',
        resource=f"app:{app.name}",
        details={'app_id': app.id, 'changes': app_data.dict(exclude_unset=True)}
    )
    db.add(audit)
    db.commit()
    
    return app.to_dict()


@router.delete("/apps/{app_name}")
async def delete_app(
    app_name: str,
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Delete an app (soft delete by marking as inactive)."""
    app = db.query(App).filter(App.name == app_name).first()
    if not app:
        raise HTTPException(status_code=404, detail=f"App '{app_name}' not found")
    
    if app.name == 'default':
        raise HTTPException(status_code=400, detail="Cannot delete default app")
    
    app.is_active = False
    app.updated_at = datetime.utcnow()
    
    db.commit()
    
    # Log action
    audit = AuditLog(
        user_id=db.query(User).filter(User.username == username).first().id,
        username=username,
        action='app_deleted',
        resource=f"app:{app.name}",
        details={'app_id': app.id}
    )
    db.add(audit)
    db.commit()
    
    return {"message": f"App '{app_name}' deactivated"}


@router.post("/apps/{app_name}/restore")
async def restore_app(
    app_name: str,
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Restore a soft-deleted app from the recycle bin."""
    app = db.query(App).filter(App.name == app_name).first()
    if not app:
        raise HTTPException(status_code=404, detail=f"App '{app_name}' not found")

    if app.is_active:
        raise HTTPException(status_code=400, detail=f"App '{app_name}' is already active")

    app.is_active = True
    app.updated_at = datetime.utcnow()
    db.commit()

    user = db.query(User).filter(User.username == username).first()
    audit = AuditLog(
        user_id=user.id if user else None,
        username=username,
        action='app_restored',
        resource=f"app:{app.name}",
        details={'app_id': app.id}
    )
    db.add(audit)
    db.commit()

    return {"message": f"App '{app_name}' restored"}


# ===== Role Management Endpoints =====

@router.get("/roles")
async def list_roles(
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """List all roles."""
    roles = db.query(Role).all()
    return [role.to_dict() for role in roles]


@router.get("/roles/templates")
async def get_role_templates(
    username: str = Depends(get_current_user)
):
    """Get available role templates."""
    return ROLE_TEMPLATES


@router.post("/roles/app/{app_name}/create")
async def create_app_roles(
    app_name: str,
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Create app-scoped roles for an app."""
    app = db.query(App).filter(App.name == app_name).first()
    if not app:
        raise HTTPException(status_code=404, detail=f"App '{app_name}' not found")
    
    created_roles = []
    for role_type in ['app_admin', 'app_runner']:
        try:
            role = create_app_role(app.id, role_type, db)
            created_roles.append(role.to_dict())
        except Exception as e:
            logger.error(f"Failed to create {role_type} for {app_name}: {e}")
    
    # Log action
    audit = AuditLog(
        user_id=db.query(User).filter(User.username == username).first().id,
        username=username,
        action='app_roles_created',
        resource=f"app:{app.name}",
        details={'app_id': app.id, 'roles': [r['name'] for r in created_roles]}
    )
    db.add(audit)
    db.commit()
    
    return created_roles


# ===== User Role Assignment Endpoints =====

@router.post("/users/assign-roles")
async def assign_roles_to_user(
    assignment: RoleAssignment,
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    request: Request = None
):
    """Assign roles to a user."""
    user = db.query(User).filter(User.username == assignment.username).first()
    if not user:
        raise HTTPException(status_code=404, detail=f"User '{assignment.username}' not found")
    
    # Get roles
    roles = db.query(Role).filter(Role.name.in_(assignment.role_names)).all()
    if len(roles) != len(assignment.role_names):
        found_names = {r.name for r in roles}
        missing = set(assignment.role_names) - found_names
        raise HTTPException(status_code=404, detail=f"Roles not found: {', '.join(missing)}")
    
    # Clear existing roles and assign new ones
    user.roles = roles
    db.commit()
    
    # Log action
    audit = AuditLog(
        user_id=db.query(User).filter(User.username == username).first().id,
        username=username,
        action='roles_assigned',
        target_user_id=user.id,
        resource=f"user:{user.username}",
        details={'roles': assignment.role_names},
        ip_address=request.client.host if request else None
    )
    db.add(audit)
    db.commit()
    
    return {
        "message": f"Roles assigned to {assignment.username}",
        "roles": [r.name for r in user.roles]
    }


@router.get("/users/{username}/permissions", response_model=UserPermissionsResponse)
async def get_user_permissions_endpoint(
    username: str,
    current_user: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get user's permissions, apps, and UI config."""
    user = db.query(User).filter(User.username == username).first()
    if not user:
        raise HTTPException(status_code=404, detail=f"User '{username}' not found")
    
    permissions = list(get_user_permissions(username, db))
    apps = list(get_user_apps(username, db))
    ui_config = get_user_ui_config(username, db)
    roles = [r.name for r in user.roles]
    
    return {
        "username": username,
        "permissions": permissions,
        "apps": apps,
        "ui_config": ui_config,
        "roles": roles
    }


# ===== Playbook-App Assignment Endpoints =====

@router.post("/playbooks/assign-app")
async def assign_playbooks_to_app(
    assignment: PlaybookAppAssignment,
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Assign playbooks to an app."""
    from sqlalchemy import delete, insert, select, update

    app = db.query(App).filter(App.name == assignment.app_name).first()
    if not app:
        raise HTTPException(status_code=404, detail=f"App '{assignment.app_name}' not found")

    server_name = get_current_server_name()

    # Backward compatibility: keep legacy global assignment table updated.
    stmt = delete(playbook_apps).where(playbook_apps.c.playbook_name.in_(assignment.playbook_names))
    db.execute(stmt)

    # Add new assignments (legacy + server-scoped mapping table)
    for playbook_name in assignment.playbook_names:
        db.execute(insert(playbook_apps).values(playbook_name=playbook_name, app_id=app.id))

        # Preserve existing tags if mapping already exists.
        existing = db.execute(
            select(playbook_mappings.c.tags).where(
                playbook_mappings.c.server_name == server_name,
                playbook_mappings.c.playbook_name == playbook_name,
            )
        ).first()
        preserved_tags = existing[0] if existing and isinstance(existing[0], list) else []

        if existing:
            db.execute(
                update(playbook_mappings)
                .where(
                    playbook_mappings.c.server_name == server_name,
                    playbook_mappings.c.playbook_name == playbook_name,
                )
                .values(
                    app_id=app.id,
                    tags=preserved_tags,
                    source='manual',
                    is_manual_override=True,
                    updated_at=datetime.utcnow(),
                )
            )
        else:
            db.execute(
                insert(playbook_mappings).values(
                    server_name=server_name,
                    playbook_name=playbook_name,
                    app_id=app.id,
                    tags=[],
                    source='manual',
                    is_manual_override=True,
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow(),
                )
            )
    
    db.commit()
    
    # Log action (user may only exist in memory/user_store, not in DB)
    try:
        user_obj = db.query(User).filter(User.username == username).first()
        if user_obj:
            audit = AuditLog(
                user_id=user_obj.id,
                username=username,
                action='playbooks_assigned_to_app',
                resource=f"app:{app.name}",
                details={'app_id': app.id, 'playbook_count': len(assignment.playbook_names)}
            )
            db.add(audit)
            db.commit()
    except Exception:
        pass  # Audit failure must not roll back the assignment

    return {
        "message": f"{len(assignment.playbook_names)} playbooks assigned to {assignment.app_name}",
        "app": assignment.app_name,
        "playbooks": assignment.playbook_names,
        "server_name": server_name,
    }


@router.get("/playbooks/{playbook_name}/app")
async def get_playbook_app(
    playbook_name: str,
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get the app assigned to a playbook."""
    from sqlalchemy import select

    server_name = get_current_server_name()
    stmt = select(playbook_mappings.c.app_id).where(
        playbook_mappings.c.server_name == server_name,
        playbook_mappings.c.playbook_name == playbook_name
    )
    result = db.execute(stmt).first()

    # Backward compatibility fallback for pre-migration rows
    if not result:
        legacy_stmt = select(playbook_apps.c.app_id).where(playbook_apps.c.playbook_name == playbook_name)
        result = db.execute(legacy_stmt).first()

    if not result:
        # Return default app
        default_app = db.query(App).filter(App.name == 'default').first()
        return default_app.to_dict() if default_app else None
    
    app = db.query(App).filter(App.id == result[0]).first()
    return app.to_dict() if app else None


@router.get("/playbooks/tags-map")
async def get_playbook_tags_map(
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get custom tag mapping for all playbooks."""
    from sqlalchemy import select
    server_name = get_current_server_name()

    rows = db.execute(
        select(playbook_mappings.c.playbook_name, playbook_mappings.c.tags).where(
            playbook_mappings.c.server_name == server_name
        )
    ).all()

    tag_map = {}
    for playbook_name, tags in rows:
        if isinstance(tags, list):
            tag_map[playbook_name] = sorted(set(str(t).strip() for t in tags if str(t).strip()))

    # Legacy fallback for unmigrated rows
    if not tag_map:
        legacy_rows = db.execute(select(playbook_tags.c.playbook_name, playbook_tags.c.tag)).all()
        for playbook_name, tag in legacy_rows:
            tag_map.setdefault(playbook_name, []).append(tag)

    return {"tags": tag_map}


@router.get("/playbooks/{playbook_name}/classification")
async def get_playbook_classification(
    playbook_name: str,
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get app assignment and custom tags for one playbook."""
    from sqlalchemy import select

    server_name = get_current_server_name()
    mapping_row = db.execute(
        select(playbook_mappings.c.app_id, playbook_mappings.c.tags).where(
            playbook_mappings.c.server_name == server_name,
            playbook_mappings.c.playbook_name == playbook_name
        )
    ).first()

    app_row = None
    tags = []
    if mapping_row:
        app_row = (mapping_row[0],)
        if isinstance(mapping_row[1], list):
            tags = sorted(set(str(t).strip() for t in mapping_row[1] if str(t).strip()))
    else:
        # Legacy fallback
        app_stmt = select(playbook_apps.c.app_id).where(playbook_apps.c.playbook_name == playbook_name)
        app_row = db.execute(app_stmt).first()
        tags_stmt = select(playbook_tags.c.tag).where(playbook_tags.c.playbook_name == playbook_name)
        tag_rows = db.execute(tags_stmt).all()
        tags = sorted({row[0] for row in tag_rows if row[0]})

    app_obj = None
    if app_row:
        app_obj = db.query(App).filter(App.id == app_row[0]).first()
    if app_obj is None:
        app_obj = db.query(App).filter(App.name == 'default').first()

    return {
        "playbook_name": playbook_name,
        "server_name": server_name,
        "app": app_obj.to_dict() if app_obj else None,
        "tags": tags
    }


@router.put("/playbooks/{playbook_name}/tags")
async def update_playbook_tags(
    playbook_name: str,
    payload: PlaybookTagsUpdate,
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Replace custom tags for a playbook."""
    from sqlalchemy import delete, insert, select, update

    normalized = _normalize_tags(payload.tags)
    server_name = get_current_server_name()

    mapping_row = db.execute(
        select(playbook_mappings.c.app_id).where(
            playbook_mappings.c.server_name == server_name,
            playbook_mappings.c.playbook_name == playbook_name
        )
    ).first()

    if mapping_row:
        db.execute(
            update(playbook_mappings)
            .where(
                playbook_mappings.c.server_name == server_name,
                playbook_mappings.c.playbook_name == playbook_name
            )
            .values(
                tags=normalized,
                source='manual',
                is_manual_override=True,
                updated_at=datetime.utcnow(),
            )
        )
    else:
        default_app = db.query(App).filter(App.name == 'default').first()
        default_app_id = default_app.id if default_app else None
        if default_app_id is not None:
            db.execute(
                insert(playbook_mappings).values(
                    server_name=server_name,
                    playbook_name=playbook_name,
                    app_id=default_app_id,
                    tags=normalized,
                    source='manual',
                    is_manual_override=True,
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow(),
                )
            )

    # Backward compatibility: keep legacy tag rows updated.
    db.execute(delete(playbook_tags).where(playbook_tags.c.playbook_name == playbook_name))
    for tag in normalized:
        db.execute(insert(playbook_tags).values(playbook_name=playbook_name, tag=tag))
    db.commit()

    return {
        "message": f"Updated tags for {playbook_name}",
        "playbook_name": playbook_name,
        "server_name": server_name,
        "tags": normalized
    }


# ===== Current User Info Endpoint =====

@router.get("/me")
async def get_current_user_permissions(
    username: str = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get current user's permissions and RBAC info."""
    user = db.query(User).filter(User.username == username).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    return {
        "username": username,
        "permissions": list(get_user_permissions(username, db)),
        "apps": list(get_user_apps(username, db)),
        "ui_config": get_user_ui_config(username, db),
        "roles": [r.name for r in user.roles],
        "is_admin": user.is_admin
    }
