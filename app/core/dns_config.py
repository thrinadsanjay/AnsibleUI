"""
DNS resolver settings of the container the app runs in (Settings → Network & DNS).

Only one file is ever touched: the resolver config (``/etc/resolv.conf``; the
path can be changed with ``ANSIBLEUI_RESOLV_CONF`` for tests, never through the
API). Input is limited to IP addresses, domain names and an allow-list of
resolver options, so nothing else can be written into the file.

How long a change lasts depends on where the app runs:

* Proxmox LXC: Proxmox rewrites the file from the CT's ``nameserver`` /
  ``searchdomain`` settings on every start, unless ``/etc/.pve-ignore.resolv.conf``
  exists. "Keep after restart" creates that marker.
* Docker: the engine manages the file; edits last until the container is
  recreated. Use ``dns:`` in docker-compose.yml for a permanent change.
* systemd-resolved (file is a symlink to the stub): not edited here.
"""

import ipaddress
import json
import os
import re
import shutil
import socket
import struct
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

MAX_NAMESERVERS = 3                 # glibc uses at most three
MAX_SEARCH = 6
MAX_SEARCH_CHARS = 256
BACKUPS_KEPT = 10
HEADER = "# Managed by Ansible UI (Settings → Network & DNS)"

_DOMAIN_RE = re.compile(r"^(?=.{1,253}$)(?!-)[A-Za-z0-9-]{1,63}(?<!-)(\.(?!-)[A-Za-z0-9-]{1,63}(?<!-))*\.?$")
_FLAG_OPTIONS = {"rotate", "edns0", "single-request", "single-request-reopen", "use-vc",
                 "trust-ad", "no-aaaa", "inet6", "no-reload"}
_NUM_OPTIONS = {"ndots": (0, 15), "timeout": (1, 30), "attempts": (1, 5)}


class DnsError(ValueError):
    pass


# ── Paths / environment ──────────────────────────────────────────────────────

def resolv_path() -> Path:
    return Path(os.environ.get("ANSIBLEUI_RESOLV_CONF", "/etc/resolv.conf"))


def _pve_marker() -> Path:
    return resolv_path().parent / ".pve-ignore.resolv.conf"


def _backup_dir() -> Path:
    return Path(os.environ.get("DB_DIR", "./data")).resolve() / "backups" / "resolv"


def _saved_path() -> Path:
    """Settings to re-apply at start-up; lives in the data volume, so it survives a re-created container."""
    return Path(os.environ.get("DB_DIR", "./data")).resolve() / "network" / "dns.json"


def saved() -> Optional[Dict[str, List[str]]]:
    try:
        data = json.loads(_saved_path().read_text())
        return {k: list(data.get(k) or []) for k in ("nameservers", "search", "options")}
    except (OSError, ValueError):
        return None


def environment() -> Dict[str, Any]:
    """Where the app runs and what that means for a DNS change."""
    path = resolv_path()
    env = {"kind": "host", "label": "Host / VM", "persistence": "permanent",
           "note": "Changes are written to the system resolver configuration."}
    try:
        cgroup = Path("/proc/1/cgroup").read_text(errors="replace")
    except OSError:
        cgroup = ""
    container = os.environ.get("container", "")
    try:
        container = container or Path("/proc/1/environ").read_bytes().split(b"container=")[1].split(b"\0")[0].decode()
    except (OSError, IndexError):
        pass
    kept = saved() is not None
    if Path("/.dockerenv").exists() or "docker" in cgroup:
        env = {"kind": "docker", "label": "Docker container",
               "persistence": "permanent" if kept else "until-recreate",
               "note": ("Ansible UI re-applies these settings every time the container starts, including after "
                        "it is re-created (saved in the data volume)." if kept else
                        "Docker rebuilds this file when the container is re-created (from `dns:` in docker-compose.yml). "
                        "Tick “Keep these settings” to have Ansible UI re-apply them on every start.")}
    elif container == "lxc" or "/lxc" in cgroup or Path("/dev/lxc").exists():
        pve = _pve_marker().exists()
        env = {"kind": "lxc", "label": "LXC container (Proxmox)",
               "persistence": "permanent" if (pve or kept) else "until-restart",
               "note": ("Proxmox leaves this file alone and Ansible UI re-applies these settings on every start." if (pve and kept) else
                        "Proxmox leaves this file alone (/etc/.pve-ignore.resolv.conf exists)." if pve else
                        "Proxmox rewrites this file from the container's DNS settings on every start. "
                        "Tick “Keep these settings” to stop that, or change the CT's DNS in Proxmox.")}
    env["kept"] = kept
    env["keep_marker"] = env["kind"] == "lxc" and _pve_marker().exists()
    managed_by = None
    if path.is_symlink():
        target = os.readlink(path)
        if "systemd/resolve" in target:
            managed_by = "systemd-resolved"
        env["symlink"] = target
    env["managed_by"] = managed_by
    env["writable"] = managed_by is None and os.access(path.parent, os.W_OK) and (not path.exists() or os.access(path, os.W_OK))
    env["path"] = str(path)
    return env


