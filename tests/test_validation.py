import json

import pytest

from app.core import ansible_env, galaxy_manager as gm, package_manager as pm
from app.core.redaction import REDACTED, make_output_scrubber, redact_command, redact_text, redact_vars
from app.core.settings_manager import settings_manager


# ── Redaction ─────────────────────────────────────────────────────────────────

def test_redact_vars_masks_secrets_and_drops_internal_keys():
    data = {
        "ansible_password": "hunter2",
        "db": {"admin_password": "x", "host": "db1"},
        "api_token": "t",
        "region": "ap-hyderabad-1",
        "__ssh_private_key_content": "-----BEGIN RSA PRIVATE KEY-----...",
        "empty_password": "",
    }
    out = redact_vars(data)
    assert out["ansible_password"] == REDACTED
    assert out["db"] == {"admin_password": REDACTED, "host": "db1"}
    assert out["api_token"] == REDACTED
    assert out["region"] == "ap-hyderabad-1"
    assert "__ssh_private_key_content" not in out
    assert out["empty_password"] == ""


def test_redact_text_masks_pem_blocks():
    text = "before\n-----BEGIN OPENSSH PRIVATE KEY-----\nabc\ndef\n-----END OPENSSH PRIVATE KEY-----\nafter"
    out = redact_text(text)
    assert "abc" not in out and "before" in out and "after" in out


def test_redact_command_masks_extra_vars_json():
    cmd = ["ansible-playbook", "-i", "inv", "x.yml", "--extra-vars", json.dumps({"user_password": "p", "a": 1})]
    out = redact_command(cmd)
    assert json.loads(out[-1]) == {"user_password": REDACTED, "a": 1}
    assert cmd[-1] != out[-1]  # original untouched


def test_output_scrubber_masks_secret_values():
    scrub = make_output_scrubber({
        "db_password": "hunter2", "nested": {"api_token": "tok-123456"}, "region": "us-east-1",
        "__ssh_private_key_content": "-----BEGIN KEY-----\nAAAABBBBCCCC\n-----END KEY-----",
    })
    out = scrub('ok: [h] => {"msg": "pw=hunter2 token=tok-123456 region=us-east-1 key=AAAABBBBCCCC"}')
    assert "hunter2" not in out and "tok-123456" not in out and "AAAABBBBCCCC" not in out
    assert "us-east-1" in out
    assert make_output_scrubber({})("plain") == "plain"


# ── pip requirement validation ────────────────────────────────────────────────

@pytest.mark.parametrize("name,version,op,expected", [
    ("oci", None, "==", "oci"),
    ("oci==2.160.0", None, "==", "oci==2.160.0"),
    ("oci", "2.160.0", "==", "oci==2.160.0"),
    ("requests[socks]>=2.31", None, "==", "requests[socks]>=2.31"),
    ("jmespath", "1.0", ">=", "jmespath>=1.0"),
])
def test_build_requirement_valid(name, version, op, expected):
    assert pm.build_requirement(name, version, op) == expected


@pytest.mark.parametrize("name,version", [
    ("", None),
    ("-r requirements.txt", None),
    ("--index-url=http://evil", None),
    ("oci; os_name == 'nt'", None),
    ("pkg @ https://example.com/pkg.whl", None),
    ("git+https://github.com/x/y", None),
    ("../etc/passwd", None),
    ("oci ==1.0 --pre", None),
    ("oci==1.0", "2.0"),
    ("oci", "1.0; rm -rf /"),
    ("oci", "1.0 --pre"),
])
def test_build_requirement_rejects_unsafe_input(name, version):
    with pytest.raises(pm.PackageError):
        pm.build_requirement(name, version)


def test_build_requirement_rejects_unknown_operator():
    with pytest.raises(pm.PackageError):
        pm.build_requirement("oci", "1.0", "=~")


def test_protected_packages_include_core():
    prot = pm.protected_packages()
    assert {"pip", "ansible-core", "fastapi", "uvicorn"} <= prot


# ── Galaxy validation ─────────────────────────────────────────────────────────

