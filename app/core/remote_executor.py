"""
Remote Ansible Executor Module.
Executes Ansible playbooks on a remote Ansible control node via SSH.
"""

import asyncio
import io
import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Any
from dataclasses import dataclass

from .executor import ExecutionResult, ExecutionStatus

# Try to import paramiko for SSH
try:
    import paramiko
    PARAMIKO_AVAILABLE = True
except ImportError:
    PARAMIKO_AVAILABLE = False


class RemoteExecutor:
    """
    Executes Ansible playbooks on a remote server via SSH.
    
    This allows the web app to delegate playbook execution to a 
    dedicated Ansible control node that has:
    - Direct network access to managed hosts
    - Pre-configured SSH keys and credentials
    - All required Ansible collections and roles
    """
    
    def __init__(
        self,
        host: str,
        port: int = 22,
        username: str = "ansible",
        key_file: Optional[str] = None,
        password: Optional[str] = None,
        use_jump_host: bool = False,
        jump_host: Optional[str] = None,
        jump_port: int = 22,
        jump_user: Optional[str] = None,
        jump_auth_type: str = "key",
        jump_key_file: Optional[str] = None,
        jump_key_content: Optional[str] = None,
        jump_password: Optional[str] = None,
        remote_base_path: str = "/opt/ansible",
        timeout: int = 300,
        # Configurable directory structure (relative to remote_base_path)
        playbooks_dir: str = "playbooks",
        roles_dir: str = "roles",
        inventory_file: str = "inventory/inventory.ini",
        group_vars_file: str = "vars/group_vars.yml",
    ):
        if not PARAMIKO_AVAILABLE:
            raise ImportError("paramiko is required for remote execution. Install with: pip install paramiko")
        
        self.host = host
        self.port = port
        self.username = username
        self.key_file = key_file
        self.password = password
        self.use_jump_host = use_jump_host
        self.jump_host = jump_host
        self.jump_port = jump_port
        self.jump_user = jump_user or username
        self.jump_auth_type = jump_auth_type
        self.jump_key_file = jump_key_file
        self.jump_key_content = jump_key_content
        self.jump_password = jump_password
        self.remote_base_path = remote_base_path
        self.timeout = timeout
        self.executions: Dict[str, ExecutionResult] = {}
        self._running_executions: set[str] = set()
        
        # Configurable paths (relative to base)
        self.playbooks_dir = playbooks_dir
        self.roles_dir = roles_dir
        self.inventory_file = inventory_file
        self.group_vars_file = group_vars_file
        
        self._client: Optional[paramiko.SSHClient] = None
        self._jump_client: Optional[paramiko.SSHClient] = None

    @staticmethod
    def _build_paramiko_pkey(key_content: str):
        key_file = io.StringIO(key_content)
        return paramiko.RSAKey.from_private_key(key_file)
    
    def _get_client(self) -> paramiko.SSHClient:
        """Get or create SSH client connection."""
        if self._client is not None:
            # Check if connection is still active
            try:
                transport = self._client.get_transport()
                if transport and transport.is_active():
                    return self._client
            except Exception:
                pass
        
        # Create new connection
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        
        connect_kwargs = {
            "hostname": self.host,
            "port": self.port,
            "username": self.username,
            "timeout": 30,
        }
        
        if self.key_file:
            connect_kwargs["key_filename"] = self.key_file
        elif self.password:
            connect_kwargs["password"] = self.password

        if self.use_jump_host and self.jump_host:
            jump_client = paramiko.SSHClient()
            jump_client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            jump_kwargs = {
                "hostname": self.jump_host,
                "port": self.jump_port,
                "username": self.jump_user,
                "timeout": 30,
            }
            if self.jump_auth_type == "key":
                if self.jump_key_file:
                    jump_kwargs["key_filename"] = self.jump_key_file
                elif self.jump_key_content:
                    jump_kwargs["pkey"] = self._build_paramiko_pkey(self.jump_key_content)
                elif self.key_file:
                    jump_kwargs["key_filename"] = self.key_file
            else:
                jump_kwargs["password"] = self.jump_password or self.password

            jump_client.connect(**jump_kwargs)
            jump_transport = jump_client.get_transport()
            if not jump_transport:
                jump_client.close()
                raise RuntimeError("Jump host transport is unavailable")

            jump_channel = jump_transport.open_channel(
                "direct-tcpip",
                (self.host, self.port),
                ("127.0.0.1", 0),
            )
            connect_kwargs["sock"] = jump_channel

            try:
                client.connect(**connect_kwargs)
            except Exception:
                jump_client.close()
                raise
            self._jump_client = jump_client
        else:
            client.connect(**connect_kwargs)

        self._client = client
        return client
    
    def _close_client(self):
        """Close SSH connection."""
        if self._client:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None
        if self._jump_client:
            try:
                self._jump_client.close()
            except Exception:
                pass
            self._jump_client = None
    
    def _build_remote_command(
        self,
        playbook_name: str,
        playbook_file: str = "main.yml",
        hosts: Optional[List[str]] = None,
        group: Optional[str] = None,
        extra_vars: Optional[Dict[str, Any]] = None,
        check_mode: bool = False,
        verbose: int = 0,
        use_master_inventory: bool = False,
        tags: Optional[List[str]] = None,
        skip_tags: Optional[List[str]] = None,
    ) -> str:
        """Build the ansible-playbook command to run on remote server."""
        playbook_path = f"{self.remote_base_path}/{self.playbooks_dir}/{playbook_name}/{playbook_file}"
        inventory_path = f"{self.remote_base_path}/{self.inventory_file}"
        
        cmd_parts = [
            "ansible-playbook",
            "-i", inventory_path,
            playbook_path
        ]
        
        # Add limit for specific hosts or group
        if hosts:
            cmd_parts.extend(["--limit", ",".join(hosts)])
        elif group:
            cmd_parts.extend(["--limit", group])
        
        # Add extra vars as JSON
        if extra_vars:
            filtered_vars = {k: v for k, v in extra_vars.items() if v is not None and v != ""}
            if filtered_vars:
                # Escape for shell
                json_vars = json.dumps(filtered_vars).replace("'", "'\\''")
                cmd_parts.extend(["--extra-vars", f"'{json_vars}'"])
        
        # Add tags
        if tags:
            cmd_parts.extend(["--tags", ",".join(tags)])
        
        # Add skip-tags
        if skip_tags:
            cmd_parts.extend(["--skip-tags", ",".join(skip_tags)])
        
        # Add check mode
        if check_mode:
            cmd_parts.append("--check")
        
        # Add verbosity
        if verbose > 0:
            cmd_parts.append("-" + "v" * min(verbose, 4))
        
        return " ".join(cmd_parts)
    
    async def execute(
        self,
        playbook_name: str,
        playbook_file: str = "main.yml",
        execution_id: Optional[str] = None,
        hosts: Optional[List[str]] = None,
        group: Optional[str] = None,
        extra_vars: Optional[Dict[str, Any]] = None,
        check_mode: bool = False,
        verbose: int = 0,
        use_master_inventory: bool = False,
        tags: Optional[List[str]] = None,
        skip_tags: Optional[List[str]] = None,
        user: Optional[str] = None,
    ) -> ExecutionResult:
        """
        Execute an Ansible playbook on the remote server.
        """
        execution_id = execution_id or str(uuid.uuid4())[:8]
        
        result = ExecutionResult(
            execution_id=execution_id,
            playbook_name=playbook_name,
            status=ExecutionStatus.RUNNING,
            started_at=datetime.now(),
            hosts=hosts or ([group] if group else []),
            extra_vars=extra_vars or {}
        )
        self.executions[execution_id] = result
        self._running_executions.add(execution_id)
        
        # Build command
        cmd = self._build_remote_command(
            playbook_name=playbook_name,
            playbook_file=playbook_file,
            hosts=hosts,
            group=group,
            extra_vars=extra_vars,
            check_mode=check_mode,
            verbose=verbose,
            use_master_inventory=use_master_inventory,
            tags=tags,
            skip_tags=skip_tags,
        )
        
        print(f"[RemoteExecutor] Executing: {cmd}")
        
        try:
            client = self._get_client()
            stdin, stdout, stderr = client.exec_command(cmd, timeout=self.timeout)
            channel = stdout.channel
            loop = asyncio.get_event_loop()
            started = loop.time()

            while True:
                while channel.recv_ready():
                    data = channel.recv(4096)
                    if not data:
                        break
                    result.stdout += data.decode("utf-8", errors="replace")

                while channel.recv_stderr_ready():
                    data = channel.recv_stderr(4096)
                    if not data:
                        break
                    result.stderr += data.decode("utf-8", errors="replace")

                if channel.exit_status_ready() and not channel.recv_ready() and not channel.recv_stderr_ready():
                    break

                if self.timeout and (loop.time() - started) > self.timeout:
                    try:
                        channel.close()
                    except Exception:
                        pass
                    raise TimeoutError(f"Remote execution timed out after {self.timeout} seconds")

                await asyncio.sleep(0.2)

            result.return_code = channel.recv_exit_status()
            result.status = (
                ExecutionStatus.SUCCESS if result.return_code == 0
                else ExecutionStatus.FAILED
            )
            
        except Exception as e:
            result.status = ExecutionStatus.FAILED
            result.stderr = f"Remote execution error: {str(e)}"
            result.return_code = -1
        
        finally:
            result.finished_at = datetime.now()
            self._running_executions.discard(execution_id)
        
        return result
    
    def _execute_remote_command(self, command: str) -> tuple:
        """Execute command on remote server (blocking)."""
        client = self._get_client()
        
        # Execute with timeout
        stdin, stdout, stderr = client.exec_command(
            command,
            timeout=self.timeout
        )
        
        # Read output
        stdout_data = stdout.read().decode("utf-8", errors="replace")
        stderr_data = stderr.read().decode("utf-8", errors="replace")
        return_code = stdout.channel.recv_exit_status()
        
        return stdout_data, stderr_data, return_code
    
    def test_connection(self) -> Dict[str, Any]:
        """Test SSH connection to remote server."""
        try:
            client = self._get_client()
            
            # Test ansible is available
            stdin, stdout, stderr = client.exec_command("ansible --version", timeout=10)
            ansible_version = stdout.read().decode("utf-8", errors="replace")
            
            # Check paths exist
            stdin, stdout, stderr = client.exec_command(
                f"ls -la {self.remote_base_path}/playbooks 2>/dev/null | head -20",
                timeout=10
            )
            playbooks_list = stdout.read().decode("utf-8", errors="replace")
            
            return {
                "status": "connected",
                "host": self.host,
                "ansible_version": ansible_version.split("\n")[0] if ansible_version else "unknown",
                "remote_base_path": self.remote_base_path,
                "playbooks_found": bool(playbooks_list.strip())
            }
            
        except Exception as e:
            return {
                "status": "error",
                "host": self.host,
                "error": str(e)
            }
    
    def get_remote_playbooks(self) -> List[str]:
        """Get list of playbooks from remote server."""
        try:
            client = self._get_client()
            cmd = f"ls -d {self.remote_base_path}/playbooks/*/ 2>/dev/null | xargs -n1 basename"
            stdin, stdout, stderr = client.exec_command(cmd, timeout=10)
            output = stdout.read().decode("utf-8", errors="replace")
            return [p.strip() for p in output.split("\n") if p.strip()]
        except Exception:
            return []

    # =========================================================================
    # Remote Filesystem API — used by PlaybookScanner, InventoryParser, etc.
    # =========================================================================

    def remote_path_exists(self, path: str) -> bool:
        """Check if a path exists on the remote server."""
        try:
            client = self._get_client()
            cmd = f"test -e {path} && echo yes || echo no"
            stdin, stdout, stderr = client.exec_command(cmd, timeout=10)
            result = stdout.read().decode().strip() == "yes"
            print(f"[RemoteExecutor] path_exists({path}) = {result}")
            return result
        except Exception as e:
            print(f"[RemoteExecutor] path_exists({path}) ERROR: {e}")
            return False

    def remote_is_dir(self, path: str) -> bool:
        """Check if a path is a directory on the remote server."""
        try:
            client = self._get_client()
            cmd = f"test -d {path} && echo yes || echo no"
            stdin, stdout, stderr = client.exec_command(cmd, timeout=10)
            result = stdout.read().decode().strip() == "yes"
            return result
        except Exception as e:
            print(f"[RemoteExecutor] is_dir({path}) ERROR: {e}")
            return False

    def remote_list_dir(self, path: str) -> List[str]:
        """List directory contents on the remote server."""
        try:
            client = self._get_client()
            cmd = f"ls -1 {path} 2>/dev/null"
            stdin, stdout, stderr = client.exec_command(cmd, timeout=10)
            output = stdout.read().decode("utf-8", errors="replace")
            items = [item.strip() for item in output.split("\n") if item.strip()]
            print(f"[RemoteExecutor] list_dir({path}) = {len(items)} items")
            return items
        except Exception as e:
            print(f"[RemoteExecutor] list_dir({path}) ERROR: {e}")
            return []

    def remote_read_file(self, path: str) -> Optional[str]:
        """Read file contents from the remote server."""
        try:
            client = self._get_client()
            cmd = f"cat {path} 2>/dev/null"
            stdin, stdout, stderr = client.exec_command(cmd, timeout=30)
            content = stdout.read().decode("utf-8", errors="replace")
            print(f"[RemoteExecutor] read_file({path}) = {len(content)} bytes")
            return content
        except Exception as e:
            print(f"[RemoteExecutor] read_file({path}) ERROR: {e}")
            return None

    def remote_glob(self, pattern: str) -> List[str]:
        """Glob pattern match on the remote server, returns full paths."""
        try:
            client = self._get_client()
            cmd = f"ls -d {pattern} 2>/dev/null"
            stdin, stdout, stderr = client.exec_command(cmd, timeout=10)
            output = stdout.read().decode("utf-8", errors="replace")
            return [p.strip() for p in output.split("\n") if p.strip()]
        except Exception:
            return []

    @property
    def playbooks_path(self) -> str:
        """Remote playbooks directory path."""
        return f"{self.remote_base_path}/{self.playbooks_dir}"

    @property
    def roles_path(self) -> str:
        """Remote roles directory path."""
        return f"{self.remote_base_path}/{self.roles_dir}"

    @property
    def inventory_path(self) -> str:
        """Remote inventory file path."""
        return f"{self.remote_base_path}/{self.inventory_file}"

    @property
    def group_vars_path(self) -> str:
        """Remote group vars file path."""
        return f"{self.remote_base_path}/{self.group_vars_file}"

    def get_execution(self, execution_id: str) -> Optional[ExecutionResult]:
        """Get execution result by ID."""
        return self.executions.get(execution_id)
    
    def get_execution_history(self, limit: int = 50) -> List[Dict]:
        """Get recent execution history."""
        sorted_executions = sorted(
            self.executions.values(),
            key=lambda x: x.started_at,
            reverse=True
        )[:limit]
        return [ex.to_dict() for ex in sorted_executions]

    def cancel_execution(self, execution_id: str) -> bool:
        """Cancellation is not currently supported for remote SSH executions."""
        return False

    def get_running_executions(self) -> List[str]:
        """Return currently running remote execution IDs."""
        return list(self._running_executions)
    
    def __del__(self):
        """Cleanup SSH connection."""
        self._close_client()