# ── Parse / render ───────────────────────────────────────────────────────────

def parse(text: str) -> Dict[str, Any]:
    ns: List[str] = []
    search: List[str] = []
    options: List[str] = []
    other: List[str] = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].split(";", 1)[0].strip()
        if not line:
            continue
        key, _, rest = line.partition(" ")
        rest = rest.strip()
        if key == "nameserver" and rest:
            ns.append(rest.split()[0])
        elif key in ("search", "domain") and rest:
            search = rest.split()          # the last search/domain line wins
        elif key == "options":
            options += rest.split()
        else:
            other.append(line)
    return {"nameservers": ns, "search": search, "options": options, "other": other}


def validate(nameservers: List[str], search: List[str], options: List[str]) -> Dict[str, List[str]]:
    errors: List[str] = []
    ns_out: List[str] = []
    for n in nameservers:
        n = str(n).strip()
        if not n:
            continue
        try:
            ip = ipaddress.ip_address(n.split("%")[0])
        except ValueError:
            errors.append(f"“{n}” is not an IPv4 or IPv6 address")
            continue
        if ip.is_unspecified or ip.is_multicast:
            errors.append(f"{n} cannot be used as a DNS server")
            continue
        if n not in ns_out:
            ns_out.append(n)
    if not ns_out:
        errors.append("Add at least one DNS server")
    if len(ns_out) > MAX_NAMESERVERS:
        errors.append(f"At most {MAX_NAMESERVERS} DNS servers are used by the resolver")
    s_out: List[str] = []
    for d in search:
        d = str(d).strip().rstrip(".")
        if not d:
            continue
        if not _DOMAIN_RE.match(d):
            errors.append(f"“{d}” is not a valid domain name")
        elif d.lower() not in (x.lower() for x in s_out):
            s_out.append(d)
    if len(s_out) > MAX_SEARCH:
        errors.append(f"At most {MAX_SEARCH} search domains")
    if len(" ".join(s_out)) > MAX_SEARCH_CHARS:
        errors.append(f"Search domains may total at most {MAX_SEARCH_CHARS} characters")
    o_out: List[str] = []
    for o in options:
        o = str(o).strip()
        if not o:
            continue
        name, _, val = o.partition(":")
        if name in _FLAG_OPTIONS and not val:
            pass
        elif name in _NUM_OPTIONS and val.isdigit() and _NUM_OPTIONS[name][0] <= int(val) <= _NUM_OPTIONS[name][1]:
            pass
        else:
            lo_hi = _NUM_OPTIONS.get(name)
            errors.append(f"Unsupported option “{o}”" + (f" ({name} must be {lo_hi[0]}–{lo_hi[1]})" if lo_hi else ""))
            continue
        o_out = [x for x in o_out if x.partition(":")[0] != name] + [o]
    if errors:
        raise DnsError("; ".join(errors))
    return {"nameservers": ns_out, "search": s_out, "options": o_out}


