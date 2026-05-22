"""
Role-Based Access Control (RBAC) system for Ansible UI.

Provides permission checking, role management, and app-scoped access control.
"""

from typing import List, Optional, Set
from functools import wraps
from fastapi import HTTPException, Depends, Request
from sqlalchemy.orm import Session
from .models import User, Role, App, SessionLocal
from .utils import get_current_user
from ..config import get_settings
import logging

logger = logging.getLogger(__name__)


# ===== Permission Constants =====

class Permissions:
    """Centralized permission definitions."""
    
    # Playbooks
    PLAYBOOKS_READ = 'playbooks:read'
    PLAYBOOKS_EXECUTE = 'playbooks:execute'
    PLAYBOOKS_CREATE = 'playbooks:create'
    PLAYBOOKS_EDIT = 'playbooks:edit'
    PLAYBOOKS_DELETE = 'playbooks:delete'
    
    # Inventory
    INVENTORY_READ = 'inventory:read'
    INVENTORY_EDIT = 'inventory:edit'
    
    # Vault
    VAULT_READ = 'vault:read'
    VAULT_EDIT = 'vault:edit'
    
    # Users
    USERS_READ = 'users:read'
    USERS_CREATE = 'users:create'
    USERS_EDIT = 'users:edit'
    USERS_DELETE = 'users:delete'
    
    # Roles
    ROLES_READ = 'roles:read'
    ROLES_MANAGE = 'roles:manage'
    
    # Apps
    APPS_READ = 'apps:read'
    APPS_MANAGE = 'apps:manage'
    
    # Settings
    SETTINGS_READ = 'settings:read'
    SETTINGS_EDIT = 'settings:edit'
    
    # Approvals
    APPROVALS_READ = 'approvals:read'
    APPROVALS_MANAGE = 'approvals:manage'
    
    # History
    HISTORY_READ = 'history:read'
    
    # Logs
    LOGS_READ = 'logs:read'
    
    # Wildcard
    ALL = '*'


# ===== Permission Checking Functions =====

def get_user_permissions(username: str, db: Session = None) -> Set[str]:
    """Get all permissions for a user from their assigned roles and group roles."""
    settings = get_settings()
    
    # Legacy admin user from settings has ALL permissions
    if username == settings.admin_username:
        return {Permissions.ALL}
    
    if db is None:
        db = SessionLocal()
        close_db = True
    else:
        close_db = False
    
    try:
        user = db.query(User).filter(User.username == username).first()
        if not user:
            return set()
        
        # DB admin check
        if user.is_admin:
            return {Permissions.ALL}
        
        # Collect permissions from direct role assignments
        permissions = set()
        for role in user.roles:
            if role.permissions:
                permissions.update(role.permissions)
        
        # Collect permissions from group roles (inheritance)
        for group in user.groups:
            if group.is_active:  # Only inherit from active groups
                for role in group.roles:
                    if role.permissions:
                        permissions.update(role.permissions)
        
        return permissions
    finally:
        if close_db:
            db.close()


def get_user_apps(username: str, db: Session = None) -> Set[str]:
    """Get all apps the user has access to (based on app-scoped roles)."""
    settings = get_settings()
    
    # Legacy admin user from settings has access to all apps
    if username == settings.admin_username:
        if db is None:
            db = SessionLocal()
            close_db = True
        else:
            close_db = False
        try:
            all_apps = db.query(App).filter(App.is_active == True).all()
            return {app.name for app in all_apps}
        finally:
            if close_db:
                db.close()
    
    if db is None:
        db = SessionLocal()
        close_db = True
    else:
        close_db = False
    
    try:
        user = db.query(User).filter(User.username == username).first()
        if not user:
            return set()
        
        # Super admin or legacy admin has access to all apps
        permissions = get_user_permissions(username, db)
        if Permissions.ALL in permissions or user.is_admin:
            all_apps = db.query(App).filter(App.is_active == True).all()
            return {app.name for app in all_apps}
        
        # Collect apps from app-scoped roles
        apps = set()
        for role in user.roles:
            if role.role_type == 'app_scoped' and role.app:
                apps.add(role.app.name)
            elif role.role_type == 'global':
                # Global roles (except runner roles) have access to all apps
                if role.name not in ['playbook_runner']:
                    all_apps = db.query(App).filter(App.is_active == True).all()
                    return {app.name for app in all_apps}
        
        return apps
    finally:
        if close_db:
            db.close()


