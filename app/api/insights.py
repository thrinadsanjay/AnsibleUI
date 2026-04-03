"""
Insights API — analyses playbook YAML to extract actionable intelligence.

GET /api/insights/{playbook_name}

Returns:
  roles             – unique role names referenced in the playbook
  task_count        – total tasks across all plays / blocks
  tags              – sorted list of unique tags
  risky_tasks       – tasks using shell / command / raw / script
  has_rollback      – True if rollback.yml exists or a 'rollback' tag is found
  rollback_type     – 'file' | 'tag' | None
  warnings          – list of warning objects
  sensitive_fields  – field names with sensitive: true in ui_schema.yml
  require_approval  – bool from ui_schema.yml
"""

import os
import yaml
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Depends
from ..auth.middleware import get_current_user
from ..core.licensing import require_feature

router = APIRouter(
    prefix="/api/insights",
    tags=["insights"],
    dependencies=[Depends(require_feature("insights"))],
)

PLAYBOOKS_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "../../playbooks")
)

RISKY_MODULES = {
    "shell", "command", "raw", "script",
    "ansible.builtin.shell", "ansible.builtin.command",
    "ansible.builtin.raw", "ansible.builtin.script",
}

# Keys that are play-level or block meta — NOT module calls
_META_KEYS = {
    "name", "tags", "when", "register", "vars", "loop", "with_items",
    "with_list", "with_dict", "with_fileglob", "notify", "become",
    "become_user", "become_method", "ignore_errors", "no_log", "block",
    "rescue", "always", "tasks", "pre_tasks", "post_tasks", "handlers",
    "hosts", "gather_facts", "roles", "import_playbook", "include_playbook",
    "any_errors_fatal", "serial", "max_fail_percentage", "run_once",
    "delegate_to", "changed_when", "failed_when", "environment",
    "module_defaults", "collections", "strategy", "order", "force_handlers",
    "check_mode", "debugger", "diff", "vars_files", "vars_prompt",
    "listen", "connection", "port", "remote_user", "timeout",
}


def _load_yaml(path: str) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return yaml.safe_load(fh)
    except Exception:
        return None


def _collect_tasks(obj: Any, depth: int = 0) -> List[Dict]:
    """Recursively collect task dicts from plays / blocks."""
    if depth > 7:
        return []
    tasks: List[Dict] = []
    if isinstance(obj, list):
        for item in obj:
            tasks.extend(_collect_tasks(item, depth + 1))
    elif isinstance(obj, dict):
        # Dive into task-list sections
        for section in ("tasks", "pre_tasks", "post_tasks", "handlers"):
            if section in obj and isinstance(obj[section], list):
                for item in obj[section]:
                    tasks.extend(_collect_tasks(item, depth + 1))
        # Dive into block sections
        for section in ("block", "rescue", "always"):
            if section in obj and isinstance(obj[section], list):
                for item in obj[section]:
                    tasks.extend(_collect_tasks(item, depth + 1))
        # If the dict has non-meta keys it's likely a task
        module_keys = set(obj.keys()) - _META_KEYS
        if module_keys:
            tasks.append(obj)
    return tasks


@router.get("/{playbook_name}")
async def get_insights(
    playbook_name: str,
    user: str = Depends(get_current_user),
):
    """Return parsed insights for a playbook directory."""
    pb_dir = Path(PLAYBOOKS_DIR) / playbook_name
    if not pb_dir.is_dir():
        raise HTTPException(status_code=404, detail="Playbook not found")

    empty = {
        "roles": [],
        "task_count": 0,
        "tags": [],
        "risky_tasks": [],
        "has_rollback": False,
        "rollback_type": None,
        "warnings": [],
        "sensitive_fields": [],
        "require_approval": False,
    }

    # Locate main YAML file
    main_file: Optional[Path] = None
    for fname in ("main.yml", "main.yaml", "site.yml", "site.yaml",
                  "playbook.yml", "playbook.yaml"):
        if (pb_dir / fname).exists():
            main_file = pb_dir / fname
            break

    if not main_file:
        return empty

    content = _load_yaml(str(main_file))
    if not isinstance(content, list):
        return empty

    roles: List[str] = []
    tags: set = set()
    risky_tasks: List[Dict] = []
    rollback_tag_found = False

    for play in content:
        if not isinstance(play, dict):
            continue

        # Roles
        for role_item in (play.get("roles") or []):
            if isinstance(role_item, str):
                roles.append(role_item)
            elif isinstance(role_item, dict):
                rname = role_item.get("role") or role_item.get("name") or ""
                if rname:
                    roles.append(str(rname))

        # Tasks / tags / risky detection
        play_name = play.get("name", "unnamed play")
        all_tasks = _collect_tasks(play)

        for task in all_tasks:
            if not isinstance(task, dict):
                continue

            task_tags = task.get("tags", [])
            if isinstance(task_tags, str):
                task_tags = [task_tags]
            for t in (task_tags or []):
                tags.add(str(t))
                if str(t).lower() == "rollback":
                    rollback_tag_found = True

            task_name = task.get("name", "unnamed task")
            for mod in RISKY_MODULES:
                if mod in task:
                    risky_tasks.append({
                        "name": task_name,
                        "module": mod.split(".")[-1],
                        "play": play_name,
                    })
                    break

    # Rollback detection
    has_rollback = False
    rollback_type = None
    if (pb_dir / "rollback.yml").exists() or (pb_dir / "rollback.yaml").exists():
        has_rollback = True
        rollback_type = "file"
    elif rollback_tag_found:
        has_rollback = True
        rollback_type = "tag"

    # Sensitive fields & require_approval from ui_schema.yml
    sensitive_fields: List[str] = []
    require_approval = False
    schema_path = pb_dir / "ui_schema.yml"
    if schema_path.exists():
        schema = _load_yaml(str(schema_path))
        if isinstance(schema, dict):
            require_approval = bool(schema.get("require_approval", False))
            for fld in (schema.get("fields") or []):
                if isinstance(fld, dict) and fld.get("sensitive"):
                    fname_val = fld.get("name")
                    if fname_val:
                        sensitive_fields.append(str(fname_val))

    # Build warnings
    warnings: List[Dict] = []
    if risky_tasks:
        warnings.append({
            "level": "warning",
            "type": "risky_tasks",
            "message": (
                f"{len(risky_tasks)} risky task(s) detected "
                f"(shell / command / raw / script)"
            ),
            "detail": [
                f"{t['name']} [{t['module']}] in play '{t['play']}'"
                for t in risky_tasks
            ],
        })

    return {
        "roles":            list(dict.fromkeys(roles)),   # unique, preserve order
        "task_count":       len(_collect_tasks(content)),
        "tags":             sorted(tags),
        "risky_tasks":      risky_tasks,
        "has_rollback":     has_rollback,
        "rollback_type":    rollback_type,
        "warnings":         warnings,
        "sensitive_fields": sensitive_fields,
        "require_approval": require_approval,
    }
