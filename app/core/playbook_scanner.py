"""
Playbook Scanner Module.
Scans the playbooks directory to discover available playbooks and their schemas.
Supports both local filesystem and remote SSH server scanning.
"""

import yaml
from pathlib import Path
from typing import Dict, List, Optional, Any, TYPE_CHECKING
from dataclasses import dataclass, field

if TYPE_CHECKING:
    from .remote_executor import RemoteExecutor


@dataclass
class PlaybookField:
    """Represents a form field defined in ui_schema.yml."""
    name: str
    field_type: str = "text"
    required: bool = False
    label: Optional[str] = None
    default: Optional[Any] = None
    options: List[str] = field(default_factory=list)
    placeholder: Optional[str] = None
    description: Optional[str] = None
    advanced: bool = False
    accept: Optional[str] = None
    upload_destination_enabled: bool = False
    destination_dir: Optional[str] = None
    # Presentation hints from the Schema Builder
    help_text: Optional[str] = None
    group: Optional[str] = None          # section in the run form (e.g. "Networking")
    field_width: str = "medium"          # small | medium | large
    dependencies: List[Dict[str, Any]] = field(default_factory=list)
    # Display names for select options: {value: label}. The value is what the playbook receives.
    option_labels: Dict[str, str] = field(default_factory=dict)
    # public_key / private_key fields: give the playbook the key text ("content") or a temp-file path ("path")
    key_format: Optional[str] = None

    def option_label(self, value: Any) -> str:
        return self.option_labels.get(str(value)) or str(value)
    
    def to_dict(self) -> Dict:
        """Convert to dictionary for JSON serialization."""
        return {
            "name": self.name,
            "type": self.field_type,
            "required": self.required,
            "label": self.label or self.name.replace("_", " ").title(),
            "default": self.default,
            "options": self.options,
            "placeholder": self.placeholder,
            "description": self.description,
            "advanced": self.advanced,
            "accept": self.accept,
            "upload_destination_enabled": self.upload_destination_enabled,
            "destination_dir": self.destination_dir,
            "help_text": self.help_text,
            "group": self.group,
            "field_width": self.field_width,
            "dependencies": self.dependencies,
            "option_labels": self.option_labels,
            "key_format": self.key_format,
        }


def _options(value: Any) -> tuple:
    """Options as plain values plus optional display names.

    Accepts ``["a", "b"]`` and ``[{value: a, label: "Name"}, ...]`` (both may be mixed).
    """
    values: List[str] = []
    labels: Dict[str, str] = {}
    for item in value if isinstance(value, list) else []:
        if isinstance(item, dict):
            if item.get("value") is None:
                continue
            v = str(item["value"])
            label = str(item.get("label") or "").strip()
            if label and label != v:
                labels[v] = label
        elif item is not None:
            v = str(item)
        else:
            continue
        if v not in values:
            values.append(v)
    return values, labels


_FIELD_WIDTHS = {"small", "medium", "large"}
_DEPENDENCY_ACTIONS = {"show", "hide"}
_DEPENDENCY_OPERATORS = {"equals", "not_equals", "in", "not_in"}


def _field_width(value: Any) -> str:
    width = str(value or "medium").strip().lower()
    return width if width in _FIELD_WIDTHS else "medium"


def _dependencies(value: Any) -> List[Dict[str, Any]]:
    """Keep only well-formed show/hide rules (source_field + operator + value)."""
    rules: List[Dict[str, Any]] = []
    for rule in value if isinstance(value, list) else []:
        if not isinstance(rule, dict) or not rule.get("source_field"):
            continue
        action = str(rule.get("action", "show")).lower()
        operator = str(rule.get("operator", "equals")).lower()
        if action not in _DEPENDENCY_ACTIONS or operator not in _DEPENDENCY_OPERATORS:
            continue
        value = rule.get("value")
        if operator in ("in", "not_in"):
            value = [str(v) for v in value] if isinstance(value, list) else [str(value)]
        rules.append({"action": action, "source_field": str(rule["source_field"]),
                      "operator": operator, "value": value})
    return rules


