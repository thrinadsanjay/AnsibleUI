"""
Database migration for Groups functionality.
"""

import sqlite3
import json
from pathlib import Path
import os

DB_DIR = Path(os.environ.get('DB_DIR', './data'))
DATABASE_PATH = DB_DIR / "ansible_ui.db"

def migrate_groups():
    """Add groups tables and associations."""
    print(f"Migrating database for groups: {DATABASE_PATH}")
    
    if not DATABASE_PATH.exists():
        print("Database doesn't exist yet - will be created with new schema")
        return
    
    conn = sqlite3.connect(DATABASE_PATH)
    cursor = conn.cursor()
    
    try:
        # Check if groups table exists
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='groups'")
        groups_exists = cursor.fetchone() is not None
        
        if not groups_exists:
            print("Creating groups table...")
            cursor.execute("""
                CREATE TABLE groups (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name VARCHAR(100) NOT NULL UNIQUE,
                    description VARCHAR(500),
                    app_id INTEGER,
                    is_active BOOLEAN DEFAULT 1,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    created_by VARCHAR(100),
                    FOREIGN KEY (app_id) REFERENCES apps (id)
                )
            """)
            cursor.execute("CREATE INDEX ix_groups_name ON groups (name)")
            print("✓ Groups table created")
        
        # Check if user_groups table exists
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='user_groups'")
        user_groups_exists = cursor.fetchone() is not None
        
        if not user_groups_exists:
            print("Creating user_groups association table...")
            cursor.execute("""
                CREATE TABLE user_groups (
                    user_id INTEGER NOT NULL,
                    group_id INTEGER NOT NULL,
                    PRIMARY KEY (user_id, group_id),
                    FOREIGN KEY (user_id) REFERENCES users (id),
                    FOREIGN KEY (group_id) REFERENCES groups (id)
                )
            """)
            print("✓ user_groups table created")
        
        # Check if group_roles table exists
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='group_roles'")
        group_roles_exists = cursor.fetchone() is not None
        
        if not group_roles_exists:
            print("Creating group_roles association table...")
            cursor.execute("""
                CREATE TABLE group_roles (
                    group_id INTEGER NOT NULL,
                    role_id INTEGER NOT NULL,
                    PRIMARY KEY (group_id, role_id),
                    FOREIGN KEY (group_id) REFERENCES groups (id),
                    FOREIGN KEY (role_id) REFERENCES roles (id)
                )
            """)
            print("✓ group_roles table created")
        
        conn.commit()
        print("\n✅ Groups migration completed successfully!")
        
    except Exception as e:
        print(f"\n❌ Migration failed: {e}")
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    migrate_groups()
