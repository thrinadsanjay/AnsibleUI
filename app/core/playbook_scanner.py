"""
Playbook Scanner Module.
Scans the playbooks directory to discover available playbooks and their schemas.
"""

import yaml
from pathlib import Path
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, field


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
            "description": self.description
        }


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
    
    def to_dict(self) -> Dict:
        """Convert to dictionary for JSON serialization."""
        return {
            "name": self.name,
            "path": str(self.path),
            "description": self.description,
            "fields": [f.to_dict() for f in self.fields],
            "actions": [a.to_dict() for a in self.actions],
            "main_file": self.main_file
        }


class PlaybookScanner:
    """
    Scans the playbooks directory to discover available playbooks.
    
    Each subdirectory in the playbooks folder is treated as a separate playbook.
    Looks for:
    - main.yml: The main playbook entry point
    - ui_schema.yml: Optional UI form schema definition
    """
    
    SCHEMA_FILE = "ui_schema.yml"
    MAIN_FILES = ["main.yml", "main.yaml", "site.yml", "site.yaml", "playbook.yml", "playbook.yaml"]
    
    def __init__(self, playbooks_dir: Path):
        self.playbooks_dir = playbooks_dir
        self.playbooks: Dict[str, Playbook] = {}
        self._scan()
    
    def _scan(self) -> None:
        """Scan the playbooks directory for available playbooks."""
        if not self.playbooks_dir.exists():
            self.playbooks_dir.mkdir(parents=True, exist_ok=True)
            return
        
        for item in self.playbooks_dir.iterdir():
            if item.is_dir() and not item.name.startswith((".", "_", "vars", "inventory")):
                playbook = self._parse_playbook_dir(item)
                if playbook:
                    self.playbooks[playbook.name] = playbook
    
    def _parse_playbook_dir(self, playbook_dir: Path) -> Optional[Playbook]:
        """Parse a playbook directory."""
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
            self._parse_schema(playbook, schema_path)
        
        return playbook
    
    def _parse_schema(self, playbook: Playbook, schema_path: Path) -> None:
        """Parse the UI schema file."""
        try:
            with open(schema_path, "r", encoding="utf-8") as f:
                schema = yaml.safe_load(f)
            
            if not schema:
                return
            
            # Parse description
            playbook.description = schema.get("description", "")
            
            # Parse fields
            fields_data = schema.get("fields", [])
            for field_data in fields_data:
                field = PlaybookField(
                    name=field_data.get("name", ""),
                    field_type=field_data.get("type", "text"),
                    required=field_data.get("required", False),
                    label=field_data.get("label"),
                    default=field_data.get("default"),
                    options=field_data.get("options", []),
                    placeholder=field_data.get("placeholder"),
                    description=field_data.get("description")
                )
                if field.name:
                    playbook.fields.append(field)
            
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
                
        except yaml.YAMLError as e:
            print(f"Error parsing schema for {playbook.name}: {e}")
        except Exception as e:
            print(f"Unexpected error parsing schema for {playbook.name}: {e}")
    
    def get_all_playbooks(self) -> List[Dict]:
        """Get all discovered playbooks as a list of dictionaries."""
        return [
            {
                "name": pb.name,
                "description": pb.description,
                "has_schema": len(pb.fields) > 0,
                "action_count": len(pb.actions)
            }
            for pb in self.playbooks.values()
        ]
    
    def get_playbook(self, name: str) -> Optional[Playbook]:
        """Get a specific playbook by name."""
        return self.playbooks.get(name)
    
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