@dataclass
class PlaybookAction:
    """Represents a predefined action button."""
    name: str
    label: str
    playbook_file: str
    icon: Optional[str] = None
    confirm: bool = False
    confirm_message: Optional[str] = None
    
    def to_dict(self) -> Dict:
        """Convert to dictionary for JSON serialization."""
        return {
            "name": self.name,
            "label": self.label,
            "playbook_file": self.playbook_file,
            "icon": self.icon,
            "confirm": self.confirm,
            "confirm_message": self.confirm_message
        }


@dataclass
class Playbook:
    """Represents an Ansible playbook with its metadata."""
    name: str
    path: Path
    description: Optional[str] = None
    fields: List[PlaybookField] = field(default_factory=list)
    actions: List[PlaybookAction] = field(default_factory=list)
    main_file: str = "main.yml"
    schema_app_name: Optional[str] = None
    schema_tags: List[str] = field(default_factory=list)
    uploads_enabled: bool = False
    uploads_destination_dir: Optional[str] = None
    uploads_allowed_tags: List[str] = field(default_factory=list)
    group_order: List[str] = field(default_factory=list)   # order of field groups in the run form
    mode_field: Optional[str] = None   # select shown as the operation-mode switch (default: operation_mode)
    is_deleted: bool = False
    
    def to_dict(self) -> Dict:
        """Convert to dictionary for JSON serialization."""
        return {
            "name": self.name,
            "path": str(self.path),
            "description": self.description,
            "fields": [f.to_dict() for f in self.fields],
            "actions": [a.to_dict() for a in self.actions],
            "main_file": self.main_file,
            "schema_app_name": self.schema_app_name,
            "schema_tags": self.schema_tags,
            "uploads_enabled": self.uploads_enabled,
            "uploads_destination_dir": self.uploads_destination_dir,
            "uploads_allowed_tags": self.uploads_allowed_tags,
            "group_order": self.group_order,
            "mode_field": self.mode_field,
            "is_deleted": self.is_deleted,
        }


