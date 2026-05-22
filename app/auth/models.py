"""
Database models and setup for user management.
"""

import json
from datetime import datetime
from typing import Optional, List
from sqlalchemy import create_engine, Column, Integer, String, Boolean, DateTime, ForeignKey, Table, JSON
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, relationship
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker as async_sessionmaker

Base = declarative_base()

# Association table for user-role many-to-many relationship
user_roles = Table(
    'user_roles',
    Base.metadata,
    Column('user_id', Integer, ForeignKey('users.id'), primary_key=True),
    Column('role_id', Integer, ForeignKey('roles.id'), primary_key=True)
)

# Association table for user-group many-to-many relationship
user_groups = Table(
    'user_groups',
    Base.metadata,
    Column('user_id', Integer, ForeignKey('users.id'), primary_key=True),
    Column('group_id', Integer, ForeignKey('groups.id'), primary_key=True)
)

# Association table for group-role many-to-many relationship
group_roles = Table(
    'group_roles',
    Base.metadata,
    Column('group_id', Integer, ForeignKey('groups.id'), primary_key=True),
    Column('role_id', Integer, ForeignKey('roles.id'), primary_key=True)
)

# Association table for playbook-app many-to-many relationship
playbook_apps = Table(
    'playbook_apps',
    Base.metadata,
    Column('playbook_name', String(255), primary_key=True),
    Column('app_id', Integer, ForeignKey('apps.id'), primary_key=True)
)

# Association table for playbook-tag many-to-many relationship
playbook_tags = Table(
    'playbook_tags',
    Base.metadata,
    Column('playbook_name', String(255), primary_key=True),
    Column('tag', String(100), primary_key=True)
)

# Preferred mapping table: one row per playbook per server, with app + tags
playbook_mappings = Table(
    'playbook_mappings',
    Base.metadata,
    Column('server_name', String(255), primary_key=True),
    Column('playbook_name', String(255), primary_key=True),
    Column('app_id', Integer, ForeignKey('apps.id'), nullable=False),
    Column('tags', JSON, default=list),
    Column('source', String(20), default='manual'),  # manual | schema
    Column('is_manual_override', Boolean, default=False),
    Column('created_at', DateTime, default=datetime.utcnow),
    Column('updated_at', DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
)


class App(Base):
    """Application/Project grouping for playbooks."""
    __tablename__ = 'apps'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), unique=True, nullable=False, index=True)
    display_name = Column(String(255), nullable=False)
    description = Column(String(500))
    icon = Column(String(100), default='bi-folder')  # Bootstrap icon class
    color = Column(String(20), default='primary')  # Bootstrap color
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = Column(String(100))
    
    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'display_name': self.display_name,
            'description': self.description,
            'icon': self.icon,
            'color': self.color,
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by
        }


class Group(Base):
    """User group for organizing users and inheriting roles."""
    __tablename__ = 'groups'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), unique=True, nullable=False, index=True)
    description = Column(String(500))
    app_id = Column(Integer, ForeignKey('apps.id'), nullable=True)  # Optional app restriction
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = Column(String(100))
    
    users = relationship('User', secondary=user_groups, back_populates='groups')
    roles = relationship('Role', secondary=group_roles, backref='groups')
    app = relationship('App', backref='groups', foreign_keys=[app_id])
    
    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'description': self.description,
            'app_id': self.app_id,
            'app_name': self.app.name if self.app else None,
            'is_active': self.is_active,
            'user_count': len(self.users) if self.users else 0,
            'users': [u.id for u in self.users] if self.users else [],
            'role_names': [r.name for r in self.roles] if self.roles else [],
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by
        }