def get_user_ui_config(username: str, db: Session = None) -> dict:
    """Get UI configuration for user based on their roles."""
    if db is None:
        db = SessionLocal()
        close_db = True
    else:
        close_db = False
    
    try:
        user = db.query(User).filter(User.username == username).first()
        if not user:
            return {'show_navbar': True, 'minimal_mode': False}
        
        # Default config
        config = {
            'show_navbar': True,
            'minimal_mode': False,
            'disable_actions': False
        }
        
        # Merge configs from all roles (most restrictive wins)
        for role in user.roles:
            if role.ui_config:
                # Hide navbar if any role says so
                if not role.ui_config.get('show_navbar', True):
                    config['show_navbar'] = False
                # Enable minimal mode if any role says so
                if role.ui_config.get('minimal_mode', False):
                    config['minimal_mode'] = True
                # Disable actions if any role says so
                if role.ui_config.get('disable_actions', False):
                    config['disable_actions'] = True
        
        return config
    finally:
        if close_db:
            db.close()


def has_permission(username: str, permission: str, db: Session = None) -> bool:
    """Check if user has a specific permission."""
    permissions = get_user_permissions(username, db)
    
    # Wildcard permission grants everything
    if Permissions.ALL in permissions:
        return True
    
    # Check exact permission
    if permission in permissions:
        return True
    
    # Check wildcard for permission category (e.g., 'playbooks:*')
    category = permission.split(':')[0] if ':' in permission else None
    if category and f"{category}:*" in permissions:
        return True
    
    return False


def has_app_access(username: str, app_name: str, db: Session = None) -> bool:
    """Check if user has access to a specific app."""
    user_apps = get_user_apps(username, db)
    return app_name in user_apps


def log_permission_denial(username: str, permission: str, resource: str = None, request: Request = None):
    """Log unauthorized access attempts."""
    from .models import AuditLog
    
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        
        audit = AuditLog(
            user_id=user.id if user else None,
            username=username,
            action='permission_denied',
            resource=resource or permission,
            details={
                'permission': permission,
                'reason': 'insufficient_permissions'
            },
            ip_address=request.client.host if request else None
        )
        db.add(audit)
        db.commit()
        
        logger.warning(f"Permission denied: {username} tried to access {permission} on {resource}")
    except Exception as e:
        logger.error(f"Failed to log permission denial: {e}")
    finally:
        db.close()


# ===== Dependency Functions for FastAPI =====

def require_permission(permission: str):
    """
    FastAPI dependency to require a specific permission.
    
    Usage:
        @router.get("/endpoint", dependencies=[Depends(require_permission(Permissions.PLAYBOOKS_READ))])
    """
    def permission_checker(
        username: str = Depends(get_current_user),
        request: Request = None,
        db: Session = Depends(SessionLocal)
    ):
        if not has_permission(username, permission, db):
            log_permission_denial(username, permission, request=request)
            raise HTTPException(
                status_code=403,
                detail=f"Permission denied: {permission} required"
            )
        return username
    
    return permission_checker


def require_any_permission(permissions: List[str]):
    """
    FastAPI dependency to require at least one of the specified permissions.
    """
    def permission_checker(
        username: str = Depends(get_current_user),
        request: Request = None,
        db: Session = Depends(SessionLocal)
    ):
        for perm in permissions:
            if has_permission(username, perm, db):
                return username
        
        log_permission_denial(username, ', '.join(permissions), request=request)
        raise HTTPException(
            status_code=403,
            detail=f"Permission denied: one of [{', '.join(permissions)}] required"
        )
    
    return permission_checker


