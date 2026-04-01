"""
Playbook Executor Module.
Handles safe execution of Ansible playbooks using subprocess.
"""

import asyncio
import json
import subprocess
import shlex
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, field
from enum import Enum


class ExecutionStatus(str, Enum):
    """Execution status enumeration."""
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class ExecutionResult:
    """Represents the result of a playbook execution."""
    execution_id: str
    playbook_name: str
    status: ExecutionStatus
    started_at: datetime
    finished_at: Optional[datetime] = None
    stdout: str = ""
    stderr: str = ""
    return_code: Optional[int] = None
    hosts: List[str] = field(default_factory=list)
    extra_vars: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict:
        """Convert to dictionary for JSON serialization."""
        return {
            "execution_id": self.execution_id,
            "playbook_name": self.playbook_name,
            "status": self.status.value,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "return_code": self.return_code,
            "hosts": self.hosts,
            "extra_vars": self.extra_vars,
            "duration": self._calculate_duration()
        }
    
    def _calculate_duration(self) -> Optional[float]:
        """Calculate execution duration in seconds."""
        if self.finished_at and self.started_at:
            return (self.finished_at - self.started_at).total_seconds()
        return None


class PlaybookExecutor:
    """
    Executes Ansible playbooks safely using subprocess.
    
    Features:
    - Async execution support
    - Execution history tracking
    - Safe argument handling
    - Timeout support
    """
    
    def __init__(
        self,
        playbooks_dir: Path,
        inventory_path: Path,
        timeout: int = 300
    ):
        self.playbooks_dir = playbooks_dir
        self.inventory_path = inventory_path
        self.timeout = timeout
        self.executions: Dict[str, ExecutionResult] = {}
        self._running_processes: Dict[str, subprocess.Popen] = {}
    
    def _build_command(
        self,
        playbook_path: Path,
        hosts: Optional[List[str]] = None,
        group: Optional[str] = None,
        extra_vars: Optional[Dict[str, Any]] = None,
        check_mode: bool = False,
        verbose: int = 0,
        inventory_override: Optional[Path] = None
    ) -> List[str]:
        """Build the ansible-playbook command."""
        # Use inventory override if provided, otherwise use default
        inventory_to_use = inventory_override if inventory_override else self.inventory_path
        
        cmd = [
            "ansible-playbook",
            "-i", str(inventory_to_use),
            str(playbook_path)
        ]
        
        # Add limit for specific hosts or group
        if hosts:
            cmd.extend(["--limit", ",".join(hosts)])
        elif group:
            cmd.extend(["--limit", group])
        
        # Add extra vars as JSON
        if extra_vars:
            # Filter out empty values
            filtered_vars = {k: v for k, v in extra_vars.items() if v is not None and v != ""}
            if filtered_vars:
                cmd.extend(["--extra-vars", json.dumps(filtered_vars)])
        
        # Add check mode (dry-run)
        if check_mode:
            cmd.append("--check")
        
        # Add verbosity
        if verbose > 0:
            cmd.append("-" + "v" * min(verbose, 4))
        
        return cmd
    
    async def execute(
        self,
        playbook_name: str,
        playbook_file: str = "main.yml",
        hosts: Optional[List[str]] = None,
        group: Optional[str] = None,
        extra_vars: Optional[Dict[str, Any]] = None,
        check_mode: bool = False,
        verbose: int = 0,
        use_master_inventory: bool = False
    ) -> ExecutionResult:
        """
        Execute an Ansible playbook asynchronously.
        
        Args:
            playbook_name: Name of the playbook directory
            playbook_file: Specific playbook file to run (default: main.yml)
            hosts: List of specific hosts to target
            group: Group name to target (alternative to hosts)
            extra_vars: Extra variables to pass to the playbook
            check_mode: Run in check/dry-run mode
            verbose: Verbosity level (0-4)
            use_master_inventory: If True, use master inventory; otherwise use playbook's local inventory if exists
        
        Returns:
            ExecutionResult with execution details
        """
        execution_id = str(uuid.uuid4())[:8]
        
        # Validate playbook path
        playbook_dir = self.playbooks_dir / playbook_name
        playbook_path = playbook_dir / playbook_file
        
        if not playbook_path.exists():
            result = ExecutionResult(
                execution_id=execution_id,
                playbook_name=playbook_name,
                status=ExecutionStatus.FAILED,
                started_at=datetime.now(),
                finished_at=datetime.now(),
                stderr=f"Playbook file not found: {playbook_path}",
                return_code=-1,
                hosts=hosts or [],
                extra_vars=extra_vars or {}
            )
            self.executions[execution_id] = result
            return result
        
        # Determine inventory to use
        inventory_override = None
        if not use_master_inventory:
            # Check for playbook-local inventory files
            local_inventory_candidates = [
                playbook_dir / "inventory.ini",
                playbook_dir / "inventory.yml",
                playbook_dir / "inventory.yaml",
                playbook_dir / "hosts",
                playbook_dir / "inventory"
            ]
            for inv_path in local_inventory_candidates:
                if inv_path.exists():
                    inventory_override = inv_path
                    break
        
        # Build command
        cmd = self._build_command(
            playbook_path=playbook_path,
            hosts=hosts,
            group=group,
            extra_vars=extra_vars,
            check_mode=check_mode,
            verbose=verbose,
            inventory_override=inventory_override
        )
        
        # Create execution result
        result = ExecutionResult(
            execution_id=execution_id,
            playbook_name=playbook_name,
            status=ExecutionStatus.RUNNING,
            started_at=datetime.now(),
            hosts=hosts or ([group] if group else []),
            extra_vars=extra_vars or {}
        )
        self.executions[execution_id] = result
        
        try:
            # Run the command
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(playbook_dir)
            )
            
            # Track the running process
            self._running_processes[execution_id] = process
            
            try:
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(),
                    timeout=self.timeout
                )
                
                result.stdout = stdout.decode("utf-8", errors="replace")
                result.stderr = stderr.decode("utf-8", errors="replace")
                result.return_code = process.returncode
                
                # Check if it was cancelled
                if result.status == ExecutionStatus.CANCELLED:
                    result.stderr += "\n\n*** Execution cancelled by user ***"
                else:
                    result.status = (
                        ExecutionStatus.SUCCESS if process.returncode == 0 
                        else ExecutionStatus.FAILED
                    )
                
            except asyncio.TimeoutError:
                process.kill()
                await process.communicate()
                result.status = ExecutionStatus.FAILED
                result.stderr = f"Execution timed out after {self.timeout} seconds"
                result.return_code = -1
                
        except Exception as e:
            result.status = ExecutionStatus.FAILED
            result.stderr = f"Execution error: {str(e)}"
            result.return_code = -1
        
        finally:
            result.finished_at = datetime.now()
            # Clean up running process tracking
            if execution_id in self._running_processes:
                del self._running_processes[execution_id]
        
        return result
    
    def cancel_execution(self, execution_id: str) -> bool:
        """
        Cancel a running execution.
        
        Args:
            execution_id: ID of the execution to cancel
            
        Returns:
            True if cancellation was successful, False otherwise
        """
        if execution_id not in self._running_processes:
            return False
        
        process = self._running_processes[execution_id]
        
        # Update status
        if execution_id in self.executions:
            self.executions[execution_id].status = ExecutionStatus.CANCELLED
        
        try:
            # Try graceful termination first
            process.terminate()
            return True
        except Exception:
            try:
                # Force kill if terminate fails
                process.kill()
                return True
            except Exception:
                return False
    
    def get_running_executions(self) -> List[str]:
        """Get list of currently running execution IDs."""
        return list(self._running_processes.keys())

    def execute_sync(
        self,
        playbook_name: str,
        playbook_file: str = "main.yml",
        hosts: Optional[List[str]] = None,
        group: Optional[str] = None,
        extra_vars: Optional[Dict[str, Any]] = None,
        check_mode: bool = False,
        verbose: int = 0
    ) -> ExecutionResult:
        """
        Execute an Ansible playbook synchronously.
        
        This is a blocking operation - use execute() for async execution.
        """
        execution_id = str(uuid.uuid4())[:8]
        
        # Validate playbook path
        playbook_dir = self.playbooks_dir / playbook_name
        playbook_path = playbook_dir / playbook_file
        
        if not playbook_path.exists():
            result = ExecutionResult(
                execution_id=execution_id,
                playbook_name=playbook_name,
                status=ExecutionStatus.FAILED,
                started_at=datetime.now(),
                finished_at=datetime.now(),
                stderr=f"Playbook file not found: {playbook_path}",
                return_code=-1,
                hosts=hosts or [],
                extra_vars=extra_vars or {}
            )
            self.executions[execution_id] = result
            return result
        
        # Build command
        cmd = self._build_command(
            playbook_path=playbook_path,
            hosts=hosts,
            group=group,
            extra_vars=extra_vars,
            check_mode=check_mode,
            verbose=verbose
        )
        
        # Create execution result
        result = ExecutionResult(
            execution_id=execution_id,
            playbook_name=playbook_name,
            status=ExecutionStatus.RUNNING,
            started_at=datetime.now(),
            hosts=hosts or ([group] if group else []),
            extra_vars=extra_vars or {}
        )
        self.executions[execution_id] = result
        
        try:
            process = subprocess.run(
                cmd,
                capture_output=True,
                timeout=self.timeout,
                cwd=str(playbook_dir)
            )
            
            result.stdout = process.stdout.decode("utf-8", errors="replace")
            result.stderr = process.stderr.decode("utf-8", errors="replace")
            result.return_code = process.returncode
            result.status = (
                ExecutionStatus.SUCCESS if process.returncode == 0 
                else ExecutionStatus.FAILED
            )
            
        except subprocess.TimeoutExpired:
            result.status = ExecutionStatus.FAILED
            result.stderr = f"Execution timed out after {self.timeout} seconds"
            result.return_code = -1
            
        except Exception as e:
            result.status = ExecutionStatus.FAILED
            result.stderr = f"Execution error: {str(e)}"
            result.return_code = -1
        
        finally:
            result.finished_at = datetime.now()
        
        return result
    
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
    
    def clear_history(self) -> None:
        """Clear execution history."""
        self.executions.clear()