class Role(Base):
    """Role model for RBAC (both global and app-scoped)."""
    __tablename__ = 'roles'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), unique=True, nullable=False, index=True)
    display_name = Column(String(100))  # User-friendly name
    role_type = Column(String(50), nullable=False, default='global')  # 'global' or 'app_scoped'
    app_id = Column(Integer, ForeignKey('apps.id'), nullable=True)  # For app-scoped roles
    description = Column(String(255))
    permissions = Column(JSON, default=list)  # List of permission strings
    ui_config = Column(JSON, default=dict)  # UI behavior config (hide_navbar, minimal_mode, etc.)
    created_at = Column(DateTime, default=datetime.utcnow)
    
    users = relationship('User', secondary=user_roles, back_populates='roles')
    app = relationship('App', backref='roles', foreign_keys=[app_id])
    
    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'display_name': self.display_name or self.name.replace('_', ' ').title(),
            'role_type': self.role_type,
            'app_id': self.app_id,
            'app_name': self.app.name if self.app else None,
            'description': self.description,
            'permissions': self.permissions or [],
            'ui_config': self.ui_config or {},
            'created_at': self.created_at.isoformat() if self.created_at else None
        }


class User(Base):
    """User model for authentication."""
    __tablename__ = 'users'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(100), unique=True, nullable=False, index=True)
    email = Column(String(255), unique=True, nullable=True)
    password_hash = Column(String(255), nullable=True)  # Null for SSO users
    
    # User info
    full_name = Column(String(255))
    is_active = Column(Boolean, default=True)
    is_admin = Column(Boolean, default=False)
    
    # Auth provider
    auth_provider = Column(String(50), default='local')  # 'local', 'keycloak'
    provider_user_id = Column(String(255))  # External user ID from SSO
    
    # Timestamps
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    last_login = Column(DateTime)
    
    # Relationships
    roles = relationship('Role', secondary=user_roles, back_populates='users')
    groups = relationship('Group', secondary=user_groups, back_populates='users')
    
    def to_dict(self, include_sensitive=False):
        data = {
            'id': self.id,
            'username': self.username,
            'email': self.email,
            'full_name': self.full_name,
            'is_active': self.is_active,
            'is_admin': self.is_admin,
            'auth_provider': self.auth_provider,
            'roles': [r.name for r in self.roles] if self.roles else [],
            'groups': [g.name for g in self.groups] if self.groups else [],
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'last_login': self.last_login.isoformat() if self.last_login else None
        }
        if include_sensitive:
            data['provider_user_id'] = self.provider_user_id
        return data


class AuditLog(Base):
    """Audit log for tracking user actions."""
    __tablename__ = 'audit_logs'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=True)
    target_user_id = Column(Integer, nullable=True)
    username = Column(String(100))
    action = Column(String(100), nullable=False)
    resource = Column(String(255))
    details = Column(JSON, default=dict)
    ip_address = Column(String(45))
    timestamp = Column(DateTime, default=datetime.utcnow)
    
    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'username': self.username,
            'action': self.action,
            'resource': self.resource,
            'details': self.details or {},
            'ip_address': self.ip_address,
            'timestamp': self.timestamp.isoformat() if self.timestamp else None
        }


