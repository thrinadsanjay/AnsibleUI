"""
Inventory Manager API endpoints.
Handles master and playbook-level inventory management with CRUD operations.
"""

import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Any, Optional
from fastapi import Query, APIRouter, HTTPException, Depends
from pydantic import BaseModel, Field

from ..auth.middleware import get_current_user, require_non_guest
from ..config import get_settings
from ..core import inventory_sources as _inv_src

router = APIRouter(prefix="/api/inventory", tags=["inventory-manager"])


# ============================================================================
# Models
# ============================================================================

class InventoryHost(BaseModel):
    """Single host entry."""
    name: str
    ansible_host: Optional[str] = None
    ansible_port: Optional[int] = None
    ansible_user: Optional[str] = None
    ansible_connection: Optional[str] = None
    variables: Dict[str, Any] = Field(default_factory=dict)


class InventoryGroup(BaseModel):
    """Inventory group with hosts and variables."""
    name: str
    hosts: List[str] = Field(default_factory=list)
    children: List[str] = Field(default_factory=list)
    variables: Dict[str, Any] = Field(default_factory=dict)


class InventoryFile(BaseModel):
    """Inventory file info."""
    name: str
    path: str
    type: str  # 'master' or 'playbook'
    playbook_name: Optional[str] = None
    format: str  # 'ini' or 'yaml'
    size: int
    modified: str


class InventoryContent(BaseModel):
    """Full inventory content."""
    file_info: InventoryFile
    raw_content: str
    hosts: List[InventoryHost]
    groups: List[InventoryGroup]
    etag: Optional[str] = None          # content hash; send back as expected_etag when saving


class SaveInventoryRequest(BaseModel):
    """Request to save inventory."""
    content: str = Field(..., max_length=2 * 1024 * 1024)
    format: str = "ini"  # 'ini' or 'yaml'
    # When set, the save is refused (409) if the file changed since it was read.
    expected_etag: Optional[str] = Field(None, max_length=64)


class AddHostRequest(BaseModel):
    """Request to add a host."""
    name: str
    group: str = "ungrouped"
    ansible_host: Optional[str] = None
    ansible_port: Optional[int] = None
    ansible_user: Optional[str] = None
    ansible_connection: Optional[str] = None
    variables: Dict[str, Any] = Field(default_factory=dict)


class AddGroupRequest(BaseModel):
    """Request to add a group."""
    name: str
    hosts: List[str] = Field(default_factory=list)
    children: List[str] = Field(default_factory=list)
    variables: Dict[str, Any] = Field(default_factory=dict)


class UpdateHostRequest(BaseModel):
    """Request to update a host."""
    new_name: Optional[str] = None
    group: Optional[str] = None
    ansible_host: Optional[str] = None
    ansible_port: Optional[int] = None
    ansible_user: Optional[str] = None
    ansible_connection: Optional[str] = None
    variables: Optional[Dict[str, Any]] = None


# ============================================================================
# Helper Functions
# ============================================================================

def get_master_inventory_path() -> Path:
    """Get the master inventory path."""
    settings = get_settings()
    inventory_dir = settings.base_dir / "inventory"
    
    # Check for common inventory file names
    candidates = [
        inventory_dir / "inventory.ini",
        inventory_dir / "inventory.yml",
        inventory_dir / "inventory.yaml",
        inventory_dir / "hosts",
        inventory_dir / "hosts.ini",
    ]
    
    for path in candidates:
        if path.exists():
            return path
    
    # Default to inventory.ini
    return inventory_dir / "inventory.ini"


def get_playbook_inventory_path(playbook_name: str) -> Optional[Path]:
    """Get playbook-level inventory path if exists."""
    settings = get_settings()
    playbook_dir = settings.playbooks_path / playbook_name
    
    candidates = [
        playbook_dir / "inventory.ini",
        playbook_dir / "inventory.yml",
        playbook_dir / "inventory.yaml",
        playbook_dir / "hosts",
    ]
    
    for path in candidates:
        if path.exists():
            return path
    
    return None


