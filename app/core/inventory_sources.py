"""
Inventory file discovery for the playbook page (Run Settings → Source / Inventory).

Finds files that actually contain an Ansible inventory — INI or YAML — either
inside a playbook directory ("playbook" source) or next to the master inventory
("master" source), parses their hosts and groups, and resolves a user's choice
back to a path. A choice is only accepted if it is one of the discovered files,
so request data can never point the executor at an arbitrary path.
"""

import os
import re
import shlex
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

MAX_DEPTH = 2                  # playbook dir and one level of sub-folders
MAX_BYTES = 512 * 1024
SKIP_DIRS = {"roles", "tasks", "handlers", "templates", "files", "vars", "defaults", "meta",
             "group_vars", "host_vars", "uploads", "library", "filter_plugins", "collections", "__pycache__"}
SKIP_FILES = {"main.yml", "main.yaml", "ui_schema.yml", "ui_schema.yaml", "ui_schema_syntax.yml",
              "vars.yml", "vars.yaml", "requirements.yml", "requirements.yaml", "ansible.cfg"}
INVENTORY_EXTS = {".ini", ".yml", ".yaml", ""}
_SECTION_RE = re.compile(r"^\[([^\]\s:]+)(?::(children|vars))?\]\s*$")


# ── Parsing ───────────────────────────────────────────────────────────────────

def _ini_pairs(text: str) -> Dict[str, str]:
    try:
        parts = shlex.split(text, comments=True)
    except ValueError:
        parts = text.split()
    return dict(p.split("=", 1) for p in parts if "=" in p)


def parse_ini(text: str, details: Optional[Dict[str, Any]] = None) -> Tuple[List[str], Dict[str, Dict[str, List[str]]]]:
    """Hosts and groups of an INI inventory. With *details*, also collects
    host vars ("host_vars") and group vars ("group_vars") into that dict."""
    hosts: List[str] = []
    groups: Dict[str, Dict[str, List[str]]] = {}
    section, kind = None, None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        m = _SECTION_RE.match(line)
        if m:
            section, kind = m.group(1), m.group(2)
            groups.setdefault(section, {"hosts": [], "children": []})
            continue
        if kind == "vars":
            if details is not None and "=" in line:
                k, v = line.split("=", 1)
                details.setdefault("group_vars", {}).setdefault(section, {})[k.strip()] = v.strip().strip("'\"")
            continue
        name = line.split()[0]
        if kind == "children":
            groups[section]["children"].append(name)
            continue
        if name not in hosts:
            hosts.append(name)
        if section:
            groups[section]["hosts"].append(name)
        if details is not None:
            details.setdefault("host_vars", {}).setdefault(name, {}).update(_ini_pairs(line[len(name):]))
    return hosts, groups


def parse_yaml(data: Any, details: Optional[Dict[str, Any]] = None) -> Tuple[List[str], Dict[str, Dict[str, List[str]]]]:
    hosts: List[str] = []
    groups: Dict[str, Dict[str, List[str]]] = {}

    def walk(name: str, node: Any) -> None:
        node = node if isinstance(node, dict) else {}
        g = groups.setdefault(name, {"hosts": [], "children": []})
        if details is not None and isinstance(node.get("vars"), dict):
            details.setdefault("group_vars", {}).setdefault(name, {}).update(node["vars"])
        host_map = node.get("hosts") or {}
        for h in host_map:
            if details is not None and isinstance(host_map, dict) and isinstance(host_map.get(h), dict):
                details.setdefault("host_vars", {}).setdefault(str(h), {}).update(host_map[h])
            g["hosts"].append(str(h))
            if str(h) not in hosts:
                hosts.append(str(h))
        for child, sub in (node.get("children") or {}).items():
            g["children"].append(str(child))
            walk(str(child), sub)

    for name, node in (data or {}).items():
        walk(str(name), node)
    return hosts, groups


def _looks_like_yaml_inventory(data: Any) -> bool:
    if not isinstance(data, dict) or not data:
        return False
    return all(isinstance(v, dict) for v in data.values()) and any(
        isinstance(v, dict) and ("hosts" in v or "children" in v) for v in data.values())


def inspect_file(path: Path) -> Optional[Dict[str, Any]]:
    """Return {format, hosts, groups} when *path* holds an inventory, else None."""
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_BYTES:
            return None
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    ext = path.suffix.lower()
    if ext in (".yml", ".yaml") or (ext == "" and text.lstrip().startswith(("---", "all:"))):
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError:
            return None
        if not _looks_like_yaml_inventory(data):
            return None
        hosts, groups = parse_yaml(data)
        return {"format": "yaml", "hosts": hosts, "groups": groups}
    if ext in (".ini", ""):
        if re.search(r"^\s*-\s+(name|hosts):", text, re.M):   # a playbook without an extension
            return None
        hosts, groups = parse_ini(text)
        if not hosts and not groups:
            return None
        return {"format": "ini", "hosts": hosts, "groups": groups}
    return None