class SavedConnection(Base):
    """Saved SSH/Ansible server connections."""
    __tablename__ = 'saved_connections'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False)
    description = Column(String(255), nullable=True)
    
    # Connection details
    host = Column(String(255), nullable=False)
    port = Column(Integer, default=22)
    username = Column(String(100), nullable=False)
    auth_type = Column(String(20), default='key')  # 'key' or 'password'
    key_path = Column(String(500), nullable=True)
    key_content = Column(String(5000), nullable=True)  # Encrypted in practice
    password = Column(String(500), nullable=True)  # Encrypted in practice
    proxy_id = Column(Integer, ForeignKey('saved_proxies.id'), nullable=True)
    use_jump_host = Column(Boolean, default=False)
    jump_host = Column(String(255), nullable=True)
    jump_port = Column(Integer, default=22)
    jump_user = Column(String(100), nullable=True)
    jump_auth_type = Column(String(20), default='key')  # 'key' or 'password'
    jump_key_path = Column(String(500), nullable=True)
    jump_key_content = Column(String(5000), nullable=True)
    jump_password = Column(String(500), nullable=True)
    
    # Remote paths
    base_path = Column(String(500), default='/opt/ansible')
    playbooks_dir = Column(String(255), default='playbooks')
    roles_dir = Column(String(255), default='roles')
    inventory_file = Column(String(255), default='inventory/inventory.ini')
    group_vars_file = Column(String(255), default='vars/group_vars.yml')
    
    # Metadata
    is_default = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = Column(String(100), nullable=True)
    proxy = relationship('SavedProxy', lazy='joined', foreign_keys=[proxy_id])
    
    def to_dict(self, include_sensitive=False):
        data = {
            'id': self.id,
            'name': self.name,
            'description': self.description,
            'host': self.host,
            'port': self.port,
            'username': self.username,
            'auth_type': self.auth_type,
            'key_path': self.key_path,
            'proxy_id': self.proxy_id,
            'use_jump_host': self.use_jump_host,
            'jump_host': self.jump_host,
            'jump_port': self.jump_port,
            'jump_user': self.jump_user,
            'jump_auth_type': self.jump_auth_type,
            'jump_key_path': self.jump_key_path,
            'base_path': self.base_path,
            'playbooks_dir': self.playbooks_dir,
            'roles_dir': self.roles_dir,
            'inventory_file': self.inventory_file,
            'group_vars_file': self.group_vars_file,
            'is_default': self.is_default,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by
        }
        if self.proxy is not None:
            data['proxy'] = self.proxy.to_dict(include_sensitive=include_sensitive)
        if include_sensitive:
            data['key_content'] = self.key_content
            data['password'] = self.password
            data['jump_key_content'] = self.jump_key_content
            data['jump_password'] = self.jump_password
        return data


class SavedProxy(Base):
    """Saved proxy/jump-host profiles."""
    __tablename__ = 'saved_proxies'

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False, unique=True)
    description = Column(String(255), nullable=True)
    host = Column(String(255), nullable=False)
    port = Column(Integer, default=22)
    username = Column(String(100), nullable=False)
    auth_type = Column(String(20), default='key')  # 'key' or 'password'
    key_path = Column(String(500), nullable=True)
    key_content = Column(String(5000), nullable=True)
    password = Column(String(500), nullable=True)
    is_default = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = Column(String(100), nullable=True)

    def to_dict(self, include_sensitive=False):
        data = {
            'id': self.id,
            'name': self.name,
            'description': self.description,
            'host': self.host,
            'port': self.port,
            'username': self.username,
            'auth_type': self.auth_type,
            'key_path': self.key_path,
            'is_default': self.is_default,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_by': self.created_by,
        }
        if include_sensitive:
            data['key_content'] = self.key_content
            data['password'] = self.password
        return data


# Database configuration
import os
from pathlib import Path

# Get database path from environment or use default
DB_DIR = Path(os.environ.get('DB_DIR', './data'))
DB_DIR.mkdir(parents=True, exist_ok=True)

DATABASE_PATH = DB_DIR / "ansible_ui.db"
DATABASE_URL = f"sqlite:///{DATABASE_PATH}"
ASYNC_DATABASE_URL = f"sqlite+aiosqlite:///{DATABASE_PATH}"

# Sync engine (for migrations and simple operations)
engine = create_engine(DATABASE_URL, echo=False)
SessionLocal = sessionmaker(bind=engine)

# Async engine
async_engine = create_async_engine(ASYNC_DATABASE_URL, echo=False)
AsyncSessionLocal = async_sessionmaker(
    async_engine, 
    class_=AsyncSession, 
    expire_on_commit=False
)