def render(cfg: Dict[str, List[str]], user: str) -> str:
    lines = [HEADER, f"# Updated {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} by {re.sub(r'[^A-Za-z0-9_.@-]', '', user)[:64]}"]
    if cfg["search"]:
        lines.append("search " + " ".join(cfg["search"]))
    lines += [f"nameserver {n}" for n in cfg["nameservers"]]
    if cfg["options"]:
        lines.append("options " + " ".join(cfg["options"]))
    return "\n".join(lines) + "\n"


# ── Read / write ─────────────────────────────────────────────────────────────

def read() -> Dict[str, Any]:
    path = resolv_path()
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        text = ""
    except OSError as exc:
        raise DnsError(f"Cannot read {path}: {exc}")
    cfg = parse(text)
    return {**cfg, "raw": text, "managed_by_ui": text.startswith(HEADER),
            "environment": environment(), "backups": list_backups(), "saved": saved()}


def list_backups() -> List[Dict[str, Any]]:
    d = _backup_dir()
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.glob("resolv.conf.*"), reverse=True):
        try:
            cfg = parse(p.read_text(errors="replace"))
        except OSError:
            continue
        out.append({"id": p.name.split(".", 2)[-1], "nameservers": cfg["nameservers"], "search": cfg["search"],
                    "time": datetime.fromtimestamp(p.stat().st_mtime).isoformat()})
    return out


def _backup_current() -> Optional[str]:
    path = resolv_path()
    if not path.is_file():
        return None
    d = _backup_dir()
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    shutil.copy2(path, d / f"resolv.conf.{stamp}")
    for old in sorted(d.glob("resolv.conf.*"), reverse=True)[BACKUPS_KEPT:]:
        old.unlink(missing_ok=True)
    return stamp


def _write(text: str) -> None:
    env = environment()
    if env["managed_by"]:
        raise DnsError(f"{resolv_path()} is managed by {env['managed_by']}; change DNS there instead")
    if not env["writable"]:
        raise DnsError(f"{resolv_path()} is not writable by the application user")
    path = resolv_path()
    # Docker bind-mounts this file, so it must be rewritten in place (no rename over it).
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    try:
        os.chmod(path, 0o644)
    except OSError:
        pass


def apply(nameservers: List[str], search: List[str], options: List[str], user: str,
          keep_after_restart: Optional[bool] = None) -> Dict[str, Any]:
    cfg = validate(nameservers, search, options)
    backup = _backup_current()
    _write(render(cfg, user))
    env = environment()
    if keep_after_restart is not None:
        if env["kind"] == "lxc":
            marker = _pve_marker()
            if keep_after_restart:
                marker.touch(exist_ok=True)
            else:
                marker.unlink(missing_ok=True)
        _remember(cfg if keep_after_restart else None)
    elif saved() is not None:
        _remember(cfg)                       # already kept: keep the latest settings
    return {"config": cfg, "backup": backup}


def _remember(cfg: Optional[Dict[str, List[str]]]) -> None:
    path = _saved_path()
    if cfg is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2))
    os.replace(tmp, path)


def reapply_saved() -> Optional[str]:
    """
    At start-up: put the kept settings back if Docker / Proxmox replaced the file
    (container re-created or restarted). Returns a short status for the log.
    """
    cfg = saved()
    if cfg is None:
        return None
    env = environment()
    if env["managed_by"] or not env["writable"]:
        return f"kept DNS settings not applied: {resolv_path()} is not editable here"
    try:
        current = parse(resolv_path().read_text(errors="replace"))
    except OSError:
        current = {"nameservers": [], "search": [], "options": []}
    if all(current[k] == cfg[k] for k in ("nameservers", "search", "options")):
        return "kept DNS settings already in place"
    try:
        cfg = validate(cfg["nameservers"], cfg["search"], cfg["options"])
    except DnsError as exc:
        return f"kept DNS settings not applied: {exc}"
    _backup_current()
    _write(render(cfg, "startup"))
    return "kept DNS settings re-applied: " + ", ".join(cfg["nameservers"])


