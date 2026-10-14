"""
Centralised logging utilities for AnsibleUI.

Log structure
─────────────
logs/
  app.log                      ← general application events (RotatingFileHandler)
  error.log                    ← errors only (RotatingFileHandler)
  playbook_status.log          ← one JSON line per playbook execution (append-only)
  playbooks/
    <playbook_name>/
      2026-04-02_10-30-00.log  ← full stdout/stderr for that specific run
"""

import logging
import os
import json
import re
from datetime import datetime
from logging.handlers import RotatingFileHandler

# ── Directories ───────────────────────────────────────────────────────────────
# Resolve to <project_root>/logs regardless of where this module lives.
LOG_DIR = os.path.abspath(
    os.environ.get('ANSIBLEUI_LOG_DIR')
    or os.path.join(os.path.dirname(__file__), '..', '..', 'logs')
)
PLAYBOOK_LOGS_DIR = os.path.join(LOG_DIR, 'playbooks')
STATUS_LOG_PATH   = os.path.join(LOG_DIR, 'playbook_status.log')

os.makedirs(LOG_DIR, exist_ok=True)
os.makedirs(PLAYBOOK_LOGS_DIR, exist_ok=True)

# ── App logger ────────────────────────────────────────────────────────────────
app_logger = logging.getLogger('ansibleui.app')
if not app_logger.handlers:
    _ah = RotatingFileHandler(
        os.path.join(LOG_DIR, 'app.log'),
        maxBytes=5 * 1024 * 1024, backupCount=5, encoding='utf-8'
    )
    _ah.setFormatter(logging.Formatter('%(asctime)s %(levelname)-8s %(message)s'))
    app_logger.setLevel(logging.INFO)
    app_logger.addHandler(_ah)

# ── Error logger ──────────────────────────────────────────────────────────────
error_logger = logging.getLogger('ansibleui.error')
if not error_logger.handlers:
    _eh = RotatingFileHandler(
        os.path.join(LOG_DIR, 'error.log'),
        maxBytes=5 * 1024 * 1024, backupCount=5, encoding='utf-8'
    )
    _eh.setFormatter(logging.Formatter('%(asctime)s %(levelname)-8s %(message)s'))
    error_logger.setLevel(logging.ERROR)
    error_logger.addHandler(_eh)


# ── Per-execution log helpers ─────────────────────────────────────────────────

def _safe_playbook_name(name: str) -> str:
    """Sanitise a playbook name for use as a directory / file component."""
    return (
        name
        .replace('/', '_')
        .replace('\\', '_')
        .replace('..', '_')
        .replace(' ', '_')
    )


def get_execution_log_path(playbook_name: str, ts: datetime) -> str:
    """
    Return the absolute path for a per-execution log file and ensure
    the containing directory exists.

    Path pattern:  logs/playbooks/<safe_name>/<YYYY-MM-DD_HH-MM-SS>.log
    """
    safe_name = _safe_playbook_name(playbook_name)
    pb_dir = os.path.join(PLAYBOOK_LOGS_DIR, safe_name)
    os.makedirs(pb_dir, exist_ok=True)
    filename = ts.strftime('%Y-%m-%d_%H-%M-%S') + '.log'
    return os.path.join(pb_dir, filename)


def get_execution_files_dir(playbook_name: str, execution_id: str) -> str:
    """
    Return the directory path that stores files generated during a specific execution.

    Path pattern:  logs/playbooks/<safe_name>/<execution_id>/
    The directory is NOT created here — callers are responsible.
    """
    safe_name = _safe_playbook_name(playbook_name)
    return os.path.join(PLAYBOOK_LOGS_DIR, safe_name, execution_id)


def write_status_entry(entry: dict) -> None:
    """Append one JSON line to logs/playbook_status.log."""
    try:
        with open(STATUS_LOG_PATH, 'a', encoding='utf-8') as f:
            f.write(json.dumps(entry, default=str) + '\n')
    except Exception as exc:
        error_logger.error(f"Failed to write status entry: {exc}")


def read_status_log(limit: int = 100) -> list:
    """
    Return the *limit* most-recent JSON entries from playbook_status.log,
    newest first.  Malformed lines are silently skipped.
    """
    if not os.path.exists(STATUS_LOG_PATH):
        return []
    with open(STATUS_LOG_PATH, 'r', encoding='utf-8') as f:
        lines = [ln.strip() for ln in f if ln.strip()]
    entries = []
    for line in reversed(lines):
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            pass
        if len(entries) >= limit:
            break
    return entries


def parse_play_recap(stdout: str) -> dict:
    """
    Parse the PLAY RECAP section from ansible-playbook stdout.

    Returns a dict keyed by hostname (plus a synthetic ``_totals`` key):
        {
            "web01":   {"ok": 5, "changed": 2, "failed": 0, "unreachable": 0,
                        "skipped": 1, "rescued": 0, "ignored": 0},
            "_totals": {"ok": 5, "changed": 2, "failed": 0, "unreachable": 0,
                        "skipped": 1, "rescued": 0, "ignored": 0}
        }
    Returns {"_totals": {...zeros...}} when no recap section is found.
    """
    zero_totals: dict = {
        "ok": 0, "changed": 0, "failed": 0,
        "unreachable": 0, "skipped": 0, "rescued": 0, "ignored": 0
    }
    recap: dict = {}
    totals: dict = dict(zero_totals)

    recap_section = re.search(
        r'PLAY RECAP \*+\n(.*?)(?:\n\n|\Z)', stdout, re.DOTALL
    )
    if not recap_section:
        return {"_totals": totals}

    pattern = re.compile(
        r'(\S+)\s+:\s+'
        r'ok=(\d+)\s+'
        r'changed=(\d+)\s+'
        r'unreachable=(\d+)\s+'
        r'failed=(\d+)'
        r'(?:\s+skipped=(\d+))?'
        r'(?:\s+rescued=(\d+))?'
        r'(?:\s+ignored=(\d+))?'
    )
    for line in recap_section.group(1).splitlines():
        m = pattern.search(line)
        if m:
            host = m.group(1)
            host_stats = {
                "ok":          int(m.group(2)),
                "changed":     int(m.group(3)),
                "unreachable": int(m.group(4)),
                "failed":      int(m.group(5)),
                "skipped":     int(m.group(6) or 0),
                "rescued":     int(m.group(7) or 0),
                "ignored":     int(m.group(8) or 0),
            }
            recap[host] = host_stats
            for k in totals:
                totals[k] += host_stats.get(k, 0)

    recap["_totals"] = totals
    return recap