def detect_inventory_format(path: Path) -> str:
    """Detect if inventory is INI or YAML format."""
    if path.suffix in ['.yml', '.yaml']:
        return 'yaml'
    
    # Check content
    try:
        content = path.read_text()
        if content.strip().startswith(('all:', '---', 'ungrouped:')):
            return 'yaml'
    except:
        pass
    
    return 'ini'


def parse_ini_inventory(content: str) -> tuple[List[InventoryHost], List[InventoryGroup]]:
    """Parse INI format inventory."""
    hosts = []
    groups = []
    host_dict = {}
    group_dict = {}
    
    current_section = None
    current_section_type = None  # 'hosts', 'vars', 'children'
    
    lines = content.split('\n')
    
    for line in lines:
        line = line.strip()
        
        # Skip empty lines and comments
        if not line or line.startswith('#') or line.startswith(';'):
            continue
        
        # Check for section header
        section_match = re.match(r'\[([^\]]+)\]', line)
        if section_match:
            section_full = section_match.group(1)
            
            if ':vars' in section_full:
                current_section = section_full.replace(':vars', '')
                current_section_type = 'vars'
            elif ':children' in section_full:
                current_section = section_full.replace(':children', '')
                current_section_type = 'children'
            else:
                current_section = section_full
                current_section_type = 'hosts'
            
            # Initialize group if needed
            if current_section not in group_dict:
                group_dict[current_section] = {
                    'name': current_section,
                    'hosts': [],
                    'children': [],
                    'variables': {}
                }
            continue
        
        # Parse content based on section type
        if current_section_type == 'hosts':
            # Parse host line: hostname ansible_host=x.x.x.x var=value
            parts = line.split()
            if parts:
                hostname = parts[0]
                host_vars = {}
                
                for part in parts[1:]:
                    if '=' in part:
                        key, value = part.split('=', 1)
                        host_vars[key] = value
                
                if hostname not in host_dict:
                    host_dict[hostname] = {
                        'name': hostname,
                        'ansible_host': host_vars.pop('ansible_host', None),
                        'ansible_port': int(host_vars.pop('ansible_port', 0)) or None,
                        'ansible_user': host_vars.pop('ansible_user', None),
                        'ansible_connection': host_vars.pop('ansible_connection', None),
                        'variables': host_vars
                    }
                else:
                    # Merge variables
                    host_dict[hostname]['variables'].update(host_vars)
                
                if current_section:
                    group_dict[current_section]['hosts'].append(hostname)
        
        elif current_section_type == 'vars':
            # Parse variable: key=value
            if '=' in line:
                key, value = line.split('=', 1)
                group_dict[current_section]['variables'][key.strip()] = value.strip()
        
        elif current_section_type == 'children':
            # Parse child group name
            group_dict[current_section]['children'].append(line)
    
    # Convert to model lists
    hosts = [InventoryHost(**h) for h in host_dict.values()]
    groups = [InventoryGroup(**g) for g in group_dict.values()]
    
    return hosts, groups


