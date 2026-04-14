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


class Role(Base):
    """Role model for RBAC."""
    __tablename__ = 'roles'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(50), unique=True, nullable=False)
    description = Column(String(255))
    permissions = Column(JSON, default=list)  # List of permission strings
    created_at = Column(DateTime, default=datetime.utcnow)
    
    users = relationship('User', secondary=user_roles, back_populates='roles')
    
    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'description': self.description,
            'permissions': self.permissions or [],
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
    
    # Create default roles
    with SessionLocal() as session:
        # Check if roles exist
        admin_role = session.query(Role).filter_by(name='admin').first()
        if not admin_role:
            admin_role = Role(
                name='admin',
                description='Administrator with full access',
                permissions=['*']
            )
            session.add(admin_role)
        
        user_role = session.query(Role).filter_by(name='user').first()
        if not user_role:
            user_role = Role(
                name='user',
                description='Standard user with limited access',
                permissions=['playbooks:read', 'playbooks:execute', 'inventory:read']
            )
            session.add(user_role)
        
        viewer_role = session.query(Role).filter_by(name='viewer').first()
        if not viewer_role:
            viewer_role = Role(
                name='viewer',
                description='Read-only access',
                permissions=['playbooks:read', 'inventory:read', 'history:read']
            )
            session.add(viewer_role)
        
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
