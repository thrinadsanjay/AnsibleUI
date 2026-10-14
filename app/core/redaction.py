"""
Secret redaction helpers.

Used wherever user-supplied variables or command lines are written to logs,
the status log, or API responses, so passwords, private keys and tokens never
leave the process in clear text.
"""

import json
import re
from typing import Any, Callable, Dict, List

REDACTED = "********"

# Variable names that hold secrets (matched case-insensitively, anywhere in the key)
_SECRET_KEY_RE = re.compile(
    r"(pass(word|wd|phrase)?|secret|token|private_?key|key_?content|api_?key|"
    r"credential|vault_?pass|become_pass|client_secret|auth_?key)",
    re.IGNORECASE,
)

# PEM blocks that may appear inside free text
_PEM_RE = re.compile(
    r"-----BEGIN ([A-Z0-9 ]*PRIVATE KEY)-----.*?-----END \1-----",
    re.DOTALL,
)


def is_secret_key(key: str) -> bool:
    """Return True when a variable/setting name looks like it holds a secret."""
    return bool(_SECRET_KEY_RE.search(str(key)))


def redact_vars(data: Any) -> Any:
    """
    Return a deep copy of *data* with secret values masked.

    Keys starting with ``__`` are internal transport fields (e.g. the SSH key
    content passed to the executor) and are dropped entirely.
    """
    if isinstance(data, dict):
        out: Dict[str, Any] = {}
        for k, v in data.items():
            if str(k).startswith("__"):
                continue
            if is_secret_key(k) and v not in (None, "", [], {}):
                out[k] = REDACTED
            else:
                out[k] = redact_vars(v)
        return out
    if isinstance(data, list):
        return [redact_vars(v) for v in data]
    if isinstance(data, str):
        return redact_text(data)
    return data


def redact_text(text: str) -> str:
    """Mask PEM private-key blocks inside free text."""
    if not text or "PRIVATE KEY" not in text:
        return text
    return _PEM_RE.sub(lambda m: f"-----BEGIN {m.group(1)}----- {REDACTED} -----END {m.group(1)}-----", text)


def redact_command(cmd: List[str]) -> List[str]:
    """
    Return a printable copy of an ansible command line with the JSON passed to
    ``--extra-vars`` / ``-e`` redacted.
    """
    out: List[str] = []
    redact_next = False
    for part in cmd:
        if redact_next:
            redact_next = False
            try:
                out.append(json.dumps(redact_vars(json.loads(part))))
            except (ValueError, TypeError):
                out.append(REDACTED)
            continue
        if part in ("--extra-vars", "-e"):
            redact_next = True
        out.append(part)
    return out


def _secret_values(data: Any, secret_parent: bool = False) -> List[str]:
    found: List[str] = []
    if isinstance(data, dict):
        for k, v in data.items():
            found += _secret_values(v, secret_parent or str(k).startswith("__") or is_secret_key(k))
    elif isinstance(data, list):
        for v in data:
            found += _secret_values(v, secret_parent)
    elif secret_parent and isinstance(data, (str, int)) and not isinstance(data, bool):
        text = str(data)
        # multi-line secrets (keys) are matched line by line; values shorter than
        # 4 characters are skipped to avoid masking unrelated text
        found += [line.strip() for line in text.splitlines() if len(line.strip()) >= 4]
    return found


def make_output_scrubber(extra_vars: Any) -> Callable[[str], str]:
    """
    Return a function that masks the *values* of secret variables (passwords,
    keys, tokens passed as extra vars) wherever they appear in playbook output,
    e.g. when a task prints them with ``debug``.
    """
    values = sorted(set(_secret_values(extra_vars or {})), key=len, reverse=True)
    if not values:
        return redact_text

    def scrub(text: str) -> str:
        for v in values:
            if v in text:
                text = text.replace(v, REDACTED)
        return redact_text(text)

    return scrub