def generate_ini_inventory(hosts: List[InventoryHost], groups: List[InventoryGroup]) -> str:
    """Generate INI format inventory content."""
    lines = []
    lines.append("# Ansible Inventory File")
    lines.append(f"# Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append("")
    
    # Track which hosts are in groups
    grouped_hosts = set()
    for group in groups:
        grouped_hosts.update(group.hosts)
    
    # Add ungrouped hosts first
    ungrouped = [h for h in hosts if h.name not in grouped_hosts]
    if ungrouped:
        lines.append("[ungrouped]")
        for host in ungrouped:
            lines.append(_format_host_line(host))
        lines.append("")
    
    # Add groups
    for group in groups:
        if group.name == 'ungrouped':
            continue
            
        # Group hosts
        lines.append(f"[{group.name}]")
        for hostname in group.hosts:
            host = next((h for h in hosts if h.name == hostname), None)
            if host:
                lines.append(_format_host_line(host))
            else:
                lines.append(hostname)
        lines.append("")
        
        # Group variables
        if group.variables:
            lines.append(f"[{group.name}:vars]")
            for key, value in group.variables.items():
                lines.append(f"{key}={value}")
            lines.append("")
        
        # Group children
        if group.children:
            lines.append(f"[{group.name}:children]")
            for child in group.children:
                lines.append(child)
            lines.append("")
    
    return '\n'.join(lines)


def _format_host_line(host: InventoryHost) -> str:
    """Format a single host line for INI inventory."""
    parts = [host.name]
    
    if host.ansible_host:
        parts.append(f"ansible_host={host.ansible_host}")
    if host.ansible_port:
        parts.append(f"ansible_port={host.ansible_port}")
    if host.ansible_user:
        parts.append(f"ansible_user={host.ansible_user}")
    if host.ansible_connection:
        parts.append(f"ansible_connection={host.ansible_connection}")
    
    for key, value in host.variables.items():
        parts.append(f"{key}={value}")
    
    return ' '.join(parts)


def parse_yaml_inventory(content: str) -> tuple[List[InventoryHost], List[InventoryGroup]]:
    """Hosts and groups of a YAML inventory (read-only view in the Inventory Manager)."""
    import yaml
    from ..core import inventory_sources as _src
    try:
        data = yaml.safe_load(content) or {}
    except yaml.YAMLError:
        return [], []
    if not isinstance(data, dict):
        return [], []
    details: Dict[str, Any] = {}
    names, groups = _src.parse_yaml(data, details)
    host_vars = details.get("host_vars", {})
    hosts = []
    for n in names:
        v = {k: str(val) for k, val in (host_vars.get(n) or {}).items() if not isinstance(val, (dict, list))}
        port = v.pop("ansible_port", None)
        hosts.append(InventoryHost(
            name=n, ansible_host=v.pop("ansible_host", None),
            ansible_port=int(port) if port and str(port).isdigit() else None,
            ansible_user=v.pop("ansible_user", None), ansible_connection=v.pop("ansible_connection", None),
            variables=v))
    gvars = details.get("group_vars", {})
    out_groups = [InventoryGroup(name=g, hosts=info["hosts"], children=info["children"],
                                 variables={k: str(val) for k, val in (gvars.get(g) or {}).items()
                                            if not isinstance(val, (dict, list))})
                  for g, info in groups.items()]
    return hosts, out_groups


def _check_save(path: Optional[Path], request: "SaveInventoryRequest") -> None:
    """Refuse stale or invalid saves before anything is written."""
    from ..core import inventory_sources as _src
    if request.expected_etag and path and path.exists():
        current = _src.content_etag(path.read_text())
        if current != request.expected_etag:
            raise HTTPException(status_code=409, detail={
                "message": "The inventory was changed by someone else since you opened it. Reload to see the latest version.",
                "etag": current})
    fmt = "yaml" if request.format == "yaml" else "ini"
    errors = _src.validate(request.content, fmt)
    if errors:
        raise HTTPException(status_code=400, detail={
            "message": f"Inventory has {len(errors)} syntax error{'s' if len(errors) != 1 else ''}",
            "errors": errors[:50]})


def _refresh_master_parser() -> None:
    """Keep the cached master inventory (used by the playbook page) in step with saves."""
    try:
        from . import inventory as _inv_api
        from ..core import InventoryParser
        if isinstance(_inv_api.parser, InventoryParser):
            _inv_api.parser = InventoryParser(get_settings().inventory_path)
    except Exception:       # a stale cache must never fail the save
        pass


def backup_file(path: Path) -> Path:
    """Create a backup of a file."""
    if path.exists():
        backup_dir = path.parent / ".backups"
        backup_dir.mkdir(exist_ok=True)
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = backup_dir / f"{path.stem}_{timestamp}{path.suffix}"
        shutil.copy2(path, backup_path)
        return backup_path
    return None


# ============================================================================
# API Endpoints
# ============================================================================

@router.get("/master", response_model=InventoryContent)
async def get_master_inventory(user: str = Depends(get_current_user)):
    """Get the master inventory content."""
    path = get_master_inventory_path()
    
    if not path.exists():
        # Create empty inventory
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Master Inventory\n[all]\n")
    
    content = path.read_text()
    fmt = detect_inventory_format(path)
    
    if fmt == 'ini':
        hosts, groups = parse_ini_inventory(content)
    else:
        hosts, groups = parse_yaml_inventory(content)
    
    stat = path.stat()
    
    return InventoryContent(
        etag=_inv_src.content_etag(content),
        file_info=InventoryFile(
            name=path.name,
            path=str(path),
            type='master',
            playbook_name=None,
            format=fmt,
            size=stat.st_size,
            modified=datetime.fromtimestamp(stat.st_mtime).isoformat()
        ),
        raw_content=content,
        hosts=hosts,
        groups=groups
    )


@router.post("/master")
async def save_master_inventory(
    request: SaveInventoryRequest,
    user: str = Depends(require_non_guest)
):
    """Save the master inventory."""
    path = get_master_inventory_path()
    _check_save(path, request)
    
    # Backup before saving
    backup_file(path)
    
    # Ensure directory exists
    path.parent.mkdir(parents=True, exist_ok=True)
    
    # Save content
    path.write_text(request.content)
    _refresh_master_parser()
    
    return {"status": "success", "message": "Master inventory saved", "path": str(path),
            "etag": _inv_src.content_etag(request.content)}


@router.get("/playbooks", response_model=List[InventoryFile])
async def list_playbook_inventories(user: str = Depends(get_current_user)):
    """List all playbooks that have local inventories."""
    settings = get_settings()
    inventories = []
    
    if not settings.playbooks_path.exists():
        return []
    
    for playbook_dir in settings.playbooks_path.iterdir():
        # hidden / "_archived" folders are skipped, like the playbook scanner does
        if not playbook_dir.is_dir() or playbook_dir.name.startswith((".", "_")):
            continue
        
        inv_path = get_playbook_inventory_path(playbook_dir.name)
        if inv_path:
            stat = inv_path.stat()
            inventories.append(InventoryFile(
                name=inv_path.name,
                path=str(inv_path),
                type='playbook',
                playbook_name=playbook_dir.name,
                format=detect_inventory_format(inv_path),
                size=stat.st_size,
                modified=datetime.fromtimestamp(stat.st_mtime).isoformat()
            ))
    
    return inventories


@router.get("/playbook/{playbook_name}", response_model=InventoryContent)
async def get_playbook_inventory(
    playbook_name: str,
    user: str = Depends(get_current_user)
):
    """Get a playbook's local inventory."""
    settings = get_settings()
    playbook_dir = settings.playbooks_path / playbook_name
    
    if not playbook_dir.exists():
        raise HTTPException(status_code=404, detail=f"Playbook '{playbook_name}' not found")
    
    path = get_playbook_inventory_path(playbook_name)
    
    if not path:
        # Return empty inventory template
        return InventoryContent(
            file_info=InventoryFile(
                name="inventory.ini",
                path=str(playbook_dir / "inventory.ini"),
                type='playbook',
                playbook_name=playbook_name,
                format='ini',
                size=0,
                modified=datetime.now().isoformat()
            ),
            raw_content="",
            hosts=[],
            groups=[],
            etag=None
        )
    
    content = path.read_text()
    fmt = detect_inventory_format(path)
    
    if fmt == 'ini':
        hosts, groups = parse_ini_inventory(content)
    else:
        hosts, groups = parse_yaml_inventory(content)
    
    stat = path.stat()
    
    return InventoryContent(
        etag=_inv_src.content_etag(content),
        file_info=InventoryFile(
            name=path.name,
            path=str(path),
            type='playbook',
            playbook_name=playbook_name,
            format=fmt,
            size=stat.st_size,
            modified=datetime.fromtimestamp(stat.st_mtime).isoformat()
        ),
        raw_content=content,
        hosts=hosts,
        groups=groups
    )


@router.post("/playbook/{playbook_name}")
async def save_playbook_inventory(
    playbook_name: str,
    request: SaveInventoryRequest,
    user: str = Depends(require_non_guest)
):
    """Save a playbook's local inventory."""
    settings = get_settings()
    playbook_dir = settings.playbooks_path / playbook_name
    
    if not playbook_dir.exists():
        raise HTTPException(status_code=404, detail=f"Playbook '{playbook_name}' not found")
    
    # Determine file extension
    ext = '.yml' if request.format == 'yaml' else '.ini'
    path = playbook_dir / f"inventory{ext}"
    
    # Backup if exists
    existing_path = get_playbook_inventory_path(playbook_name)
    _check_save(existing_path, request)
    if existing_path:
        backup_file(existing_path)
        # Remove old file if format changed
        if existing_path != path:
            existing_path.unlink()
    
    # Save content
    path.write_text(request.content)
    
    return {"status": "success", "message": f"Playbook inventory saved", "path": str(path),
            "etag": _inv_src.content_etag(request.content)}


@router.delete("/playbook/{playbook_name}")
async def delete_playbook_inventory(
    playbook_name: str,
    user: str = Depends(require_non_guest)
):
    """Delete a playbook's local inventory."""
    path = get_playbook_inventory_path(playbook_name)
    
    if not path:
        raise HTTPException(status_code=404, detail="Playbook inventory not found")
    
    # Backup before deleting
    backup_file(path)
    path.unlink()
    
    return {"status": "success", "message": "Playbook inventory deleted"}


# ============================================================================
# Host Management Endpoints
# ============================================================================

@router.post("/master/host")
async def add_host_to_master(
    request: AddHostRequest,
    user: str = Depends(require_non_guest)
):
    """Add a host to master inventory."""
    path = get_master_inventory_path()
    
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"[{request.group}]\n")
    
    content = path.read_text()
    hosts, groups = parse_ini_inventory(content)
    
    # Check if host already exists
    if any(h.name == request.name for h in hosts):
        raise HTTPException(status_code=400, detail=f"Host '{request.name}' already exists")
    
    # Add host
    # Localhost must always use local connection — never SSH
    _local_names = {'localhost', '127.0.0.1', '::1'}
    effective_connection = request.ansible_connection
    if request.name in _local_names and not effective_connection:
        effective_connection = 'local'

    new_host = InventoryHost(
        name=request.name,
        ansible_host=request.ansible_host,
        ansible_port=request.ansible_port,
        ansible_user=request.ansible_user,
        ansible_connection=effective_connection,
        variables=request.variables
    )
    hosts.append(new_host)
    
    # Ensure group exists and add host to it
    group = next((g for g in groups if g.name == request.group), None)
    if not group:
        group = InventoryGroup(name=request.group, hosts=[])
        groups.append(group)
    
    if request.name not in group.hosts:
        group.hosts.append(request.name)
    
    # Generate and save
    backup_file(path)
    new_content = generate_ini_inventory(hosts, groups)
    path.write_text(new_content)
    
    return {"status": "success", "message": f"Host '{request.name}' added to group '{request.group}'"}