def restore(backup_id: str, user: str) -> Dict[str, Any]:
    if not re.match(r"^\d{8}-\d{6}-\d{6}$", backup_id or ""):
        raise DnsError("Unknown backup")
    src = _backup_dir() / f"resolv.conf.{backup_id}"
    if not src.is_file():
        raise DnsError("Unknown backup")
    cfg = parse(src.read_text(errors="replace"))
    # re-validate so a restored file can only contain what the UI allows
    return apply(cfg["nameservers"], cfg["search"], cfg["options"], user)


# ── Resolution test (no system resolver involved) ────────────────────────────

_QTYPES = {"A": 1, "AAAA": 28}


def _query(server: str, name: str, qtype: str, timeout: float, port: int = 53) -> Dict[str, Any]:
    tid = int.from_bytes(os.urandom(2), "big")
    qname = b"".join(bytes([len(p)]) + p.encode("idna") for p in name.rstrip(".").split(".")) + b"\0"
    packet = struct.pack(">HHHHHH", tid, 0x0100, 1, 0, 0, 0) + qname + struct.pack(">HH", _QTYPES[qtype], 1)
    family = socket.AF_INET6 if ":" in server else socket.AF_INET
    started = time.monotonic()
    with socket.socket(family, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        s.sendto(packet, (server, port))
        while True:
            data, _ = s.recvfrom(4096)
            if len(data) >= 12 and struct.unpack(">H", data[:2])[0] == tid:
                break
    ms = round((time.monotonic() - started) * 1000, 1)
    _, flags, qd, an, _, _ = struct.unpack(">HHHHHH", data[:12])
    rcode = flags & 0x000F
    pos = 12

    def skip_name(p: int) -> int:
        while True:
            ln = data[p]
            if ln == 0:
                return p + 1
            if ln & 0xC0 == 0xC0:
                return p + 2
            p += ln + 1

    for _ in range(qd):
        pos = skip_name(pos) + 4
    answers: List[str] = []
    for _ in range(an):
        pos = skip_name(pos)
        rtype, _, _, rdlen = struct.unpack(">HHIH", data[pos:pos + 10])
        pos += 10
        rdata = data[pos:pos + rdlen]
        pos += rdlen
        if rtype == 1 and rdlen == 4:
            answers.append(socket.inet_ntop(socket.AF_INET, rdata))
        elif rtype == 28 and rdlen == 16:
            answers.append(socket.inet_ntop(socket.AF_INET6, rdata))
    codes = {0: "ok", 2: "server failure", 3: "name not found", 5: "refused"}
    return {"ok": rcode == 0 and bool(answers), "rcode": codes.get(rcode, f"error {rcode}"), "answers": answers, "ms": ms}


def test_servers(nameservers: List[str], name: str, timeout: float = 2.0) -> List[Dict[str, Any]]:
    """Ask each server directly for *name* (A, then AAAA)."""
    if not _DOMAIN_RE.match(name or ""):
        raise DnsError("Enter a valid host name to look up")
    cfg = validate(nameservers, [], [])
    results = []
    for server in cfg["nameservers"]:
        res: Dict[str, Any] = {"server": server}
        try:
            r = _query(server, name, "A", timeout)
            if not r["answers"] and r["rcode"] == "ok":
                r = _query(server, name, "AAAA", timeout)
            res.update(r)
        except socket.timeout:
            res.update(ok=False, rcode="no reply (timeout)", answers=[], ms=None)
        except OSError as exc:
            res.update(ok=False, rcode=f"unreachable ({exc.strerror or exc})", answers=[], ms=None)
        results.append(res)
    return results


def system_lookup(name: str) -> Dict[str, Any]:
    """Resolve *name* through the system resolver (what playbooks will see)."""
    if not _DOMAIN_RE.match(name or ""):
        raise DnsError("Enter a valid host name to look up")
    started = time.monotonic()
    try:
        infos = socket.getaddrinfo(name, None, proto=socket.IPPROTO_TCP)
        addrs = sorted({i[4][0] for i in infos})
        return {"ok": True, "answers": addrs, "ms": round((time.monotonic() - started) * 1000, 1)}
    except socket.gaierror as exc:
        return {"ok": False, "answers": [], "error": exc.strerror, "ms": round((time.monotonic() - started) * 1000, 1)}
