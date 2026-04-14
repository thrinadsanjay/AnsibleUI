"""
Ansible Vault Manager — Native ansible-vault format support.

This module creates and manages vaults in the EXACT format used by ansible-vault,
ensuring full CLI/UI interoperability:
  - Vaults created in UI can be decrypted with: ansible-vault decrypt <file>
  - Vaults created via CLI can be opened in UI
  - Same password works everywhere

Format: $ANSIBLE_VAULT;1.1;AES256 (standard ansible-vault format)

For remote mode, vaults are stored on the remote Ansible server.
"""

import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from .logging_utils import app_logger, error_logger

# Try to import ansible vault library
try:
    from ansible.parsing.vault import VaultLib, VaultSecret
    from ansible.constants import DEFAULT_VAULT_ID_MATCH
    ANSIBLE_VAULT_AVAILABLE = True
except ImportError:
    ANSIBLE_VAULT_AVAILABLE = False
    app_logger.warning("ansible package not available - using CLI fallback for vault operations")


class AnsibleVaultManager:
    """
    Manages Ansible vault files in native ansible-vault format.
    
    Supports both local and remote modes:
    - Local: Files stored in base_dir/vaults/
    - Remote: Files stored on remote server via SSH
    """
    
    def __init__(
        self, 
        base_dir: Path,
        remote_executor=None,
        vaults_subdir: str = "vaults"
    ):
        self._base = base_dir
        self._remote = remote_executor
        self._vaults_subdir = vaults_subdir
        
    @property
    def is_remote(self) -> bool:
        return self._remote is not None
    
    @property
    def vaults_path(self) -> str:
        """Get the vaults directory path."""
        if self.is_remote:
            return f"{self._remote.remote_base_path}/{self._vaults_subdir}"
        return str(self._base / self._vaults_subdir)
    
    def _ensure_vaults_dir(self) -> None:
        """Ensure vaults directory exists."""
        if self.is_remote:
            self._remote._execute_remote_command(f"mkdir -p {self.vaults_path}")
        else:
            Path(self.vaults_path).mkdir(parents=True, exist_ok=True)
    
    def _vault_path(self, name: str) -> str:
        """Get full path to a vault file."""
        self._validate_name(name)
        return f"{self.vaults_path}/{name}.yml"
    
    def _validate_name(self, name: str) -> None:
        """Validate vault name."""
        if not name or not re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", name):
            raise ValueError(
                "Vault name must be 1–64 alphanumeric/underscore/hyphen characters"
            )
    
    # ─── Local Operations (using ansible library or CLI) ───────────────────────
    
    def _encrypt_content_local(self, content: str, password: str) -> str:
        """Encrypt content using ansible-vault format locally."""
        if ANSIBLE_VAULT_AVAILABLE:
            vault = VaultLib([(DEFAULT_VAULT_ID_MATCH, VaultSecret(password.encode()))])
            encrypted = vault.encrypt(content.encode())
            return encrypted.decode()
        else:
            # Fallback to CLI
            with tempfile.NamedTemporaryFile(mode='w', suffix='.yml', delete=False) as f:
                f.write(content)
                temp_path = f.name
            try:
                env = os.environ.copy()
                env['ANSIBLE_VAULT_PASSWORD'] = password
                result = subprocess.run(
                    ['ansible-vault', 'encrypt', temp_path, '--vault-password-file=/dev/stdin'],
                    input=password,
                    capture_output=True,
                    text=True,
                    env=env
                )
                if result.returncode != 0:
                    raise RuntimeError(f"ansible-vault encrypt failed: {result.stderr}")
                with open(temp_path, 'r') as f:
                    return f.read()
            finally:
                os.unlink(temp_path)
    
    def _decrypt_content_local(self, encrypted: str, password: str) -> str:
        """Decrypt ansible-vault encrypted content locally."""
        if ANSIBLE_VAULT_AVAILABLE:
            vault = VaultLib([(DEFAULT_VAULT_ID_MATCH, VaultSecret(password.encode()))])
            try:
                decrypted = vault.decrypt(encrypted.encode())
                return decrypted.decode()
            except Exception as e:
                raise PermissionError("Invalid vault password") from e
        else:
            # Fallback to CLI
            with tempfile.NamedTemporaryFile(mode='w', suffix='.yml', delete=False) as f:
                f.write(encrypted)
                temp_path = f.name
            try:
                result = subprocess.run(
                    ['ansible-vault', 'decrypt', temp_path, '--vault-password-file=/dev/stdin'],
                    input=password,
                    capture_output=True,
                    text=True
                )
                if result.returncode != 0:
                    raise PermissionError("Invalid vault password")
                with open(temp_path, 'r') as f:
                    return f.read()
            finally:
                os.unlink(temp_path)
    
    # ─── Remote Operations (via SSH) ───────────────────────────────────────────
    
    def _encrypt_content_remote(self, content: str, password: str, vault_path: str) -> None:
        """Create encrypted vault file on remote server."""
        # Write content to temp file, encrypt with ansible-vault, then move
        temp_path = f"/tmp/vault_temp_{os.urandom(8).hex()}.yml"
        
        # Escape content for shell
        escaped_content = content.replace("'", "'\\''")
        
        # Write plaintext to temp file
        self._remote._execute_remote_command(f"cat > {temp_path} << 'VAULT_EOF'\n{content}\nVAULT_EOF")
        
        try:
            # Encrypt using ansible-vault (password via stdin)
            cmd = f"ansible-vault encrypt {temp_path} --vault-password-file=/dev/stdin <<< '{password}'"
            stdout, stderr, rc = self._remote._execute_remote_command(cmd)
            if rc != 0:
                raise RuntimeError(f"Remote ansible-vault encrypt failed: {stderr}")
            
            # Move to final location
            self._remote._execute_remote_command(f"mv {temp_path} {vault_path}")
        except Exception:
            # Cleanup on failure
            self._remote._execute_remote_command(f"rm -f {temp_path}")
            raise
    
    def _decrypt_content_remote(self, vault_path: str, password: str) -> str:
        """Decrypt vault file on remote server and return content."""
        # Use ansible-vault view to decrypt without modifying the file
        cmd = f"ansible-vault view {vault_path} --vault-password-file=/dev/stdin <<< '{password}'"
        stdout, stderr, rc = self._remote._execute_remote_command(cmd)
        if rc != 0:
            if "Decryption failed" in stderr or "Invalid" in stderr:
                raise PermissionError("Invalid vault password")
            raise RuntimeError(f"Remote ansible-vault view failed: {stderr}")
        return stdout
    
    def _save_content_remote(self, vault_path: str, content: str, password: str) -> None:
        """Save updated content to vault on remote server."""
        temp_path = f"/tmp/vault_temp_{os.urandom(8).hex()}.yml"
        
        # Write new content to temp file
        self._remote._execute_remote_command(f"cat > {temp_path} << 'VAULT_EOF'\n{content}\nVAULT_EOF")
        
        try:
            # Encrypt the new content
            cmd = f"ansible-vault encrypt {temp_path} --vault-password-file=/dev/stdin <<< '{password}'"
            stdout, stderr, rc = self._remote._execute_remote_command(cmd)
            if rc != 0:
                raise RuntimeError(f"Remote ansible-vault encrypt failed: {stderr}")
            
            # Backup old vault and replace
            self._remote._execute_remote_command(f"cp {vault_path} {vault_path}.bak 2>/dev/null || true")
            self._remote._execute_remote_command(f"mv {temp_path} {vault_path}")
        except Exception:
            self._remote._execute_remote_command(f"rm -f {temp_path}")
            raise
    
    # ─── Public API ────────────────────────────────────────────────────────────
    
    def list_vaults(self) -> List[Dict[str, Any]]:
        """List all vault files."""
        self._ensure_vaults_dir()
        result = []
        
        if self.is_remote:
            # List vaults on remote server
            stdout, stderr, rc = self._remote._execute_remote_command(
                f"find {self.vaults_path} -maxdepth 1 -name '*.yml' -type f -printf '%f\\t%s\\t%T@\\n' 2>/dev/null || true"
            )
            for line in stdout.strip().split('\n'):
                if not line:
                    continue
                parts = line.split('\t')
                if len(parts) >= 3:
                    name = parts[0].replace('.yml', '')
                    result.append({
                        "name": name,
                        "path": f"{self._vaults_subdir}/{parts[0]}",
                        "size": int(parts[1]) if parts[1].isdigit() else 0,
                        "modified": float(parts[2]) if parts[2] else 0,
                        "location": "remote"
                    })
        else:
            # List local vaults
            vaults_dir = Path(self.vaults_path)
            if vaults_dir.exists():
                for p in sorted(vaults_dir.glob("*.yml")):
                    st = p.stat()
                    result.append({
                        "name": p.stem,
                        "path": str(p.relative_to(self._base)),
                        "size": st.st_size,
                        "modified": st.st_mtime,
                        "location": "local"
                    })
        
        return result
    
    def create_vault(self, name: str, password: str, initial_content: str = "---\n# Ansible Vault\n") -> None:
        """Create a new ansible-vault encrypted file."""
        self._validate_name(name)
        self._ensure_vaults_dir()
        vault_path = self._vault_path(name)
        
        if self.is_remote:
            # Check if exists
            stdout, _, rc = self._remote._execute_remote_command(f"test -f {vault_path} && echo exists")
            if "exists" in stdout:
                raise ValueError(f"Vault '{name}' already exists")
            self._encrypt_content_remote(initial_content, password, vault_path)
        else:
            path = Path(vault_path)
            if path.exists():
                raise ValueError(f"Vault '{name}' already exists")
            encrypted = self._encrypt_content_local(initial_content, password)
            path.write_text(encrypted)
        
        app_logger.info("Vault created: %s (location: %s)", name, "remote" if self.is_remote else "local")
    
    def delete_vault(self, name: str) -> None:
        """Delete (backup) a vault file."""
        vault_path = self._vault_path(name)
        backup_path = f"{vault_path}.deleted"
        
        if self.is_remote:
            stdout, _, rc = self._remote._execute_remote_command(f"test -f {vault_path} && echo exists")
            if "exists" not in stdout:
                raise FileNotFoundError(f"Vault '{name}' not found")
            self._remote._execute_remote_command(f"mv {vault_path} {backup_path}")
        else:
            path = Path(vault_path)
            if not path.exists():
                raise FileNotFoundError(f"Vault '{name}' not found")
            path.rename(backup_path)
        
        app_logger.info("Vault deleted (backed up): %s", name)
    
    def open_vault(self, name: str, password: str) -> str:
        """Decrypt and return vault content as YAML string."""
        vault_path = self._vault_path(name)
        
        if self.is_remote:
            stdout, _, rc = self._remote._execute_remote_command(f"test -f {vault_path} && echo exists")
            if "exists" not in stdout:
                raise FileNotFoundError(f"Vault '{name}' not found")
            content = self._decrypt_content_remote(vault_path, password)
        else:
            path = Path(vault_path)
            if not path.exists():
                raise FileNotFoundError(f"Vault '{name}' not found")
            encrypted = path.read_text()
            content = self._decrypt_content_local(encrypted, password)
        
        app_logger.info("Vault opened: %s", name)
        return content
    
    def save_vault(self, name: str, password: str, content: str) -> None:
        """Save (re-encrypt) vault with new content."""
        vault_path = self._vault_path(name)
        
        if self.is_remote:
            stdout, _, rc = self._remote._execute_remote_command(f"test -f {vault_path} && echo exists")
            if "exists" not in stdout:
                raise FileNotFoundError(f"Vault '{name}' not found")
            # Verify password first by trying to decrypt
            self._decrypt_content_remote(vault_path, password)
            # Save new content
            self._save_content_remote(vault_path, content, password)
        else:
            path = Path(vault_path)
            if not path.exists():
                raise FileNotFoundError(f"Vault '{name}' not found")
            # Verify password
            self._decrypt_content_local(path.read_text(), password)
            # Save new content
            encrypted = self._encrypt_content_local(content, password)
            path.write_text(encrypted)
        
        app_logger.info("Vault saved: %s", name)
    
    def change_password(self, name: str, old_password: str, new_password: str) -> None:
        """Change vault password (re-encrypt with new password)."""
        vault_path = self._vault_path(name)
        
        if self.is_remote:
            # Use ansible-vault rekey
            cmd = f"ansible-vault rekey {vault_path} --vault-password-file=/dev/stdin --new-vault-password-file=/dev/stdin <<< $'{old_password}\\n{new_password}'"
            stdout, stderr, rc = self._remote._execute_remote_command(cmd)
            if rc != 0:
                if "Decryption failed" in stderr:
                    raise PermissionError("Invalid vault password")
                raise RuntimeError(f"Remote ansible-vault rekey failed: {stderr}")
        else:
            # Decrypt with old, encrypt with new
            content = self.open_vault(name, old_password)
            encrypted = self._encrypt_content_local(content, new_password)
            Path(vault_path).write_text(encrypted)
        
        app_logger.info("Vault password changed: %s", name)
    
    def get_variable(self, name: str, password: str, var_name: str) -> Any:
        """Get a specific variable from vault (for playbook injection)."""
        import yaml
        content = self.open_vault(name, password)
        data = yaml.safe_load(content)
        if not isinstance(data, dict):
            raise KeyError(f"Vault '{name}' is not a dictionary")
        if var_name not in data:
            raise KeyError(f"Variable '{var_name}' not found in vault '{name}'")
        return data[var_name]


# ─── Module singleton ──────────────────────────────────────────────────────────

_manager: Optional[AnsibleVaultManager] = None


def get_ansible_vault_manager(remote_executor=None) -> AnsibleVaultManager:
    """Get or create the vault manager singleton."""
    global _manager
    if _manager is None or (remote_executor is not None and _manager._remote != remote_executor):
        from ..config import get_settings
        _manager = AnsibleVaultManager(
            base_dir=get_settings().base_dir,
            remote_executor=remote_executor
        )
    return _manager


def set_vault_remote_executor(remote_executor) -> None:
    """Update the vault manager's remote executor."""
    global _manager
    if _manager is not None:
        _manager._remote = remote_executor
    else:
        from ..config import get_settings
        _manager = AnsibleVaultManager(
            base_dir=get_settings().base_dir,
            remote_executor=remote_executor
        )
