"""
Inventory Parser Module.
Parses Ansible INI-style inventory files to extract hosts and groups.
Supports both local filesystem and remote SSH server.
"""

import re
from pathlib import Path
from typing import Dict, List, Optional, TYPE_CHECKING
from dataclasses import dataclass, field

if TYPE_CHECKING:
    from app.core.remote_executor import RemoteExecutor


@dataclass
class Host:
    """Represents an Ansible host."""
    name: str
    variables: Dict[str, str] = field(default_factory=dict)
    
    def __hash__(self):
        return hash(self.name)
    
    def __eq__(self, other):
        if isinstance(other, Host):
            return self.name == other.name
        return False


@dataclass
class HostGroup:
    """Represents an Ansible host group."""
    name: str
    hosts: List[Host] = field(default_factory=list)
    children: List[str] = field(default_factory=list)
    variables: Dict[str, str] = field(default_factory=dict)


class InventoryParser:
    """
    Parses Ansible INI-style inventory files.
    
    Supports:
    - Host definitions with variables
    - Group definitions [groupname]
    - Group children [groupname:children]
    - Group variables [groupname:vars]
    - Local filesystem and remote SSH server
    """
    
    def __init__(self, inventory_path: Path, remote_executor: Optional["RemoteExecutor"] = None):
        self.inventory_path = inventory_path
        self.remote_executor = remote_executor
        self.hosts: Dict[str, Host] = {}
        self.groups: Dict[str, HostGroup] = {}
        self._parse()

    @property
    def is_remote(self) -> bool:
        """Check if parsing remote inventory."""
        return self.remote_executor is not None
    
    def _parse(self) -> None:
        """Parse the inventory file."""
        if self.is_remote:
            content = self._get_remote_content()
        else:
            content = self._get_local_content()
        
        if not content:
            return
        
        self._parse_content(content)

    def _get_local_content(self) -> Optional[str]:
        """Read inventory content from local filesystem."""
        if not self.inventory_path.exists():
            return None
        return self.inventory_path.read_text(encoding="utf-8")

    def _get_remote_content(self) -> Optional[str]:
        """Read inventory content from remote server."""
        try:
            remote_path = self.remote_executor.inventory_path
            print(f"[InventoryParser] Reading remote inventory: {remote_path}")
            content = self.remote_executor.remote_read_file(remote_path)
            if content:
                print(f"[InventoryParser] Got {len(content)} bytes from remote inventory")
            else:
                print(f"[InventoryParser] WARNING: No content from remote inventory")
            return content
        except Exception as e:
            print(f"[InventoryParser] ERROR reading remote inventory: {e}")
            import traceback
            traceback.print_exc()
            return None

    def _parse_content(self, content: str) -> None:
        """Parse inventory content."""
        lines = content.splitlines()
        
        current_section = None
        current_group = None
        section_type = "hosts"  # hosts, children, or vars
        
        # Initialize ungrouped hosts
        self.groups["ungrouped"] = HostGroup(name="ungrouped")
        self.groups["all"] = HostGroup(name="all")
        
        for line in lines:
            line = line.strip()
            
            # Skip empty lines and comments
            if not line or line.startswith("#") or line.startswith(";"):
                continue
            
            # Check for section header
            section_match = re.match(r"^\[([^\]]+)\]$", line)
            if section_match:
                section_name = section_match.group(1)
                
                # Check for special section types
                if ":children" in section_name:
                    group_name = section_name.replace(":children", "")
                    section_type = "children"
                elif ":vars" in section_name:
                    group_name = section_name.replace(":vars", "")
                    section_type = "vars"
                else:
                    group_name = section_name
                    section_type = "hosts"
                
                current_section = group_name
                
                # Create group if it doesn't exist
                if group_name not in self.groups:
                    self.groups[group_name] = HostGroup(name=group_name)
                
                current_group = self.groups[group_name]
                continue
            
            # Process content based on section type
            if current_section is None:
                # Hosts without a group go to ungrouped
                host = self._parse_host_line(line)
                if host:
                    self.hosts[host.name] = host
                    self.groups["ungrouped"].hosts.append(host)
                    self.groups["all"].hosts.append(host)
            elif section_type == "hosts":
                host = self._parse_host_line(line)
                if host:
                    self.hosts[host.name] = host
                    current_group.hosts.append(host)
                    if host not in self.groups["all"].hosts:
                        self.groups["all"].hosts.append(host)
            elif section_type == "children":
                child_group = line.strip()
                if child_group:
                    current_group.children.append(child_group)
            elif section_type == "vars":
                var_match = re.match(r"^(\w+)=(.+)$", line)
                if var_match:
                    var_name, var_value = var_match.groups()
                    current_group.variables[var_name] = var_value
    
    def _parse_host_line(self, line: str) -> Optional[Host]:
        """Parse a host definition line."""
        parts = line.split()
        if not parts:
            return None
        
        hostname = parts[0]
        variables = {}
        
        # Parse host variables
        for part in parts[1:]:
            if "=" in part:
                key, value = part.split("=", 1)
                variables[key] = value
        
        return Host(name=hostname, variables=variables)
    
    def get_all_hosts(self) -> List[Dict[str, str]]:
        """Get all hosts as a list of dictionaries."""
        return [
            {"name": host.name, "variables": host.variables}
            for host in self.hosts.values()
        ]
    
    def get_all_groups(self) -> List[Dict[str, any]]:
        """Get all groups as a list of dictionaries."""
        return [
            {
                "name": group.name,
                "hosts": [h.name for h in group.hosts],
                "children": group.children,
                "host_count": len(group.hosts)
            }
            for group in self.groups.values()
        ]
    
    def get_hosts_in_group(self, group_name: str) -> List[str]:
        """Get all hosts in a specific group."""
        if group_name not in self.groups:
            return []
        
        group = self.groups[group_name]
        hosts = [h.name for h in group.hosts]
        
        # Include hosts from child groups
        for child_name in group.children:
            hosts.extend(self.get_hosts_in_group(child_name))
        
        return list(set(hosts))
    
    def to_dict(self) -> Dict:
        """Convert parsed inventory to dictionary."""
        return {
            "hosts": self.get_all_hosts(),
            "groups": self.get_all_groups()
        }