# ── Discovery ─────────────────────────────────────────────────────────────────

def _walk(root: Path, depth: int):
    try:
        entries = sorted(os.scandir(root), key=lambda e: e.name.lower())
    except OSError:
        return
    for e in entries:
        if e.name.startswith((".", "_")):
            continue
        p = Path(e.path)
        if e.is_dir(follow_symlinks=False):
            if depth < MAX_DEPTH and e.name.lower() not in SKIP_DIRS:
                yield from _walk(p, depth + 1)
        elif e.is_file(follow_symlinks=False) and p.suffix.lower() in INVENTORY_EXTS \
                and e.name.lower() not in SKIP_FILES:
            yield p


def discover(root: Path) -> List[Dict[str, Any]]:
    """Inventory files below *root*: [{file (relative), format, host_count, group_count}]."""
    out: List[Dict[str, Any]] = []
    if not root.is_dir():
        return out
    for p in _walk(root, 1):
        info = inspect_file(p)
        if info:
            out.append({
                "file": p.relative_to(root).as_posix(),
                "format": info["format"],
                "host_count": len(info["hosts"]),
                "group_count": len([g for g in info["groups"] if g not in ("all", "ungrouped")]),
            })
    return out


def master_root(master_inventory: Path) -> Path:
    return master_inventory.parent


def sources_for(playbook_dir: Path, master_inventory: Path) -> Dict[str, Any]:
    pb = discover(playbook_dir)
    master = discover(master_root(master_inventory))
    default_master = master_inventory.name if master_inventory.is_file() else (master[0]["file"] if master else None)
    if pb:
        preferred = next((x["file"] for x in pb if x["file"] in ("inventory.ini", "inventory.yml", "inventory.yaml", "hosts")), pb[0]["file"])
        default = {"source": "playbook", "file": preferred}
    else:
        default = {"source": "master", "file": default_master}
    return {"playbook": pb, "master": master, "default": default,
            "master_default_file": default_master}


def resolve(playbook_dir: Path, master_inventory: Path, source: str, rel: Optional[str]) -> Optional[Path]:
    """Path for a discovered inventory file, or None when *rel* is not one of them."""
    if not rel:
        return None
    root = playbook_dir if source == "playbook" else master_root(master_inventory)
    allowed = {x["file"] for x in discover(root)}
    if rel not in allowed:
        return None
    path = (root / rel).resolve()
    try:
        path.relative_to(root.resolve())
    except ValueError:
        return None
    return path


# ── Host details (connection info only) ───────────────────────────────────────

# Only these keys ever leave the server — never passwords, keys or other vars.
DETAIL_KEYS = {
    "ansible_host": "address", "ansible_ssh_host": "address",
    "ansible_user": "user", "ansible_ssh_user": "user",
    "ansible_port": "port", "ansible_ssh_port": "port",
    "ansible_connection": "connection",
    "ansible_winrm_transport": "winrm_transport",
    "ansible_shell_type": "shell",
}
_LOCAL_NAMES = {"localhost", "127.0.0.1", "::1"}