@router.delete("/master/host/{hostname}")
async def remove_host_from_master(
    hostname: str,
    user: str = Depends(require_non_guest)
):
    """Remove a host from master inventory."""
    path = get_master_inventory_path()
    
    if not path.exists():
        raise HTTPException(status_code=404, detail="Master inventory not found")
    
    content = path.read_text()
    hosts, groups = parse_ini_inventory(content)
    
    # Find and remove host
    host_found = False
    hosts = [h for h in hosts if h.name != hostname or not (host_found := True)]
    
    if not host_found:
        raise HTTPException(status_code=404, detail=f"Host '{hostname}' not found")
    
    # Remove from all groups
    for group in groups:
        if hostname in group.hosts:
            group.hosts.remove(hostname)
    
    # Generate and save
    backup_file(path)
    new_content = generate_ini_inventory(hosts, groups)
    path.write_text(new_content)
    
    return {"status": "success", "message": f"Host '{hostname}' removed"}


@router.put("/master/host/{hostname}")
async def update_host_in_master(
    hostname: str,
    request: UpdateHostRequest,
    user: str = Depends(require_non_guest)
):
    """Update a host in master inventory."""
    path = get_master_inventory_path()
    
    if not path.exists():
        raise HTTPException(status_code=404, detail="Master inventory not found")
    
    content = path.read_text()
    hosts, groups = parse_ini_inventory(content)
    
    # Find host
    host = next((h for h in hosts if h.name == hostname), None)
    if not host:
        raise HTTPException(status_code=404, detail=f"Host '{hostname}' not found")
    
    # Update fields
    if request.new_name:
        # Update name in groups
        for group in groups:
            if hostname in group.hosts:
                group.hosts = [request.new_name if h == hostname else h for h in group.hosts]
        host.name = request.new_name
    
    if request.ansible_host is not None:
        host.ansible_host = request.ansible_host or None
    if request.ansible_port is not None:
        host.ansible_port = request.ansible_port or None
    if request.ansible_user is not None:
        host.ansible_user = request.ansible_user or None
    if request.ansible_connection is not None:
        host.ansible_connection = request.ansible_connection or None
    if request.variables is not None:
        host.variables = request.variables
    
    # Handle group change
    if request.group:
        # Remove from current groups
        for group in groups:
            if hostname in group.hosts:
                group.hosts.remove(hostname)
            if request.new_name and request.new_name in group.hosts:
                group.hosts.remove(request.new_name)
        
        # Add to new group
        target_group = next((g for g in groups if g.name == request.group), None)
        if not target_group:
            target_group = InventoryGroup(name=request.group, hosts=[])
            groups.append(target_group)
        
        target_group.hosts.append(request.new_name or hostname)
    
    # Generate and save
    backup_file(path)
    new_content = generate_ini_inventory(hosts, groups)
    path.write_text(new_content)
    
    return {"status": "success", "message": f"Host '{hostname}' updated"}


