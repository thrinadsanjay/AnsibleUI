"""
Configuration module for the Ansible Playbook Manager.
Uses pydantic-settings for type-safe configuration management.
"""

from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""
    
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )
    
    # Application
    app_name: str = "Ansible Playbook Manager"
    debug: bool = False
    secret_key: str = "change-this-in-production"
    
    # Base Path - all other paths are relative to this
    base_path: str = "./ansible_data"
    
    # Paths (relative to base_path)
    playbooks_dir: str = "playbooks"
    roles_dir: str = "roles"
    inventory_file: str = "inventory/inventory.ini"
    group_vars_file: str = "vars/group_vars.yml"
    
    # Authentication
    session_expire_minutes: int = 60
    admin_username: str = "admin"
    admin_password: str = "admin123"  # Plain password (used if hash not provided)
    admin_password_hash: str = ""  # Bcrypt hash (takes priority if provided)
    
    # Guest Mode (read-only access without login)
    guest_mode: bool = False
    
    # Ansible Execution
    ansible_timeout: int = 300
    
    # Remote Ansible Server (optional - leave empty for local execution)
    ansible_remote_enabled: bool = False
    ansible_remote_host: str = ""
    ansible_remote_port: int = 22
    ansible_remote_user: str = "ansible"
    ansible_remote_key_file: str = ""  # Path to SSH private key
    ansible_remote_password: str = ""  # SSH password (if not using key)
    ansible_remote_base_path: str = "/opt/ansible"  # Base path on remote server
    
    # Keycloak SSO Configuration (optional)
    keycloak_enabled: bool = False
    keycloak_server_url: str = ""
    keycloak_realm: str = "master"
    keycloak_client_id: str = ""
    keycloak_client_secret: str = ""
    keycloak_admin_username: str = ""
    keycloak_admin_password: str = ""
    keycloak_verify_ssl: bool = True
    
    @property
    def base_dir(self) -> Path:
        """Get absolute base path."""
        return Path(self.base_path).resolve()
    
    @property
    def playbooks_path(self) -> Path:
        """Get absolute path to playbooks directory."""
        return (self.base_dir / self.playbooks_dir).resolve()
    
    @property
    def roles_path(self) -> Path:
        """Get absolute path to roles directory."""
        return (self.base_dir / self.roles_dir).resolve()
    
    @property
    def inventory_path(self) -> Path:
        """Get absolute path to inventory file."""
        return (self.base_dir / self.inventory_file).resolve()
    
    @property
    def group_vars_path(self) -> Path:
        """Get absolute path to group vars file."""
        return (self.base_dir / self.group_vars_file).resolve()


@lru_cache()
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