def require_app_access(app_name: str = None):
    """
    FastAPI dependency to require access to a specific app.
    
    If app_name is None, it will be extracted from the request path parameter.
    """
    def app_access_checker(
        username: str = Depends(get_current_user),
        request: Request = None,
        db: Session = Depends(SessionLocal)
    ):
        # Extract app name from path if not provided
        target_app = app_name
        if not target_app and request:
            # Try to extract from path parameters
            path_params = request.path_params
            target_app = path_params.get('app_name') or path_params.get('app')
        
        if target_app and not has_app_access(username, target_app, db):
            log_permission_denial(username, 'app_access', target_app, request)
            raise HTTPException(
                status_code=403,
                detail=f"Access denied to app: {target_app}"
            )
        
        return username
    
    return app_access_checker


def get_db_session():
    """Get database session for dependency injection."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ===== Role Templates =====

ROLE_TEMPLATES = {
    'super_admin': {
        'permissions': [Permissions.ALL],
        'ui_config': {'show_navbar': True, 'minimal_mode': False}
    },
    'viewer': {
        'permissions': [
            Permissions.PLAYBOOKS_READ,
            Permissions.INVENTORY_READ,
            Permissions.HISTORY_READ,
            Permissions.LOGS_READ,
            Permissions.ROLES_READ,
            Permissions.APPS_READ
        ],
        'ui_config': {'show_navbar': True, 'minimal_mode': False, 'disable_actions': True}
    },
    'operator': {
        'permissions': [
            Permissions.PLAYBOOKS_READ,
            Permissions.PLAYBOOKS_EXECUTE,
            Permissions.INVENTORY_READ,
            Permissions.HISTORY_READ,
            Permissions.LOGS_READ
        ],
        'ui_config': {'show_navbar': True, 'minimal_mode': False}
    },
    'playbook_runner': {
        'permissions': [
            Permissions.PLAYBOOKS_READ,
            Permissions.PLAYBOOKS_EXECUTE,
            Permissions.LOGS_READ
        ],
        'ui_config': {'show_navbar': False, 'minimal_mode': True}
    },
    'app_admin': {
        'permissions': [
            Permissions.PLAYBOOKS_READ,
            Permissions.PLAYBOOKS_EXECUTE,
            Permissions.PLAYBOOKS_EDIT,
            Permissions.PLAYBOOKS_CREATE,
            Permissions.INVENTORY_READ,
            Permissions.HISTORY_READ,
            Permissions.LOGS_READ
        ],
        'ui_config': {'show_navbar': True, 'minimal_mode': False}
    },
    'app_runner': {
        'permissions': [
            Permissions.PLAYBOOKS_READ,
            Permissions.PLAYBOOKS_EXECUTE,
            Permissions.LOGS_READ
        ],
        'ui_config': {'show_navbar': False, 'minimal_mode': True}
    }
}


def create_app_role(app_id: int, role_type: str, db: Session) -> Role:
    """
    Create an app-scoped role.
    
    Args:
        app_id: The app ID
        role_type: Either 'app_admin' or 'app_runner'
        db: Database session
    
    Returns:
        Created Role instance
    """
    app = db.query(App).filter(App.id == app_id).first()
    if not app:
        raise ValueError(f"App with ID {app_id} not found")
    
    if role_type not in ['app_admin', 'app_runner']:
        raise ValueError(f"Invalid app role type: {role_type}. Must be 'app_admin' or 'app_runner'")
    
    template = ROLE_TEMPLATES[role_type]
    role_name = f"{role_type}:{app.name}"
    
    # Check if role already exists
    existing_role = db.query(Role).filter(Role.name == role_name).first()
    if existing_role:
        return existing_role
    
    role = Role(
        name=role_name,
        role_type='app_scoped',
        app_id=app_id,
        description=f"{role_type.replace('_', ' ').title()} for {app.display_name}",
        permissions=template['permissions'],
        ui_config=template['ui_config']
    )
    
    db.add(role)
    db.commit()
    db.refresh(role)
    
    return role