# ============================================================================
# Group Management Endpoints
# ============================================================================

@router.post("/master/group")
async def add_group_to_master(
    request: AddGroupRequest,
    user: str = Depends(require_non_guest)
):
    """Add a group to master inventory."""
    path = get_master_inventory_path()
    
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")
    
    content = path.read_text()
    hosts, groups = parse_ini_inventory(content)
    
    # Check if group exists
    if any(g.name == request.name for g in groups):
        raise HTTPException(status_code=400, detail=f"Group '{request.name}' already exists")
    
    # Add group
    new_group = InventoryGroup(
        name=request.name,
        hosts=request.hosts,
        children=request.children,
        variables=request.variables
    )
    groups.append(new_group)
    
    # Generate and save
    backup_file(path)
    new_content = generate_ini_inventory(hosts, groups)
    path.write_text(new_content)
    
    return {"status": "success", "message": f"Group '{request.name}' added"}


@router.delete("/master/group/{group_name}")
async def remove_group_from_master(
    group_name: str,
    remove_hosts: bool = False,
    user: str = Depends(require_non_guest)
):
    """Remove a group from master inventory."""
    path = get_master_inventory_path()
    
    if not path.exists():
        raise HTTPException(status_code=404, detail="Master inventory not found")
    
    content = path.read_text()
    hosts, groups = parse_ini_inventory(content)
    
    # Find group
    group = next((g for g in groups if g.name == group_name), None)
    if not group:
        raise HTTPException(status_code=404, detail=f"Group '{group_name}' not found")
    
    # Remove hosts if requested
    if remove_hosts:
        hosts_to_remove = set(group.hosts)
        hosts = [h for h in hosts if h.name not in hosts_to_remove]
    
    # Remove group
    groups = [g for g in groups if g.name != group_name]
    
    # Remove from parent groups' children
    for g in groups:
        if group_name in g.children:
            g.children.remove(group_name)
    
    # Generate and save
    backup_file(path)
    new_content = generate_ini_inventory(hosts, groups)
    path.write_text(new_content)
    
    return {"status": "success", "message": f"Group '{group_name}' removed"}


