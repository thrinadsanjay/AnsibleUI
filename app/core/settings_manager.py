"""
Settings management module.
Handles reading and writing application settings to a config file.
"""

import json
import io
import os
from pathlib import Path
from typing import Dict, Any, Optional
from dataclasses import dataclass, field, asdict
from datetime import datetime


@dataclass
class AnsibleSettings:
    """Ansible execution settings."""
    # Execution mode
    execution_mode: str = "local"  # "local" or "remote"
    
    # Local settings (also used as relative paths for remote)
    local_base_path: str = "./ansible_data"
    local_playbooks_dir: str = "playbooks"
    local_roles_dir: str = "roles"
    local_inventory_file: str = "inventory/inventory.ini"
    local_group_vars_file: str = "vars/group_vars.yml"
    
    # Remote settings
    remote_host: str = ""
    remote_port: int = 22
    remote_user: str = "ansible"
    remote_auth_type: str = "key"  # "key" or "password"
    remote_key_path: str = ""
    remote_key_content: str = ""  # Store key content directly (encrypted)
    remote_password: str = ""
    remote_connection_id: Optional[int] = None
    remote_proxy_id: Optional[int] = None
    remote_use_jump_host: bool = False
    remote_jump_host: str = ""
    remote_jump_port: int = 22
    remote_jump_user: str = ""
    remote_jump_auth_type: str = "key"
    remote_jump_key_path: str = ""
    remote_jump_key_content: str = ""
    remote_jump_password: str = ""
    remote_base_path: str = "/opt/ansible"
    # Remote directory overrides (if different from local_* settings)
    remote_playbooks_dir: str = ""  # Empty = use local_playbooks_dir
    remote_roles_dir: str = ""      # Empty = use local_roles_dir
    remote_inventory_file: str = "" # Empty = use local_inventory_file
    remote_group_vars_file: str = "" # Empty = use local_group_vars_file
    
    # Execution settings
    ansible_timeout: int = 300

    # Dependency management (Settings → Roles & Collections)
    # "shared": install under <base path>/<galaxy_shared_dir>/{roles,collections}
    # "user":   install under ~/.ansible/{roles,collections} of the service user
    galaxy_install_scope: str = "shared"
    galaxy_shared_dir: str = "galaxy"
    # Exported as OCI_CONFIG_FILE to playbook runs when set (Settings → Credentials & Files)
    playbook_oci_config_file: str = ""

    # OAuth/OIDC SSO settings
    oauth_enabled: bool = False
    oauth_server_url: str = ""  # e.g., https://auth.example.com
    oauth_realm: str = "master"
    oauth_client_id: str = ""
    oauth_client_secret: str = ""
    oauth_admin_username: str = ""
    oauth_admin_password: str = ""
    oauth_verify_ssl: bool = True
    
    # Metadata
    last_updated: str = ""
    updated_by: str = ""
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary, excluding sensitive data for API responses."""
        data = asdict(self)
        # Mask sensitive fields
        if data.get("remote_password"):
            data["remote_password"] = "********"
        if data.get("remote_key_content"):
            data["remote_key_content"] = "********"
        if data.get("remote_jump_password"):
            data["remote_jump_password"] = "********"
        if data.get("remote_jump_key_content"):
            data["remote_jump_key_content"] = "********"
        if data.get("oauth_client_secret"):
            data["oauth_client_secret"] = "********"
        if data.get("oauth_admin_password"):
            data["oauth_admin_password"] = "********"
        return data
    
    def to_dict_full(self) -> Dict[str, Any]:
        """Convert to dictionary including all data (for saving)."""
        return asdict(self)


class SettingsManager:
    """
    Manages application settings stored in a config file.
    """
    
    DEFAULT_CONFIG_FILE = "ansible_ui.conf"
    
    def __init__(self, config_path: Optional[Path] = None):
        if config_path:
            self.config_path = Path(config_path)
        else:
            # ANSIBLE_UI_CONF puts the file in a persistent volume (container images);
            # otherwise it stays in the app directory as before.
            env_path = os.environ.get("ANSIBLE_UI_CONF", "").strip()
            self.config_path = (Path(env_path) if env_path
                                else Path(__file__).parent.parent / self.DEFAULT_CONFIG_FILE)
        
        self._settings: Optional[AnsibleSettings] = None
    
    def _ensure_config_exists(self) -> None:
        """Create config file with defaults if it doesn't exist."""
        if not self.config_path.exists():
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            self.save(AnsibleSettings())
    
    def load(self) -> AnsibleSettings:
        """Load settings from config file."""
        self._ensure_config_exists()
        
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            
            # Migration: map old keycloak_* keys saved in conf files to oauth_*
            _KC_MAP = {
                "keycloak_enabled":        "oauth_enabled",
                "keycloak_server_url":     "oauth_server_url",
                "keycloak_realm":          "oauth_realm",
                "keycloak_client_id":      "oauth_client_id",
                "keycloak_client_secret":  "oauth_client_secret",
                "keycloak_admin_username": "oauth_admin_username",
                "keycloak_admin_password": "oauth_admin_password",
                "keycloak_verify_ssl":     "oauth_verify_ssl",
            }
            for old_key, new_key in _KC_MAP.items():
                if old_key in data and new_key not in data:
                    data[new_key] = data.pop(old_key)
                elif old_key in data:
                    data.pop(old_key)  # drop duplicate legacy key

            # Create settings object from loaded data
            self._settings = AnsibleSettings(**{
                k: v for k, v in data.items() 
                if k in AnsibleSettings.__dataclass_fields__
            })
            
        except (json.JSONDecodeError, FileNotFoundError) as e:
            print(f"Error loading config: {e}. Using defaults.")
            self._settings = AnsibleSettings()
        
        return self._settings
    
    def save(self, settings: AnsibleSettings, updated_by: str = "system") -> bool:
        """Save settings to config file."""
        try:
            settings.last_updated = datetime.now().isoformat()
            settings.updated_by = updated_by
            
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(settings.to_dict_full(), f, indent=2)
            
            self._settings = settings
            return True
            
        except Exception as e:
            print(f"Error saving config: {e}")
            return False
    
    def update(self, updates: Dict[str, Any], updated_by: str = "system") -> AnsibleSettings:
        """Update specific settings."""
        settings = self.load()
        
        for key, value in updates.items():
            if hasattr(settings, key):
                setattr(settings, key, value)
        
        self.save(settings, updated_by)
        return settings
    
    def get(self) -> AnsibleSettings:
        """Get current settings (cached or loaded)."""
        if self._settings is None:
            return self.load()
        return self._settings
    
    def reset_to_defaults(self, updated_by: str = "system") -> AnsibleSettings:
        """Reset settings to defaults."""
        settings = AnsibleSettings()
        self.save(settings, updated_by)
        return settings
    
    def test_remote_connection(self) -> Dict[str, Any]:
        """Test connection to remote Ansible server."""
        settings = self.get()
        
        if settings.execution_mode != "remote":
            return {"status": "skipped", "message": "Not in remote mode"}
        
        if not settings.remote_host:
            return {"status": "error", "message": "Remote host not configured"}
        
        try:
            import paramiko
            
            client = paramiko.SSHClient()
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            
            connect_kwargs = {
                "hostname": settings.remote_host,
                "port": settings.remote_port,
                "username": settings.remote_user,
                "timeout": 10,
            }

            def _apply_auth(
                kwargs: Dict[str, Any],
                auth_type: str,
                key_path: str,
                key_content: str,
                password: str,
            ):
                if auth_type == "key":
                    if key_path:
                        kwargs["key_filename"] = key_path
                    elif key_content:
                        key_file = io.StringIO(key_content)
                        pkey = paramiko.RSAKey.from_private_key(key_file)
                        kwargs["pkey"] = pkey
                else:
                    kwargs["password"] = password

            _apply_auth(
                connect_kwargs,
                settings.remote_auth_type,
                settings.remote_key_path,
                settings.remote_key_content,
                settings.remote_password,
            )

            jump_client = None
            if settings.remote_use_jump_host and settings.remote_jump_host:
                jump_client = paramiko.SSHClient()
                jump_client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                jump_kwargs = {
                    "hostname": settings.remote_jump_host,
                    "port": settings.remote_jump_port or 22,
                    "username": settings.remote_jump_user or settings.remote_user,
                    "timeout": 10,
                }
                _apply_auth(
                    jump_kwargs,
                    settings.remote_jump_auth_type or settings.remote_auth_type,
                    settings.remote_jump_key_path,
                    settings.remote_jump_key_content,
                    settings.remote_jump_password,
                )
                jump_client.connect(**jump_kwargs)

                jump_transport = jump_client.get_transport()
                if not jump_transport:
                    raise RuntimeError("Jump host SSH transport is unavailable")

                connect_kwargs["sock"] = jump_transport.open_channel(
                    "direct-tcpip",
                    (settings.remote_host, settings.remote_port),
                    ("127.0.0.1", 0),
                )
            
            client.connect(**connect_kwargs)
            
            # Test ansible availability
            stdin, stdout, stderr = client.exec_command("ansible --version", timeout=10)
            version = stdout.read().decode("utf-8", errors="replace").split("\n")[0]
            
            # Test path exists
            stdin, stdout, stderr = client.exec_command(
                f"test -d {settings.remote_base_path} && echo 'exists'",
                timeout=10
            )
            path_exists = "exists" in stdout.read().decode("utf-8")
            
            client.close()
            if jump_client:
                jump_client.close()
            
            return {
                "status": "connected",
                "host": settings.remote_host,
                "ansible_version": version,
                "base_path_exists": path_exists
            }
            
        except ImportError:
            return {"status": "error", "message": "paramiko not installed"}
        except Exception as e:
            return {"status": "error", "message": str(e)}


# Global settings manager instance
settings_manager = SettingsManager()
