"""
Test bootstrap: isolate every filesystem location the app touches *before*
the application modules are imported (they resolve paths at import time).
"""

import os
import stat
import sys
import tempfile
from pathlib import Path

import pytest

_ROOT = Path(tempfile.mkdtemp(prefix="ansibleui-tests-"))
HOME = _ROOT / "home"
DATA = _ROOT / "data"
BASE = _ROOT / "ansible_data"
LOGS = _ROOT / "logs"
BIN = _ROOT / "bin"
for d in (HOME, DATA, BASE / "playbooks", BASE / "roles", BASE / "inventory", LOGS, BIN):
    d.mkdir(parents=True, exist_ok=True)
(BASE / "inventory" / "inventory.ini").write_text("[all]\nlocalhost ansible_connection=local\n")

os.environ.update({
    "HOME": str(HOME),
    "DB_DIR": str(DATA),
    "BASE_PATH": str(BASE),
    "ANSIBLEUI_LOG_DIR": str(LOGS),
    "ADMIN_USERNAME": "admin",
    "ADMIN_PASSWORD": "admin123",
    "PATH": f"{BIN}{os.pathsep}{os.environ.get('PATH', '')}",
})
os.environ.pop("ANSIBLE_CONFIG", None)
os.environ.pop("OCI_CONFIG_FILE", None)

FAKE_PLAYBOOK = f"""#!{sys.executable}
import json, os, subprocess, sys, time
mode = os.environ.get("FAKE_PB_MODE", "ok")
record = os.environ.get("FAKE_PB_RECORD")
if record:
    secret_files = {{}}
    try:
        ev = json.loads(sys.argv[sys.argv.index("--extra-vars") + 1])
        for k, v in ev.items():
            if isinstance(v, str) and "ansibleui_secrets_" in v and os.path.isfile(v):
                secret_files[k] = {{"content": open(v).read(), "mode": oct(os.stat(v).st_mode & 0o777)}}
    except (ValueError, IndexError):
        pass
    with open(record, "w") as fh:
        json.dump({{"argv": sys.argv, "roles": os.environ.get("ANSIBLE_ROLES_PATH"),
                   "collections": os.environ.get("ANSIBLE_COLLECTIONS_PATH"),
                   "oci": os.environ.get("OCI_CONFIG_FILE"), "secret_files": secret_files}}, fh)
print("PLAY [demo] *****", flush=True)
print("TASK [first] *****", flush=True)
print("ok: [localhost]", flush=True)
sys.stderr.write("[WARNING]: sample warning\\n"); sys.stderr.flush()
if mode == "slow":
    child = subprocess.Popen(["sleep", "300"])
    with open(os.environ["FAKE_PB_CHILD_PID"], "w") as fh:
        fh.write(str(child.pid))
    for i in range(600):
        print(f"progress {{i}}", flush=True)
        time.sleep(0.05)
if mode == "echo":
    print("args: " + " ".join(sys.argv[1:]), flush=True)
if mode == "burst":
    for i in range(3000):
        print(f"burst line {{i}}")
    sys.stdout.flush()
failed = 1 if mode == "fail" else 0
if failed:
    print('fatal: [localhost]: FAILED! => {{"msg": "boom"}}', flush=True)
print("")
print("PLAY RECAP *****")
print(f"localhost                  : ok=1    changed=0    unreachable=0    failed={{failed}}    skipped=0    rescued=0    ignored=0")
print("")
sys.exit(2 if failed else 0)
"""
_pb = BIN / "ansible-playbook"
_pb.write_text(FAKE_PLAYBOOK)
_pb.chmod(_pb.stat().st_mode | stat.S_IEXEC)

# Make the repository importable
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.settings_manager import settings_manager  # noqa: E402

settings_manager.config_path = DATA / "ansible_ui.conf"
settings_manager._settings = None


@pytest.fixture
def paths():
    return {"root": _ROOT, "home": HOME, "data": DATA, "base": BASE, "logs": LOGS, "bin": BIN}


@pytest.fixture
def playbook(paths):
    pb = paths["base"] / "playbooks" / "demo"
    pb.mkdir(parents=True, exist_ok=True)
    (pb / "main.yml").write_text("- hosts: all\n  tasks: []\n")
    return pb


@pytest.fixture(autouse=True)
def _reset_settings():
    settings_manager.reset_to_defaults()
    yield