@router.put("/master/group/{group_name}")
async def update_group_in_master(
    group_name: str,
    request: AddGroupRequest,
    user: str = Depends(require_non_guest)
):
    """Update a group in master inventory."""
    path = get_master_inventory_path()
    
    if not path.exists():
        raise HTTPException(status_code=404, detail="Master inventory not found")
    
    content = path.read_text()
    hosts, groups = parse_ini_inventory(content)
    
    # Find group
    group = next((g for g in groups if g.name == group_name), None)
    if not group:
        raise HTTPException(status_code=404, detail=f"Group '{group_name}' not found")
    
    # Update group (rename if different)
    old_name = group.name
    group.name = request.name
    group.hosts = request.hosts
    group.children = request.children
    group.variables = request.variables
    
    # Update references in children
    if old_name != request.name:
        for g in groups:
            if old_name in g.children:
                g.children = [request.name if c == old_name else c for c in g.children]
    
    # Generate and save
    backup_file(path)
    new_content = generate_ini_inventory(hosts, groups)
    path.write_text(new_content)
    
    return {"status": "success", "message": f"Group '{group_name}' updated"}


@router.get("/master/groups", response_model=List[str])
async def list_master_groups(user: str = Depends(get_current_user)):
    """List all group names in master inventory."""
    path = get_master_inventory_path()
    
    if not path.exists():
        return []
    
    content = path.read_text()
    _, groups = parse_ini_inventory(content)
    
    return [g.name for g in groups]