def init_db():
    """Initialize the database and create tables."""
    Base.metadata.create_all(bind=engine)

    # Lightweight migration for existing SQLite deployments.
    with engine.begin() as conn:
        columns = {
            row[1]
            for row in conn.exec_driver_sql("PRAGMA table_info(saved_connections)").fetchall()
        }
        if "use_jump_host" not in columns:
            conn.exec_driver_sql(
                "ALTER TABLE saved_connections ADD COLUMN use_jump_host BOOLEAN DEFAULT 0"
            )
        if "jump_host" not in columns:
            conn.exec_driver_sql(
                "ALTER TABLE saved_connections ADD COLUMN jump_host VARCHAR(255)"
            )
        if "jump_port" not in columns:
            conn.exec_driver_sql(
                "ALTER TABLE saved_connections ADD COLUMN jump_port INTEGER DEFAULT 22"
            )
        if "jump_user" not in columns:
            conn.exec_driver_sql(
                "ALTER TABLE saved_connections ADD COLUMN jump_user VARCHAR(100)"
            )
        if "proxy_id" not in columns:
            conn.exec_driver_sql(
                "ALTER TABLE saved_connections ADD COLUMN proxy_id INTEGER"
            )
        if "jump_auth_type" not in columns:
            conn.exec_driver_sql(
                "ALTER TABLE saved_connections ADD COLUMN jump_auth_type VARCHAR(20) DEFAULT 'key'"
            )
        if "jump_key_path" not in columns:
            conn.exec_driver_sql(
                "ALTER TABLE saved_connections ADD COLUMN jump_key_path VARCHAR(500)"
            )
        if "jump_key_content" not in columns:
            conn.exec_driver_sql(
                "ALTER TABLE saved_connections ADD COLUMN jump_key_content VARCHAR(5000)"
            )
        if "jump_password" not in columns:
            conn.exec_driver_sql(
                "ALTER TABLE saved_connections ADD COLUMN jump_password VARCHAR(500)"
            )
    
    # Create default app
    with SessionLocal() as session:
        default_app = session.query(App).filter_by(name='default').first()
        if not default_app:
            default_app = App(
                name='default',
                display_name='Default Application',
                description='Default application for uncategorized playbooks',
                icon='bi-folder',
                color='secondary',
                created_by='system'
            )
            session.add(default_app)
            session.commit()
        
        # Create global roles
        roles_to_create = [
            {
                'name': 'super_admin',
                'role_type': 'global',
                'description': 'Full access to all features and apps',
                'permissions': ['*'],
                'ui_config': {'show_navbar': True, 'minimal_mode': False}
            },
            {
                'name': 'viewer',
                'role_type': 'global',
                'description': 'Read-only access to all content',
                'permissions': [
                    'playbooks:read', 'inventory:read', 'history:read',
                    'logs:read', 'roles:read', 'apps:read'
                ],
                'ui_config': {'show_navbar': True, 'minimal_mode': False, 'disable_actions': True}
            },
            {
                'name': 'operator',
                'role_type': 'global',
                'description': 'Can run playbooks, limited access',
                'permissions': [
                    'playbooks:read', 'playbooks:execute',
                    'inventory:read', 'history:read', 'logs:read'
                ],
                'ui_config': {'show_navbar': True, 'minimal_mode': False}
            },
            {
                'name': 'playbook_runner',
                'role_type': 'global',
                'description': 'Minimal UI - only playbook list and execution',
                'permissions': ['playbooks:read', 'playbooks:execute', 'logs:read'],
                'ui_config': {'show_navbar': False, 'minimal_mode': True}
            },
            {
                'name': 'admin',
                'role_type': 'global',
                'description': 'Administrator with full access (legacy)',
                'permissions': ['*'],
                'ui_config': {'show_navbar': True, 'minimal_mode': False}
            },
            {
                'name': 'user',
                'role_type': 'global',
                'description': 'Standard user with limited access (legacy)',
                'permissions': ['playbooks:read', 'playbooks:execute', 'inventory:read'],
                'ui_config': {'show_navbar': True, 'minimal_mode': False}
            }
        ]
        
        for role_data in roles_to_create:
            existing_role = session.query(Role).filter_by(name=role_data['name']).first()
            if not existing_role:
                role = Role(**role_data)
                session.add(role)
        
        session.commit()


def get_db():
    """Get database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


async def get_async_db():
    """Get async database session."""
    async with AsyncSessionLocal() as session:
        yield session


from contextlib import asynccontextmanager

@asynccontextmanager
async def get_async_session():
    """Async context manager for database sessions."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
