"""
Database migration script for RBAC system.

This script updates the existing database to support the new RBAC features.
"""

import sqlite3
import json
from pathlib import Path
import os

# Get database path
DB_DIR = Path(os.environ.get('DB_DIR', './data'))
DATABASE_PATH = DB_DIR / "ansible_ui.db"

def migrate_database():
    """Apply RBAC migrations to existing database."""
    print(f"Migrating database: {DATABASE_PATH}")
    
    if not DATABASE_PATH.exists():
        print("Database doesn't exist yet - will be created with new schema")
        return
    
    conn = sqlite3.connect(DATABASE_PATH)
    cursor = conn.cursor()
    
    try:
        # Check if apps table exists
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='apps'")
        apps_exists = cursor.fetchone() is not None
        
        if not apps_exists:
            print("Creating apps table...")
            cursor.execute("""
                CREATE TABLE apps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name VARCHAR(100) NOT NULL UNIQUE,
                    display_name VARCHAR(255) NOT NULL,
                    description VARCHAR(500),
                    icon VARCHAR(100) DEFAULT 'bi-folder',
                    color VARCHAR(20) DEFAULT 'primary',
                    is_active BOOLEAN DEFAULT 1,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    created_by VARCHAR(100)
                )
            """)
            
            cursor.execute("CREATE INDEX ix_apps_name ON apps (name)")
            
            # Create default app
            cursor.execute("""
                INSERT INTO apps (name, display_name, description, created_by)
                VALUES ('default', 'Default Application', 'Default application for uncategorized playbooks', 'system')
            """)
            print("✓ Apps table created")
        
        # Check if playbook_apps table exists
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='playbook_apps'")
        playbook_apps_exists = cursor.fetchone() is not None
        
        if not playbook_apps_exists:
            print("Creating playbook_apps association table...")
            cursor.execute("""
                CREATE TABLE playbook_apps (
                    playbook_name VARCHAR(255) NOT NULL,
                    app_id INTEGER NOT NULL,
                    PRIMARY KEY (playbook_name, app_id),
                    FOREIGN KEY (app_id) REFERENCES apps (id)
                )
            """)
            print("✓ Playbook_apps table created")
        
        # Check if roles table has new columns
        cursor.execute("PRAGMA table_info(roles)")
        columns = {row[1] for row in cursor.fetchall()}
        
        if 'role_type' not in columns:
            print("Adding role_type column to roles table...")
            cursor.execute("ALTER TABLE roles ADD COLUMN role_type VARCHAR(50) DEFAULT 'global'")
            print("✓ role_type column added")
        
        if 'app_id' not in columns:
            print("Adding app_id column to roles table...")
            cursor.execute("ALTER TABLE roles ADD COLUMN app_id INTEGER")
            print("✓ app_id column added")
        
        if 'ui_config' not in columns:
            print("Adding ui_config column to roles table...")
            cursor.execute("ALTER TABLE roles ADD COLUMN ui_config JSON")
            print("✓ ui_config column added")
        
        # Update existing roles with default values
        print("Updating existing roles with defaults...")
        
        # Default UI configs for legacy roles
        default_ui_configs = {
            'admin': {'show_navbar': True, 'minimal_mode': False},
            'user': {'show_navbar': True, 'minimal_mode': False},
            'viewer': {'show_navbar': True, 'minimal_mode': False, 'disable_actions': True}
        }
        
        for role_name, ui_config in default_ui_configs.items():
            cursor.execute(
                "UPDATE roles SET ui_config = ? WHERE name = ? AND ui_config IS NULL",
                (json.dumps(ui_config), role_name)
            )
        
        cursor.execute("UPDATE roles SET role_type = 'global' WHERE role_type IS NULL")
        
        # Add new global roles if they don't exist
        new_roles = [
            ('super_admin', 'global', 'Full access to all features and apps', 
             json.dumps(['*']), json.dumps({'show_navbar': True, 'minimal_mode': False})),
            ('operator', 'global', 'Can run playbooks, limited access',
             json.dumps(['playbooks:read', 'playbooks:execute', 'inventory:read', 'history:read', 'logs:read']),
             json.dumps({'show_navbar': True, 'minimal_mode': False})),
            ('playbook_runner', 'global', 'Minimal UI - only playbook list and execution',
             json.dumps(['playbooks:read', 'playbooks:execute', 'logs:read']),
             json.dumps({'show_navbar': False, 'minimal_mode': True}))
        ]
        
        for name, role_type, desc, perms, ui_config in new_roles:
            cursor.execute("SELECT id FROM roles WHERE name = ?", (name,))
            if not cursor.fetchone():
                print(f"Creating role: {name}")
                cursor.execute("""
                    INSERT INTO roles (name, role_type, description, permissions, ui_config)
                    VALUES (?, ?, ?, ?, ?)
                """, (name, role_type, desc, perms, ui_config))
        
        conn.commit()
        print("\n✅ Migration completed successfully!")
        
        # Show summary
        cursor.execute("SELECT COUNT(*) FROM roles")
        role_count = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM apps")
        app_count = cursor.fetchone()[0]
        
        print(f"\nDatabase summary:")
        print(f"  - {role_count} roles")
        print(f"  - {app_count} apps")
        
    except Exception as e:
        print(f"\n❌ Migration failed: {e}")
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    migrate_database()