@router.get("/master/hosts", response_model=List[str])
async def list_master_hosts(user: str = Depends(get_current_user)):
    """List all host names in master inventory."""
    path = get_master_inventory_path()
    
    if not path.exists():
        return []
    
    content = path.read_text()
    hosts, _ = parse_ini_inventory(content)
    
    return [h.name for h in hosts]


# ── Inventory sources for the playbook page (Run Settings) ───────────────────


def _playbook_dir_or_404(playbook_name: str) -> Path:
    settings = get_settings()
    playbook_dir = (settings.playbooks_path / playbook_name).resolve()
    if playbook_dir.parent != settings.playbooks_path.resolve() or not playbook_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Playbook '{playbook_name}' not found")
    return playbook_dir


@router.get("/sources/{playbook_name}")
async def list_inventory_sources(playbook_name: str, user: str = Depends(get_current_user)):
    """Inventory files (INI/YAML) found in the playbook directory and next to the master inventory."""
    playbook_dir = _playbook_dir_or_404(playbook_name)
    settings = get_settings()
    result = _inv_src.sources_for(playbook_dir, settings.inventory_path)
    result["playbook_root"] = str(playbook_dir)
    result["master_root"] = str(_inv_src.master_root(settings.inventory_path))

    def short(p: Path) -> str:          # folder shown next to the file list, relative to BASE_PATH
        try:
            return p.resolve().relative_to(settings.base_dir.resolve()).as_posix() or "."
        except ValueError:
            return p.name
    result["playbook_label"] = short(playbook_dir)
    result["master_label"] = short(_inv_src.master_root(settings.inventory_path))
    return result


@router.get("/sources/{playbook_name}/parsed")
async def parse_inventory_source(
    playbook_name: str,
    source: str = Query("playbook", pattern="^(playbook|master)$"),
    file: str = Query(..., max_length=300),
    user: str = Depends(get_current_user),
):
    """Hosts and groups of one discovered inventory file."""
    playbook_dir = _playbook_dir_or_404(playbook_name)
    path = _inv_src.resolve(playbook_dir, get_settings().inventory_path, source, file)
    if path is None:
        raise HTTPException(status_code=404, detail="Inventory file not found")
    return {"source": source, "file": file, "path": str(path), **_inv_src.parsed(path)}


# ── Playbooks that target a group or host (warn before deleting it) ──────────

_HOST_PATTERN_SPLIT = re.compile(r"[,:]")


def _play_targets(path: Path) -> List[str]:
    import yaml
    try:
        if path.stat().st_size > 512 * 1024:
            return []
        data = yaml.safe_load(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return []
    out: List[str] = []
    for play in data if isinstance(data, list) else []:
        hosts = play.get("hosts") if isinstance(play, dict) else None
        for item in hosts if isinstance(hosts, list) else [hosts]:
            if isinstance(item, str) and "{{" not in item:
                out += [t.strip().lstrip("!&") for t in _HOST_PATTERN_SPLIT.split(item) if t.strip()]
    return out


@router.get("/references")
async def inventory_references(
    name: str = Query(..., min_length=1, max_length=200),
    user: str = Depends(get_current_user),
):
    """Playbooks whose plays name *name* in `hosts:` (top-level .yml files of each playbook)."""
    settings = get_settings()
    found: List[Dict[str, str]] = []
    root = settings.playbooks_path
    if root.is_dir():
        for pb in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))):
            for f in sorted(pb.glob("*.y*ml")):
                if f.suffix in (".yml", ".yaml") and name in _play_targets(f):
                    found.append({"playbook": pb.name, "file": f.name})
    return {"name": name, "references": found}