class PlaybookScanner:
    """
    Scans the playbooks directory to discover available playbooks.
    
    Each subdirectory in the playbooks folder is treated as a separate playbook.
    Looks for:
    - main.yml: The main playbook entry point
    - ui_schema.yml: Optional UI form schema definition
    
    Supports:
    - Local filesystem scanning (default)
    - Remote SSH server scanning (when remote_executor is provided)
    """
    
    SCHEMA_FILE = "ui_schema.yml"
    MAIN_FILES = ["main.yml", "main.yaml", "site.yml", "site.yaml", "playbook.yml", "playbook.yaml"]
    
    def __init__(self, playbooks_dir: Path, remote_executor: Optional["RemoteExecutor"] = None):
        self.playbooks_dir = playbooks_dir
        self.remote_executor = remote_executor
        self.playbooks: Dict[str, Playbook] = {}
        self._schema_stamps: Dict[str, Optional[tuple]] = {}   # name → (mtime_ns, size) of ui_schema.yml when parsed
        self._scan()

    @property
    def is_remote(self) -> bool:
        """Check if scanning remote server."""
        return self.remote_executor is not None
    
    def _scan(self) -> None:
        """Scan the playbooks directory for available playbooks."""
        if self.is_remote:
            self._scan_remote()
        else:
            self._scan_local()

    def _scan_local(self) -> None:
        """Scan local filesystem for playbooks."""
        if not self.playbooks_dir.exists():
            self.playbooks_dir.mkdir(parents=True, exist_ok=True)
            return
        
        for item in self.playbooks_dir.iterdir():
            if item.is_dir() and not item.name.startswith((".", "_", "vars", "inventory")):
                playbook = self._parse_playbook_dir_local(item)
                if playbook:
                    self.playbooks[playbook.name] = playbook

    def _scan_remote(self) -> None:
        """Scan remote server for playbooks via SSH."""
        try:
            remote_path = self.remote_executor.playbooks_path
            print(f"[PlaybookScanner] Scanning remote path: {remote_path}")
            items = self.remote_executor.remote_list_dir(remote_path)
            print(f"[PlaybookScanner] Found {len(items)} items: {items}")
            
            for item_name in items:
                if item_name.startswith((".", "_", "vars", "inventory")):
                    continue
                item_path = f"{remote_path}/{item_name}"
                if self.remote_executor.remote_is_dir(item_path):
                    print(f"[PlaybookScanner] Parsing playbook dir: {item_path}")
                    playbook = self._parse_playbook_dir_remote(item_name, item_path)
                    if playbook:
                        self.playbooks[playbook.name] = playbook
                        print(f"[PlaybookScanner] Added playbook: {playbook.name}")
        except Exception as e:
            print(f"[PlaybookScanner] ERROR scanning remote: {e}")
            import traceback
            traceback.print_exc()
    
    def _parse_playbook_dir_local(self, playbook_dir: Path) -> Optional[Playbook]:
        """Parse a local playbook directory."""
        # Find main playbook file
        main_file = None
        for filename in self.MAIN_FILES:
            if (playbook_dir / filename).exists():
                main_file = filename
                break
        
        if not main_file:
            # Check if there's any .yml file we can use
            yml_files = list(playbook_dir.glob("*.yml")) + list(playbook_dir.glob("*.yaml"))
            if yml_files:
                main_file = yml_files[0].name
            else:
                return None
        
        playbook = Playbook(
            name=playbook_dir.name,
            path=playbook_dir,
            main_file=main_file
        )
        
        # Parse UI schema if exists
        schema_path = playbook_dir / self.SCHEMA_FILE
        if schema_path.exists():
            self._parse_schema_local(playbook, schema_path)
        self._schema_stamps[playbook_dir.name] = self._schema_stamp(schema_path)
        
        return playbook

    @staticmethod
    def _schema_stamp(path: Path) -> Optional[tuple]:
        try:
            st = path.stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _parse_playbook_dir_remote(self, name: str, remote_path: str) -> Optional[Playbook]:
        """Parse a remote playbook directory via SSH."""
        # List directory contents
        contents = self.remote_executor.remote_list_dir(remote_path)
        
        # Find main playbook file
        main_file = None
        for filename in self.MAIN_FILES:
            if filename in contents:
                main_file = filename
                break
        
        if not main_file:
            # Check for any .yml or .yaml file
            yml_files = [f for f in contents if f.endswith((".yml", ".yaml"))]
            if yml_files:
                main_file = yml_files[0]
            else:
                return None
        
        playbook = Playbook(
            name=name,
            path=Path(remote_path),  # Store remote path as Path for API compat
            main_file=main_file
        )
        
        # Parse UI schema if exists
        if self.SCHEMA_FILE in contents:
            schema_path = f"{remote_path}/{self.SCHEMA_FILE}"
            self._parse_schema_remote(playbook, schema_path)
        
        return playbook
    
    def _parse_schema_local(self, playbook: Playbook, schema_path: Path) -> None:
        """Parse the UI schema file from local filesystem."""
        try:
            with open(schema_path, "r", encoding="utf-8") as f:
                schema = yaml.safe_load(f)
            self._apply_schema(playbook, schema)
        except yaml.YAMLError as e:
            print(f"Error parsing schema for {playbook.name}: {e}")
        except Exception as e:
            print(f"Unexpected error parsing schema for {playbook.name}: {e}")

    def _parse_schema_remote(self, playbook: Playbook, schema_path: str) -> None:
        """Parse the UI schema file from remote server via SSH."""
        try:
            content = self.remote_executor.remote_read_file(schema_path)
            if content:
                schema = yaml.safe_load(content)
                self._apply_schema(playbook, schema)
        except yaml.YAMLError as e:
            print(f"Error parsing remote schema for {playbook.name}: {e}")
        except Exception as e:
            print(f"Unexpected error parsing remote schema for {playbook.name}: {e}")

    def _apply_schema(self, playbook: Playbook, schema: Optional[Dict]) -> None:
        """Apply parsed schema data to playbook object."""
        if not schema:
            return

        # Soft-delete marker used to hide playbooks in UI without deleting content.
        # Accept both "deleted" and "is_deleted" for compatibility.
        playbook.is_deleted = bool(schema.get("deleted") or schema.get("is_deleted"))

        # Optional classification metadata for Option A mapping sync
        # Supported aliases in ui_schema.yml: application | app_name | app
        app_name = schema.get("application") or schema.get("app_name") or schema.get("app")
        if isinstance(app_name, str):
            app_name = app_name.strip()
        playbook.schema_app_name = app_name or None

        # Supported tags formats:
        # - tags: ["a", "b"]
        # - tags: "a,b"
        # - classification: { tags: [...] }
        raw_tags = schema.get("tags")
        if raw_tags is None and isinstance(schema.get("classification"), dict):
            raw_tags = schema["classification"].get("tags")

        tags: List[str] = []
        if isinstance(raw_tags, list):
            tags = [str(t).strip() for t in raw_tags if str(t).strip()]
        elif isinstance(raw_tags, str):
            tags = [t.strip() for t in raw_tags.split(",") if t.strip()]
        playbook.schema_tags = sorted(set(tags))
        
        # Parse description
        playbook.description = schema.get("description", "")

        # Parse global upload settings
        uploads_cfg = schema.get("uploads") if isinstance(schema.get("uploads"), dict) else {}
        playbook.uploads_enabled = bool(
            schema.get("uploads_enabled", uploads_cfg.get("enabled", False))
        )
        playbook.uploads_destination_dir = (
            schema.get("uploads_destination_dir")
            or uploads_cfg.get("destination_dir")
        )
        raw_upload_tags = schema.get("uploads_allowed_tags", uploads_cfg.get("tags", []))
        if isinstance(raw_upload_tags, list):
            playbook.uploads_allowed_tags = [str(t).strip() for t in raw_upload_tags if str(t).strip()]
        elif isinstance(raw_upload_tags, str):
            playbook.uploads_allowed_tags = [t.strip() for t in raw_upload_tags.split(',') if t.strip()]
        else:
            playbook.uploads_allowed_tags = []
        
        meta = schema.get("metadata") if isinstance(schema.get("metadata"), dict) else {}
        raw_order = schema.get("group_order", meta.get("group_order", []))
        playbook.group_order = [str(g).strip() for g in raw_order if str(g).strip()] if isinstance(raw_order, list) else []

        # Parse fields
        fields_data = schema.get("fields", [])
        for field_data in fields_data:
            if field_data.get("type") == "file":
                # Legacy migration: file uploads are now configured at schema level.
                playbook.uploads_enabled = True
                if not playbook.uploads_destination_dir:
                    playbook.uploads_destination_dir = field_data.get("destination_dir")
                continue
            field = PlaybookField(
                name=field_data.get("name", ""),
                field_type=field_data.get("type", "text"),
                required=field_data.get("required", False),
                label=field_data.get("label"),
                default=field_data.get("default"),
                options=_options(field_data.get("options"))[0],
                option_labels=_options(field_data.get("options"))[1],
                key_format=field_data.get("key_format") if field_data.get("key_format") in ("path", "content") else None,
                placeholder=field_data.get("placeholder"),
                description=field_data.get("description"),
                advanced=field_data.get("advanced", False),
                group=(str(field_data["group"]).strip() or None) if field_data.get("group") else None,
                accept=field_data.get("accept"),
                upload_destination_enabled=field_data.get("upload_destination_enabled", False),
                destination_dir=field_data.get("destination_dir"),
                help_text=field_data.get("help_text"),
                field_width=_field_width(field_data.get("field_width")),
                dependencies=_dependencies(field_data.get("dependencies")),
            )
            if field.name:
                playbook.fields.append(field)
        
        # Parse advanced fields
        advanced_fields_data = schema.get("advanced_fields", [])
        for field_data in advanced_fields_data:
            if field_data.get("type") == "file":
                # Legacy migration: file uploads are now configured at schema level.
                playbook.uploads_enabled = True
                if not playbook.uploads_destination_dir:
                    playbook.uploads_destination_dir = field_data.get("destination_dir")
                continue
            field = PlaybookField(
                name=field_data.get("name", ""),
                field_type=field_data.get("type", "text"),
                required=field_data.get("required", False),
                label=field_data.get("label"),
                default=field_data.get("default"),
                options=_options(field_data.get("options"))[0],
                option_labels=_options(field_data.get("options"))[1],
                key_format=field_data.get("key_format") if field_data.get("key_format") in ("path", "content") else None,
                placeholder=field_data.get("placeholder"),
                description=field_data.get("description"),
                advanced=True,  # Mark as advanced
                group=(str(field_data["group"]).strip() or None) if field_data.get("group") else None,
                accept=field_data.get("accept"),
                upload_destination_enabled=field_data.get("upload_destination_enabled", False),
                destination_dir=field_data.get("destination_dir"),
                help_text=field_data.get("help_text"),
                field_width=_field_width(field_data.get("field_width")),
                dependencies=_dependencies(field_data.get("dependencies")),
            )
            if field.name:
                playbook.fields.append(field)
        
        # Operation mode: an explicit `mode_field`, else a select named operation_mode
        wanted = schema.get("mode_field", meta.get("mode_field", "operation_mode"))
        mode = next((f for f in playbook.fields if f.name == wanted and f.field_type == "select" and f.options), None)
        playbook.mode_field = mode.name if mode else None

        # Parse actions
        actions_data = schema.get("actions", [])
        for action_data in actions_data:
            action = PlaybookAction(
                name=action_data.get("name", ""),
                label=action_data.get("label", ""),
                playbook_file=action_data.get("playbook_file", ""),
                icon=action_data.get("icon"),
                confirm=action_data.get("confirm", False),
                confirm_message=action_data.get("confirm_message")
            )
            if action.name and action.playbook_file:
                playbook.actions.append(action)
        
        # Parse main file override
        if "main_file" in schema:
            playbook.main_file = schema["main_file"]
    def get_all_playbooks(self) -> List[Dict]:
        """Get all discovered playbooks as a list of dictionaries."""
        return [
            {
                "name": pb.name,
                "description": pb.description,
                "has_schema": len(pb.fields) > 0,
                "action_count": len(pb.actions),
                "schema_app_name": pb.schema_app_name,
                "schema_tags": pb.schema_tags,
            }
            for pb in self.playbooks.values()
            if not pb.is_deleted
        ]
    
    def get_playbook(self, name: str) -> Optional[Playbook]:
        """Get a specific playbook by name.

        Locally, a ui_schema.yml changed on disk since it was parsed (edited by hand,
        git pull, …) is re-read here, so the run form never serves stale options.
        """
        playbook = self.playbooks.get(name)
        if playbook is None or self.is_remote:
            return playbook
        path = Path(playbook.path)
        if self._schema_stamp(path / self.SCHEMA_FILE) != self._schema_stamps.get(name):
            fresh = self._parse_playbook_dir_local(path) if path.is_dir() else None
            if fresh is not None:
                self.playbooks[name] = playbook = fresh
        return playbook
    
    def get_playbook_schema(self, name: str) -> Optional[Dict]:
        """Get the schema for a specific playbook."""
        playbook = self.get_playbook(name)
        if playbook:
            return playbook.to_dict()
        return None
    
    def refresh(self) -> None:
        """Rescan the playbooks directory."""
        self.playbooks.clear()
        self._scan()
