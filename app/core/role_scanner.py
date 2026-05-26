"""
Role Scanner Module.
Scans the roles directory to discover available Ansible roles and their metadata.
Supports both local filesystem and remote SSH server scanning.
"""

import yaml
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Any, TYPE_CHECKING
from dataclasses import dataclass, field

if TYPE_CHECKING:
    from app.core.remote_executor import RemoteExecutor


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
    templates_count: int = 0
    files_count: int = 0
    is_deleted: bool = False
    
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
            "has_files": self.has_files,
            "templates_count": self.templates_count,
            "files_count": self.files_count,
            "is_deleted": self.is_deleted,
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
    
    Supports:
    - Local filesystem scanning (default)
    - Remote SSH server scanning (when remote_executor is provided)
    """
    
    ROLE_SUBDIRS = ["tasks", "handlers", "defaults", "vars", "meta", "templates", "files"]
    MAIN_FILES = ["main.yml", "main.yaml"]
    
    def __init__(self, roles_dir: Path, remote_executor: Optional["RemoteExecutor"] = None):
        self.roles_dir = roles_dir
        self.remote_executor = remote_executor
        self.roles: Dict[str, Role] = {}
        self._scan()

    @property
    def is_remote(self) -> bool:
        """Check if scanning remote server."""
        return self.remote_executor is not None
    
    def _scan(self) -> None:
        """Scan the roles directory for available roles."""
        if self.is_remote:
            self._scan_remote()
        else:
            self._scan_local()

    def _scan_local(self) -> None:
        """Scan local filesystem for roles."""
        if not self.roles_dir.exists():
            self.roles_dir.mkdir(parents=True, exist_ok=True)
            return
        
        for item in self.roles_dir.iterdir():
            if item.is_dir() and not item.name.startswith((".", "_")):
                role = self._parse_role_dir_local(item)
                if role:
                    self.roles[role.name] = role

    def _scan_remote(self) -> None:
        """Scan remote server for roles via SSH."""
        try:
            remote_path = self.remote_executor.roles_path
            print(f"[RoleScanner] Scanning remote path: {remote_path}")
            items = self.remote_executor.remote_list_dir(remote_path)
            print(f"[RoleScanner] Found {len(items)} items: {items}")
            
            for item_name in items:
                if item_name.startswith((".", "_")):
                    continue
                item_path = f"{remote_path}/{item_name}"
                if self.remote_executor.remote_is_dir(item_path):
                    print(f"[RoleScanner] Parsing role dir: {item_path}")
                    role = self._parse_role_dir_remote(item_name, item_path)
                    if role:
                        self.roles[role.name] = role
                        print(f"[RoleScanner] Added role: {role.name}")
        except Exception as e:
            print(f"[RoleScanner] ERROR scanning remote: {e}")
            import traceback
            traceback.print_exc()
    
    def _is_valid_role_local(self, role_dir: Path) -> bool:
        """Check if local directory contains a valid Ansible role structure."""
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

    def _is_valid_role_remote(self, role_path: str) -> bool:
        """Check if remote directory contains a valid Ansible role structure."""
        # Check tasks/main.yml
        tasks_path = f"{role_path}/tasks"
        if self.remote_executor.remote_is_dir(tasks_path):
            tasks_contents = self.remote_executor.remote_list_dir(tasks_path)
            for main_file in self.MAIN_FILES:
                if main_file in tasks_contents:
                    return True
        
        # Check meta/main.yml
        meta_path = f"{role_path}/meta"
        if self.remote_executor.remote_is_dir(meta_path):
            meta_contents = self.remote_executor.remote_list_dir(meta_path)
            for main_file in self.MAIN_FILES:
                if main_file in meta_contents:
                    return True
        
        return False
    
    def _parse_role_dir_local(self, role_dir: Path) -> Optional[Role]:
        """Parse a local role directory."""
        if not self._is_valid_role_local(role_dir):
            return None
        
        role = Role(
            name=role_dir.name,
            path=role_dir
        )

        self._parse_ui_schema_local(role, role_dir)
        
        # Parse meta/main.yml for role metadata
        self._parse_meta_local(role, role_dir)
        
        # Parse defaults/main.yml for default variables
        self._parse_defaults_local(role, role_dir)
        
        # Parse vars/main.yml for additional variables
        self._parse_vars_local(role, role_dir)
        
        # Parse handlers/main.yml
        self._parse_handlers_local(role, role_dir)
        
        # Parse tasks/main.yml for task summary
        self._parse_tasks_local(role, role_dir)
        
        # Check for templates and files
        templates_dir = role_dir / "templates"
        files_dir = role_dir / "files"

        if templates_dir.exists() and templates_dir.is_dir():
            role.templates_count = sum(1 for _ in templates_dir.iterdir())
        if files_dir.exists() and files_dir.is_dir():
            role.files_count = sum(1 for _ in files_dir.iterdir())

        role.has_templates = role.templates_count > 0
        role.has_files = role.files_count > 0
        
        return role

    def _parse_role_dir_remote(self, name: str, role_path: str) -> Optional[Role]:
        """Parse a remote role directory via SSH."""
        if not self._is_valid_role_remote(role_path):
            return None
        
        role = Role(
            name=name,
            path=Path(role_path)  # Store remote path as Path for API compat
        )

        self._parse_ui_schema_remote(role, role_path)
        
        # Parse meta/main.yml for role metadata
        self._parse_meta_remote(role, role_path)
        
        # Parse defaults/main.yml for default variables
        self._parse_defaults_remote(role, role_path)
        
        # Parse vars/main.yml for additional variables
        self._parse_vars_remote(role, role_path)
        
        # Parse handlers/main.yml
        self._parse_handlers_remote(role, role_path)
        
        # Parse tasks/main.yml for task summary
        self._parse_tasks_remote(role, role_path)
        
        # Check for templates and files
        templates_path = f"{role_path}/templates"
        files_path = f"{role_path}/files"
        if self.remote_executor.remote_is_dir(templates_path):
            role.templates_count = len(self.remote_executor.remote_list_dir(templates_path))
        if self.remote_executor.remote_is_dir(files_path):
            role.files_count = len(self.remote_executor.remote_list_dir(files_path))

        role.has_templates = role.templates_count > 0
        role.has_files = role.files_count > 0
        
        return role

    def _parse_ui_schema_local(self, role: Role, role_dir: Path) -> None:
        """Parse optional ui_schema.yml for role-level UI metadata."""
        schema_path = role_dir / "ui_schema.yml"
        if not schema_path.exists():
            return
        try:
            with open(schema_path, "r", encoding="utf-8") as f:
                schema = yaml.safe_load(f)
            if isinstance(schema, dict):
                role.is_deleted = bool(schema.get("deleted") or schema.get("is_deleted"))
        except Exception as e:
            print(f"Error parsing ui_schema for role {role.name}: {e}")

    def _parse_ui_schema_remote(self, role: Role, role_path: str) -> None:
        """Parse optional remote ui_schema.yml for role-level UI metadata."""
        schema_path = f"{role_path}/ui_schema.yml"
        try:
            if not self.remote_executor.remote_is_dir(role_path):
                return
            if "ui_schema.yml" not in self.remote_executor.remote_list_dir(role_path):
                return
            content = self.remote_executor.remote_read_file(schema_path)
            if not content:
                return
            schema = yaml.safe_load(content)
            if isinstance(schema, dict):
                role.is_deleted = bool(schema.get("deleted") or schema.get("is_deleted"))
        except Exception as e:
            print(f"Error parsing remote ui_schema for role {role.name}: {e}")
    
    def _parse_meta_local(self, role: Role, role_dir: Path) -> None:
        """Parse the meta/main.yml file from local filesystem."""
        meta_path = self._find_main_file_local(role_dir / "meta")
        if not meta_path:
            return
        
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = yaml.safe_load(f)
            self._apply_meta(role, meta)
        except Exception as e:
            print(f"Error parsing meta for role {role.name}: {e}")

    def _parse_meta_remote(self, role: Role, role_path: str) -> None:
        """Parse the meta/main.yml file from remote server."""
        meta_file_path = self._find_main_file_remote(f"{role_path}/meta")
        if not meta_file_path:
            return
        
        try:
            content = self.remote_executor.remote_read_file(meta_file_path)
            if content:
                meta = yaml.safe_load(content)
                self._apply_meta(role, meta)
        except Exception as e:
            print(f"Error parsing remote meta for role {role.name}: {e}")

    def _apply_meta(self, role: Role, meta: Optional[Dict]) -> None:
        """Apply parsed meta data to role object."""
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
    
    def _parse_defaults_local(self, role: Role, role_dir: Path) -> None:
        """Parse the defaults/main.yml file from local filesystem."""
        defaults_path = self._find_main_file_local(role_dir / "defaults")
        if not defaults_path:
            return
        
        try:
            with open(defaults_path, "r", encoding="utf-8") as f:
                content = f.read()
            self._apply_defaults(role, content)
        except Exception as e:
            print(f"Error parsing defaults for role {role.name}: {e}")

    def _parse_defaults_remote(self, role: Role, role_path: str) -> None:
        """Parse the defaults/main.yml file from remote server."""
        defaults_file_path = self._find_main_file_remote(f"{role_path}/defaults")
        if not defaults_file_path:
            return
        
        try:
            content = self.remote_executor.remote_read_file(defaults_file_path)
            if content:
                self._apply_defaults(role, content)
        except Exception as e:
            print(f"Error parsing remote defaults for role {role.name}: {e}")

    def _apply_defaults(self, role: Role, content: str) -> None:
        """Apply parsed defaults content to role object."""
        try:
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
            print(f"Error applying defaults: {e}")
    
    def _parse_vars_local(self, role: Role, role_dir: Path) -> None:
        """Parse the vars/main.yml file from local filesystem."""
        vars_path = self._find_main_file_local(role_dir / "vars")
        if not vars_path:
            return
        
        try:
            with open(vars_path, "r", encoding="utf-8") as f:
                vars_data = yaml.safe_load(f)
            self._apply_vars(role, vars_data)
        except Exception as e:
            print(f"Error parsing vars for role {role.name}: {e}")

    def _parse_vars_remote(self, role: Role, role_path: str) -> None:
        """Parse the vars/main.yml file from remote server."""
        vars_file_path = self._find_main_file_remote(f"{role_path}/vars")
        if not vars_file_path:
            return
        
        try:
            content = self.remote_executor.remote_read_file(vars_file_path)
            if content:
                vars_data = yaml.safe_load(content)
                self._apply_vars(role, vars_data)
        except Exception as e:
            print(f"Error parsing remote vars for role {role.name}: {e}")

    def _apply_vars(self, role: Role, vars_data: Optional[Dict]) -> None:
        """Apply parsed vars data to role object."""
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
    
    def _parse_handlers_local(self, role: Role, role_dir: Path) -> None:
        """Parse the handlers/main.yml file from local filesystem."""
        handlers_path = self._find_main_file_local(role_dir / "handlers")
        if not handlers_path:
            return
        
        try:
            with open(handlers_path, "r", encoding="utf-8") as f:
                handlers = yaml.safe_load(f)
            self._apply_handlers(role, handlers)
        except Exception as e:
            print(f"Error parsing handlers for role {role.name}: {e}")

    def _parse_handlers_remote(self, role: Role, role_path: str) -> None:
        """Parse the handlers/main.yml file from remote server."""
        handlers_file_path = self._find_main_file_remote(f"{role_path}/handlers")
        if not handlers_file_path:
            return
        
        try:
            content = self.remote_executor.remote_read_file(handlers_file_path)
            if content:
                handlers = yaml.safe_load(content)
                self._apply_handlers(role, handlers)
        except Exception as e:
            print(f"Error parsing remote handlers for role {role.name}: {e}")

    def _apply_handlers(self, role: Role, handlers: Optional[List]) -> None:
        """Apply parsed handlers data to role object."""
        if not handlers or not isinstance(handlers, list):
            return
        
        for handler in handlers:
            if isinstance(handler, dict):
                role.handlers.append(RoleHandler(
                    name=handler.get("name", "Unnamed handler"),
                    listen=handler.get("listen")
                ))
    
    def _parse_tasks_local(self, role: Role, role_dir: Path) -> None:
        """Parse the tasks/main.yml file from local filesystem."""
        tasks_path = self._find_main_file_local(role_dir / "tasks")
        if not tasks_path:
            return
        
        try:
            with open(tasks_path, "r", encoding="utf-8") as f:
                tasks = yaml.safe_load(f)
            self._apply_tasks(role, tasks)
        except Exception as e:
            print(f"Error parsing tasks for role {role.name}: {e}")

    def _parse_tasks_remote(self, role: Role, role_path: str) -> None:
        """Parse the tasks/main.yml file from remote server."""
        tasks_file_path = self._find_main_file_remote(f"{role_path}/tasks")
        if not tasks_file_path:
            return
        
        try:
            content = self.remote_executor.remote_read_file(tasks_file_path)
            if content:
                tasks = yaml.safe_load(content)
                self._apply_tasks(role, tasks)
        except Exception as e:
            print(f"Error parsing remote tasks for role {role.name}: {e}")

    def _apply_tasks(self, role: Role, tasks: Optional[List]) -> None:
        """Apply parsed tasks data to role object."""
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
    
    def _find_main_file_local(self, directory: Path) -> Optional[Path]:
        """Find the main.yml or main.yaml file in a local directory."""
        if not directory.exists():
            return None
        
        for main_file in self.MAIN_FILES:
            path = directory / main_file
            if path.exists():
                return path
        
        return None

    def _find_main_file_remote(self, directory: str) -> Optional[str]:
        """Find the main.yml or main.yaml file in a remote directory."""
        if not self.remote_executor.remote_is_dir(directory):
            return None
        
        contents = self.remote_executor.remote_list_dir(directory)
        for main_file in self.MAIN_FILES:
            if main_file in contents:
                return f"{directory}/{main_file}"
        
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
        result = []
        for role in self.get_all_roles():
            if role.is_deleted:
                continue
            updated_at = None
            try:
                if not self.is_remote and role.path.exists():
                    updated_at = datetime.fromtimestamp(role.path.stat().st_mtime).isoformat()
            except Exception:
                updated_at = None

            result.append({
                "name": role.name,
                "description": role.description,
                "author": role.author,
                "dependencies": role.dependencies,
                "has_variables": len(role.variables) > 0,
                "has_handlers": len(role.handlers) > 0,
                "has_templates": role.has_templates,
                "has_files": role.has_files,
                "vars_count": len(role.variables),
                "handlers_count": len(role.handlers),
                "tasks_count": len(role.tasks_summary),
                "templates_count": role.templates_count,
                "files_count": role.files_count,
                "updated_at": updated_at,
            })

        return result
