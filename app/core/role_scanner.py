"""
Role Scanner Module.
Scans the roles directory to discover available Ansible roles and their metadata.
"""

import yaml
from pathlib import Path
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, field


@dataclass
class RoleVariable:
    """Represents a role variable from defaults or vars."""
    name: str
    default: Optional[Any] = None
    description: Optional[str] = None
    required: bool = False
    
    def to_dict(self) -> Dict:
        """Convert to dictionary for JSON serialization."""
        return {
            "name": self.name,
            "default": self.default,
            "description": self.description,
            "required": self.required
        }


@dataclass
class RoleHandler:
    """Represents a role handler."""
    name: str
    listen: Optional[str] = None
    
    def to_dict(self) -> Dict:
        """Convert to dictionary for JSON serialization."""
        return {
            "name": self.name,
            "listen": self.listen
        }


@dataclass
class RoleTask:
    """Represents a summarized role task."""
    name: str
    module: Optional[str] = None
    
    def to_dict(self) -> Dict:
        """Convert to dictionary for JSON serialization."""
        return {
            "name": self.name,
            "module": self.module
        }


@dataclass
class Role:
    """Represents an Ansible role with its metadata."""
    name: str
    path: Path
    description: Optional[str] = None
    author: Optional[str] = None
    license: Optional[str] = None
    min_ansible_version: Optional[str] = None
    platforms: List[str] = field(default_factory=list)
    dependencies: List[str] = field(default_factory=list)
    variables: List[RoleVariable] = field(default_factory=list)
    handlers: List[RoleHandler] = field(default_factory=list)
    tasks_summary: List[RoleTask] = field(default_factory=list)
    has_templates: bool = False
    has_files: bool = False
    
    def to_dict(self) -> Dict:
        """Convert to dictionary for JSON serialization."""
        return {
            "name": self.name,
            "path": str(self.path),
            "description": self.description,
            "author": self.author,
            "license": self.license,
            "min_ansible_version": self.min_ansible_version,
            "platforms": self.platforms,
            "dependencies": self.dependencies,
            "variables": [v.to_dict() for v in self.variables],
            "handlers": [h.to_dict() for h in self.handlers],
            "tasks_summary": [t.to_dict() for t in self.tasks_summary],
            "has_templates": self.has_templates,
            "has_files": self.has_files
        }


