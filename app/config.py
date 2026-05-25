"""
Configuration module for the Ansible Playbook Manager.
Uses pydantic-settings for type-safe configuration management.
"""

from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import AliasChoices, Field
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
    
    # OAuth/OIDC SSO Configuration (optional)
    # Env vars: OAUTH_* preferred; KEYCLOAK_* accepted for backward compatibility
    oauth_enabled: bool = Field(False, validation_alias=AliasChoices('OAUTH_ENABLED', 'KEYCLOAK_ENABLED'))
    oauth_server_url: str = Field("", validation_alias=AliasChoices('OAUTH_SERVER_URL', 'KEYCLOAK_SERVER_URL'))
    oauth_realm: str = Field("master", validation_alias=AliasChoices('OAUTH_REALM', 'KEYCLOAK_REALM'))
    oauth_client_id: str = Field("", validation_alias=AliasChoices('OAUTH_CLIENT_ID', 'KEYCLOAK_CLIENT_ID'))
    oauth_client_secret: str = Field("", validation_alias=AliasChoices('OAUTH_CLIENT_SECRET', 'KEYCLOAK_CLIENT_SECRET'))
    oauth_admin_username: str = Field("", validation_alias=AliasChoices('OAUTH_ADMIN_USERNAME', 'KEYCLOAK_ADMIN_USERNAME'))
    oauth_admin_password: str = Field("", validation_alias=AliasChoices('OAUTH_ADMIN_PASSWORD', 'KEYCLOAK_ADMIN_PASSWORD'))
    oauth_verify_ssl: bool = Field(True, validation_alias=AliasChoices('OAUTH_VERIFY_SSL', 'KEYCLOAK_VERIFY_SSL'))

    # Backward-compat aliases so callers using .keycloak_* still work during transition
    @property
    def keycloak_enabled(self) -> bool: return self.oauth_enabled
    @property
    def keycloak_server_url(self) -> str: return self.oauth_server_url
    @property
    def keycloak_realm(self) -> str: return self.oauth_realm
    @property
    def keycloak_client_id(self) -> str: return self.oauth_client_id
    @property
    def keycloak_client_secret(self) -> str: return self.oauth_client_secret
    @property
    def keycloak_admin_username(self) -> str: return self.oauth_admin_username
    @property
    def keycloak_admin_password(self) -> str: return self.oauth_admin_password
    @property
    def keycloak_verify_ssl(self) -> bool: return self.oauth_verify_ssl
    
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