def _safe_details(raw: Dict[str, Any]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for k, v in (raw or {}).items():
        key = DETAIL_KEYS.get(str(k))
        if key and v is not None and not isinstance(v, (dict, list)):
            out[key] = str(v)[:200]
    return out


def _vars_dir(base: Path, sub: str, name: str) -> Dict[str, Any]:
    """Allow-listed vars from <base>/<sub>/<name>.yml|.yaml or <base>/<sub>/<name>/*.yml (vault files skipped)."""
    merged: Dict[str, Any] = {}
    root = base / sub
    candidates = [root / f"{name}{ext}" for ext in (".yml", ".yaml", "")]
    d = root / name
    if d.is_dir() and not d.is_symlink():
        candidates += sorted(p for p in d.iterdir() if p.suffix in (".yml", ".yaml"))
    for p in candidates:
        try:
            if not p.is_file() or p.is_symlink() or p.stat().st_size > MAX_BYTES:
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            if text.lstrip().startswith("$ANSIBLE_VAULT"):
                continue
            data = yaml.safe_load(text)
        except (OSError, yaml.YAMLError):
            continue
        if isinstance(data, dict):
            merged.update({k: v for k, v in data.items() if k in DETAIL_KEYS})
    return merged


def _group_chain(groups: Dict[str, Dict[str, List[str]]], host: str) -> List[str]:
    """Groups of *host*, parents before children ("all" first)."""
    parents: Dict[str, List[str]] = {}
    for g, info in groups.items():
        for c in info["children"]:
            parents.setdefault(c, []).append(g)
    direct = [g for g, info in groups.items() if host in info["hosts"]]
    seen: List[str] = []

    def add(g: str, depth: int = 0) -> None:
        if g in seen or depth > 20:
            return
        for p in parents.get(g, []):
            add(p, depth + 1)
        seen.append(g)

    for g in direct:
        add(g)
    return ["all"] + [g for g in seen if g != "all"]


def host_details(path: Path, info: Dict[str, Any], details: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    base = path.parent
    out: Dict[str, Dict[str, Any]] = {}
    gv_cache: Dict[str, Dict[str, Any]] = {}
    for h in info["hosts"]:
        chain = _group_chain(info["groups"], h)
        raw: Dict[str, Any] = {}
        for g in chain:
            if g not in gv_cache:
                gv_cache[g] = {**_vars_dir(base, "group_vars", g), **(details.get("group_vars", {}).get(g) or {})}
            raw.update(gv_cache[g])
        raw.update(details.get("host_vars", {}).get(h) or {})
        raw.update(_vars_dir(base, "host_vars", h))
        d = _safe_details(raw)
        conn = d.get("connection") or ("local" if h in _LOCAL_NAMES else "ssh")
        d["connection"] = "winrm" if conn in ("winrm", "psrp") else conn
        d["groups"] = [g for g in chain if g not in ("all", "ungrouped")]
        out[h] = d
    return out


def parsed(path: Path) -> Dict[str, Any]:
    info = inspect_file(path) or {"format": "ini", "hosts": [], "groups": {}}
    details: Dict[str, Any] = {}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        if info["format"] == "yaml":
            parse_yaml(yaml.safe_load(text), details)
        else:
            parse_ini(text, details)
    except (OSError, yaml.YAMLError):
        details = {}
    per_host = host_details(path, info, details)
    groups = [{"name": n, "hosts": g["hosts"], "children": g["children"], "host_count": len(g["hosts"])}
              for n, g in info["groups"].items() if n not in ("all", "ungrouped")]
    return {"format": info["format"], "hosts": [{"name": h, **per_host.get(h, {})} for h in info["hosts"]],
            "groups": groups}


# ── Validation (Inventory Manager saves) ──────────────────────────────────────

_HEADER_RE = re.compile(r"^\[([A-Za-z0-9_.\-]+)(?::(vars|children))?\]\s*(?:[#;].*)?$")
_VAR_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_HOST_RE = re.compile(r"^[A-Za-z0-9_.\-:\[\]@]+$")


def content_etag(text: str) -> str:
    """Short content hash used to detect concurrent edits."""
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def validate_ini(text: str) -> List[Dict[str, Any]]:
    """Syntax problems in an INI inventory: [{line, message}] (empty when valid)."""
    errors: List[Dict[str, Any]] = []
    kind = "hosts"
    for no, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("["):
            m = _HEADER_RE.match(line)
            if not m:
                errors.append({"line": no, "message": f"Malformed section header: {line[:60]}"})
                kind = "invalid"
            else:
                kind = m.group(2) or "hosts"
            continue
        if kind == "invalid":
            continue
        if kind == "vars":
            key = line.split("=", 1)[0].strip()
            if "=" not in line or not _VAR_KEY_RE.match(key):
                errors.append({"line": no, "message": "Group variables must be key=value with a valid variable name"})
            continue
        if kind == "children":
            if not re.match(r"^[A-Za-z0-9_.\-]+$", line.split("#")[0].strip()):
                errors.append({"line": no, "message": f"Child entries must be a single group name: {line[:60]}"})
            continue
        try:
            parts = shlex.split(line, comments=True)
        except ValueError:
            errors.append({"line": no, "message": "Unbalanced quotes in host line"})
            continue
        if not parts:
            continue
        if not _HOST_RE.match(parts[0]) or "=" in parts[0]:
            errors.append({"line": no, "message": f"Invalid host name: {parts[0][:60]}"})
            continue
        for p in parts[1:]:
            k = p.split("=", 1)[0]
            if "=" not in p or not _VAR_KEY_RE.match(k):
                errors.append({"line": no, "message": f"Host variables must be key=value (got '{p[:40]}')"})
                break
    return errors


def validate_yaml(text: str) -> List[Dict[str, Any]]:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        return [{"line": (mark.line + 1) if mark else 1, "message": str(getattr(exc, "problem", None) or exc)[:200]}]
    if data is None:
        return []
    if not isinstance(data, dict) or not all(v is None or isinstance(v, dict) for v in data.values()):
        return [{"line": 1, "message": "A YAML inventory must map group names to hosts / children / vars"}]
    return []


def validate(text: str, fmt: str) -> List[Dict[str, Any]]:
    return validate_yaml(text) if fmt == "yaml" else validate_ini(text)