class RoleScanner:
    """
    Scans the roles directory to discover available Ansible roles.
    
    Each subdirectory in the roles folder is treated as a separate role.
    Looks for standard Ansible role structure:
    - meta/main.yml: Role metadata (dependencies, platforms, etc.)
    - defaults/main.yml: Default variables
    - vars/main.yml: Role variables
    - tasks/main.yml: Role tasks
    - handlers/main.yml: Role handlers
    - templates/: Template files
    - files/: Static files
    """
    
    ROLE_SUBDIRS = ["tasks", "handlers", "defaults", "vars", "meta", "templates", "files"]
    MAIN_FILES = ["main.yml", "main.yaml"]
    
    def __init__(self, roles_dir: Path):
        self.roles_dir = roles_dir
        self.roles: Dict[str, Role] = {}
        self._scan()
    
    def _scan(self) -> None:
        """Scan the roles directory for available roles."""
        if not self.roles_dir.exists():
            self.roles_dir.mkdir(parents=True, exist_ok=True)
            return
        
        for item in self.roles_dir.iterdir():
            if item.is_dir() and not item.name.startswith((".", "_")):
                role = self._parse_role_dir(item)
                if role:
                    self.roles[role.name] = role
    
    def _is_valid_role(self, role_dir: Path) -> bool:
        """Check if directory contains a valid Ansible role structure."""
        # A valid role should have at least a tasks directory with main.yml
        tasks_dir = role_dir / "tasks"
        if tasks_dir.exists():
            for main_file in self.MAIN_FILES:
                if (tasks_dir / main_file).exists():
                    return True
        
        # Also check for meta/main.yml as some roles might not have tasks
        meta_dir = role_dir / "meta"
        if meta_dir.exists():
            for main_file in self.MAIN_FILES:
                if (meta_dir / main_file).exists():
                    return True
        
        return False
    
    def _parse_role_dir(self, role_dir: Path) -> Optional[Role]:
        """Parse a role directory."""
        if not self._is_valid_role(role_dir):
            return None
        
        role = Role(
            name=role_dir.name,
            path=role_dir
        )
        
        # Parse meta/main.yml for role metadata
        self._parse_meta(role, role_dir)
        
        # Parse defaults/main.yml for default variables
        self._parse_defaults(role, role_dir)
        
        # Parse vars/main.yml for additional variables
        self._parse_vars(role, role_dir)
        
        # Parse handlers/main.yml
        self._parse_handlers(role, role_dir)
        
        # Parse tasks/main.yml for task summary
        self._parse_tasks(role, role_dir)
        
        # Check for templates and files
        role.has_templates = (role_dir / "templates").exists() and any((role_dir / "templates").iterdir())
        role.has_files = (role_dir / "files").exists() and any((role_dir / "files").iterdir())
        
        return role
    
    def _parse_meta(self, role: Role, role_dir: Path) -> None:
        """Parse the meta/main.yml file for role metadata."""
        meta_path = self._find_main_file(role_dir / "meta")
        if not meta_path:
            return
        
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = yaml.safe_load(f)
            
            if not meta:
                return
            
            galaxy_info = meta.get("galaxy_info", {})
            if galaxy_info:
                role.description = galaxy_info.get("description")
                role.author = galaxy_info.get("author")
                role.license = galaxy_info.get("license")
                role.min_ansible_version = galaxy_info.get("min_ansible_version")
                
                # Parse platforms
                platforms = galaxy_info.get("platforms", [])
                role.platforms = [
                    f"{p.get('name', 'Unknown')} {', '.join(map(str, p.get('versions', [])))}"
                    for p in platforms if isinstance(p, dict)
                ]
            
            # Parse dependencies
            dependencies = meta.get("dependencies", [])
            if dependencies:
                role.dependencies = [
                    d if isinstance(d, str) else d.get("role", d.get("name", str(d)))
                    for d in dependencies
                ]
                
        except Exception as e:
            print(f"Error parsing meta for role {role.name}: {e}")
    
    def _parse_defaults(self, role: Role, role_dir: Path) -> None:
        """Parse the defaults/main.yml file for default variables."""
        defaults_path = self._find_main_file(role_dir / "defaults")
        if not defaults_path:
            return
        
        try:
            with open(defaults_path, "r", encoding="utf-8") as f:
                content = f.read()
                defaults = yaml.safe_load(content)
            
            if not defaults or not isinstance(defaults, dict):
                return
            
            # Also try to extract comments as descriptions
            lines = content.split("\n")
            comments = {}
            current_comment = []
            
            for line in lines:
                stripped = line.strip()
                if stripped.startswith("#"):
                    current_comment.append(stripped[1:].strip())
                elif ":" in stripped and not stripped.startswith("-"):
                    var_name = stripped.split(":")[0].strip()
                    if current_comment:
                        comments[var_name] = " ".join(current_comment)
                    current_comment = []
                else:
                    current_comment = []
            
            for var_name, default_value in defaults.items():
                role.variables.append(RoleVariable(
                    name=var_name,
                    default=default_value,
                    description=comments.get(var_name),
                    required=False
                ))
                
        except Exception as e:
            print(f"Error parsing defaults for role {role.name}: {e}")
    
    def _parse_vars(self, role: Role, role_dir: Path) -> None:
        """Parse the vars/main.yml file for role variables."""
        vars_path = self._find_main_file(role_dir / "vars")
        if not vars_path:
            return
        
        try:
            with open(vars_path, "r", encoding="utf-8") as f:
                vars_data = yaml.safe_load(f)
            
            if not vars_data or not isinstance(vars_data, dict):
                return
            
            # Add vars that aren't already in defaults
            existing_names = {v.name for v in role.variables}
            
            for var_name, var_value in vars_data.items():
                if var_name not in existing_names:
                    role.variables.append(RoleVariable(
                        name=var_name,
                        default=var_value,
                        required=False
                    ))
                    
        except Exception as e:
            print(f"Error parsing vars for role {role.name}: {e}")
    
    def _parse_handlers(self, role: Role, role_dir: Path) -> None:
        """Parse the handlers/main.yml file."""
        handlers_path = self._find_main_file(role_dir / "handlers")
        if not handlers_path:
            return
        
        try:
            with open(handlers_path, "r", encoding="utf-8") as f:
                handlers = yaml.safe_load(f)
            
            if not handlers or not isinstance(handlers, list):
                return
            
            for handler in handlers:
                if isinstance(handler, dict):
                    role.handlers.append(RoleHandler(
                        name=handler.get("name", "Unnamed handler"),
                        listen=handler.get("listen")
                    ))
                    
        except Exception as e:
            print(f"Error parsing handlers for role {role.name}: {e}")
    
    def _parse_tasks(self, role: Role, role_dir: Path) -> None:
        """Parse the tasks/main.yml file for task summary."""
        tasks_path = self._find_main_file(role_dir / "tasks")
        if not tasks_path:
            return
        
        try:
            with open(tasks_path, "r", encoding="utf-8") as f:
                tasks = yaml.safe_load(f)
            
            if not tasks or not isinstance(tasks, list):
                return
            
            # Limit to first 10 tasks for summary
            for task in tasks[:10]:
                if isinstance(task, dict):
                    task_name = task.get("name", "Unnamed task")
                    
                    # Find the module being used
                    module = None
                    skip_keys = {"name", "when", "register", "become", "become_user", 
                                "notify", "tags", "vars", "loop", "with_items", 
                                "with_dict", "block", "rescue", "always", "include_tasks",
                                "import_tasks", "include_role", "import_role"}
                    
                    for key in task.keys():
                        if key not in skip_keys:
                            module = key
                            break
                    
                    role.tasks_summary.append(RoleTask(
                        name=task_name,
                        module=module
                    ))
                    
        except Exception as e:
            print(f"Error parsing tasks for role {role.name}: {e}")
    
    def _find_main_file(self, directory: Path) -> Optional[Path]:
        """Find the main.yml or main.yaml file in a directory."""
        if not directory.exists():
            return None
        
        for main_file in self.MAIN_FILES:
            path = directory / main_file
            if path.exists():
                return path
        
        return None
    
    def refresh(self) -> None:
        """Rescan the roles directory."""
        self.roles.clear()
        self._scan()
    
    def get_role(self, name: str) -> Optional[Role]:
        """Get a specific role by name."""
        return self.roles.get(name)
    
    def get_all_roles(self) -> List[Role]:
        """Get all discovered roles."""
        return sorted(self.roles.values(), key=lambda r: r.name.lower())
    
    def to_list(self) -> List[Dict]:
        """Convert all roles to a list of dictionaries for JSON serialization."""
        return [
            {
                "name": role.name,
                "description": role.description,
                "author": role.author,
                "dependencies": role.dependencies,
                "has_variables": len(role.variables) > 0,
                "has_handlers": len(role.handlers) > 0,
                "has_templates": role.has_templates,
                "has_files": role.has_files
            }
            for role in self.get_all_roles()
        ]
