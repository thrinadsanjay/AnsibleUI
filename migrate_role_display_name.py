#!/usr/bin/env python3
"""
Migration: Add display_name to roles table
"""

import sqlite3
import sys

def migrate_role_display_name(db_path):
    """Add display_name column to roles table and populate from name."""
    print(f"Migrating roles table: {db_path}")
    
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    
    try:
        # Check if display_name column exists
        cursor.execute("PRAGMA table_info(roles)")
        columns = [col[1] for col in cursor.fetchall()]
        
        if 'display_name' in columns:
            print("✓ display_name column already exists")
            return
        
        print("Adding display_name column to roles table...")
        
        # Add display_name column
        cursor.execute("""
            ALTER TABLE roles 
            ADD COLUMN display_name VARCHAR(100)
        """)
        
        # Update existing roles to use name as display_name (formatted)
        cursor.execute("""
            UPDATE roles 
            SET display_name = 
                UPPER(SUBSTR(name, 1, 1)) || 
                REPLACE(REPLACE(SUBSTR(name, 2), '_', ' '), ':', ' - ')
            WHERE display_name IS NULL
        """)
        
        conn.commit()
        print("✓ display_name column added and populated")
        print(f"✅ Roles migration completed successfully!")
        
    except Exception as e:
        conn.rollback()
        print(f"❌ Migration failed: {e}")
        sys.exit(1)
    finally:
        conn.close()


if __name__ == '__main__':
    db_path = '/app/data/ansible_ui.db'
    migrate_role_display_name(db_path)