def test_validate_role():
    assert gm.validate_role("geerlingguy.docker") == "geerlingguy.docker"
    assert gm.validate_role("geerlingguy.nginx", "3.2.0") == "geerlingguy.nginx,3.2.0"
    for bad in ("docker", "../x.y", "a.b,1.0", "a.b --force", "-p.x"):
        with pytest.raises(gm.GalaxyError):
            gm.validate_role(bad)
    with pytest.raises(gm.GalaxyError):
        gm.validate_role("a.b", "1.0,evil")


def test_validate_collection():
    assert gm.validate_collection("community.general") == "community.general"
    assert gm.validate_collection("oracle.oci", "5.5.0") == "oracle.oci:==5.5.0"
    assert gm.validate_collection("oracle.oci", "5.0.0", ">=") == "oracle.oci:>=5.0.0"
    for bad in ("Community.General", "community", "community.general:1.0", "a.b/../c", "--force.x"):
        with pytest.raises(gm.GalaxyError):
            gm.validate_collection(bad)
    with pytest.raises(gm.GalaxyError):
        gm.validate_collection("a.b", "1.0", "=")


# ── Environment resolution ────────────────────────────────────────────────────

def test_shared_dir_validation():
    assert ansible_env.validate_shared_dir("galaxy") == "galaxy"
    assert ansible_env.validate_shared_dir("deps/galaxy/") == "deps/galaxy"
    for bad in ("", "/abs", "../up", "a/../b", ".hidden", "sp ace"):
        with pytest.raises(ansible_env.InvalidGalaxyDir):
            ansible_env.validate_shared_dir(bad)


def test_galaxy_target_scopes(paths):
    t = ansible_env.galaxy_target()
    assert t.scope == "shared"
    assert t.roles_path == paths["base"] / "galaxy" / "roles"
    assert t.collections_path == paths["base"] / "galaxy" / "collections"
    settings_manager.update({"galaxy_install_scope": "user"})
    t = ansible_env.galaxy_target()
    assert t.roles_path == paths["home"] / ".ansible" / "roles"


def test_build_env_respects_ansible_cfg_and_adds_target(tmp_path, paths, monkeypatch):
    monkeypatch.delenv("ANSIBLE_ROLES_PATH", raising=False)
    (tmp_path / "ansible.cfg").write_text("[defaults]\nroles_path = ./myroles:/opt/roles\ncollections_path = ./colls\n")
    env = ansible_env.build_ansible_env(tmp_path)
    roles = env["ANSIBLE_ROLES_PATH"].split(":")
    assert roles[0] == str(tmp_path / "myroles")
    assert roles[1] == "/opt/roles"
    assert str(paths["base"] / "galaxy" / "roles") in roles
    assert roles.index(str(paths["base"] / "galaxy" / "roles")) < roles.index(str(paths["home"] / ".ansible" / "roles"))
    colls = env["ANSIBLE_COLLECTIONS_PATH"].split(":")
    assert colls[0] == str(tmp_path / "colls")
    assert str(paths["base"] / "galaxy" / "collections") in colls


def test_build_env_exports_oci_config(tmp_path):
    settings_manager.update({"playbook_oci_config_file": "/app/data/secrets/oci/config"})
    assert ansible_env.build_ansible_env(tmp_path)["OCI_CONFIG_FILE"] == "/app/data/secrets/oci/config"


def test_ansible_python_follows_shebang(paths):
    # conftest installs a fake ansible-playbook whose shebang is the test interpreter
    import sys
    assert ansible_env.ansible_python() == sys.executable


def test_ui_pip_installs_go_to_the_data_volume(paths, monkeypatch):
    import asyncio, os
    from app.core import ansible_env, package_manager as pm
    base = ansible_env.enable_persistent_packages()
    assert base == paths["data"].resolve() / "python" and os.environ["PYTHONUSERBASE"] == str(base)
    assert ansible_env.build_ansible_env()["PYTHONUSERBASE"] == str(base)       # playbook runs see them

    async def fake_manageable(env_id):
        return {"manageable": True, "persistent_dir": str(base)}
    started = {}
    monkeypatch.setattr(pm, "_require_manageable", fake_manageable)
    monkeypatch.setattr(pm.job_manager, "start", lambda **kw: started.update(kw) or "job")
    asyncio.run(pm.install("ansible", "oci==2.160.0", "admin"))
    assert "--user" in started["command"] and started["command"][-1] == "oci==2.160.0"
