"""Inventory discovery (Run Settings → Inventory source / file) and mode-dependent fields."""

import pytest
from fastapi.testclient import TestClient

from app.auth.utils import create_session_token
from app.core import inventory_sources as inv
from app.core.executor import ExecutionStatus, PlaybookExecutor
from app.core.playbook_scanner import Playbook, PlaybookScanner
from app.main import app

INI = "[web]\nweb1 ansible_host=10.0.0.1\nweb2\n\n[db]\ndb1\n\n[prod:children]\nweb\ndb\n\n[web:vars]\nx=1\n"
YAML = "all:\n  children:\n    app:\n      hosts:\n        app1: {}\n        app2: {}\n"


@pytest.fixture
def inv_playbook(paths):
    pb = paths["base"] / "playbooks" / "invdemo"
    (pb / "envs").mkdir(parents=True, exist_ok=True)
    (pb / "roles" / "r1").mkdir(parents=True, exist_ok=True)
    (pb / "main.yml").write_text("- hosts: all\n  tasks: []\n")
    (pb / "inventory.ini").write_text(INI)
    (pb / "envs" / "staging.yml").write_text(YAML)
    (pb / "vars.yml").write_text("region: x\n")                       # not an inventory
    (pb / "ui_schema.yml").write_text("fields: []\n")
    (pb / "roles" / "r1" / "hosts").write_text("[x]\nnope\n")           # inside a role → skipped
    (pb / ".hidden.ini").write_text("[x]\nnope\n")
    return pb


def test_parse_ini_and_yaml():
    hosts, groups = inv.parse_ini(INI)
    assert hosts == ["web1", "web2", "db1"]
    assert groups["prod"]["children"] == ["web", "db"]
    assert groups["web"]["hosts"] == ["web1", "web2"]
    hosts, groups = inv.parse_yaml({"all": {"children": {"app": {"hosts": {"app1": None, "app2": None}}}}})
    assert hosts == ["app1", "app2"] and groups["all"]["children"] == ["app"]


def test_discover_only_inventory_files(inv_playbook):
    found = {x["file"]: x for x in inv.discover(inv_playbook)}
    assert set(found) == {"inventory.ini", "envs/staging.yml"}
    assert found["inventory.ini"]["format"] == "ini" and found["inventory.ini"]["host_count"] == 3
    assert found["envs/staging.yml"]["format"] == "yaml" and found["envs/staging.yml"]["host_count"] == 2


def test_sources_prefer_playbook_inventory(inv_playbook, paths):
    s = inv.sources_for(inv_playbook, paths["base"] / "inventory" / "inventory.ini")
    assert s["default"] == {"source": "playbook", "file": "inventory.ini"}
    assert [x["file"] for x in s["master"]] == ["inventory.ini"]


@pytest.mark.parametrize("rel", ["../demo/main.yml", "/etc/hosts", "vars.yml", "roles/r1/hosts", "missing.ini", ""])
def test_resolve_rejects_anything_not_discovered(inv_playbook, paths, rel):
    assert inv.resolve(inv_playbook, paths["base"] / "inventory" / "inventory.ini", "playbook", rel) is None


def test_resolve_accepts_discovered(inv_playbook, paths):
    p = inv.resolve(inv_playbook, paths["base"] / "inventory" / "inventory.ini", "playbook", "envs/staging.yml")
    assert p == (inv_playbook / "envs" / "staging.yml").resolve()


async def test_executor_uses_chosen_file_and_rejects_unknown(inv_playbook, paths, monkeypatch, tmp_path):
    import json
    ex = PlaybookExecutor(playbooks_dir=paths["base"] / "playbooks",
                          inventory_path=paths["base"] / "inventory" / "inventory.ini", timeout=60)
    record = tmp_path / "rec.json"
    monkeypatch.setenv("FAKE_PB_MODE", "ok")
    monkeypatch.setenv("FAKE_PB_RECORD", str(record))
    ok = await ex.execute("invdemo", execution_id="inv00001", inventory_file="envs/staging.yml")
    assert ok.status == ExecutionStatus.SUCCESS
    argv = json.loads(record.read_text())["argv"]
    assert str((inv_playbook / "envs" / "staging.yml").resolve()) in argv

    record.unlink()
    bad = await ex.execute("invdemo", execution_id="inv00002", inventory_file="../../etc/hosts")
    assert bad.status == ExecutionStatus.FAILED and "Inventory file not available" in bad.stderr
    assert not record.exists()                       # ansible-playbook never started
    assert ex.get_stream("inv00002").closed


def test_sources_api(inv_playbook):
    with TestClient(app) as c:
        c.cookies.set("ansible_session", create_session_token("admin"))
        r = c.get("/api/inventory/sources/invdemo")
        assert r.status_code == 200, r.text
        body = r.json()
        assert {x["file"] for x in body["playbook"]} == {"inventory.ini", "envs/staging.yml"}
        p = c.get("/api/inventory/sources/invdemo/parsed", params={"source": "playbook", "file": "inventory.ini"}).json()
        assert [h["name"] for h in p["hosts"]] == ["web1", "web2", "db1"]
        assert {g["name"] for g in p["groups"]} == {"web", "db", "prod"}
        assert c.get("/api/inventory/sources/invdemo/parsed", params={"file": "vars.yml"}).status_code == 404
        assert c.get("/api/inventory/sources/invdemo/parsed", params={"source": "x", "file": "a"}).status_code == 422
        assert c.get("/api/inventory/sources/..%2Fetc").status_code == 404
        r = c.post("/api/execute/async", json={"playbook_name": "invdemo", "inventory_file": "/etc/passwd"})
        assert r.status_code == 400


def test_scanner_mode_field_and_in_rules(tmp_path):
    scanner = PlaybookScanner.__new__(PlaybookScanner)
    pb = Playbook(name="m", path=tmp_path)
    scanner._apply_schema(pb, {"fields": [
        {"name": "operation_mode", "type": "select", "options": ["create", "delete"]},
        {"name": "size", "type": "number",
         "dependencies": [{"action": "show", "source_field": "operation_mode", "operator": "in", "value": "create"}]},
        {"name": "bad", "type": "text",
         "dependencies": [{"action": "show", "source_field": "operation_mode", "operator": "regex", "value": "x"}]},
    ]})
    assert pb.mode_field == "operation_mode"
    fields = {f.name: f for f in pb.fields}
    assert fields["size"].dependencies == [
        {"action": "show", "source_field": "operation_mode", "operator": "in", "value": ["create"]}]
    assert fields["bad"].dependencies == []


def test_parsed_host_details_are_allow_listed(tmp_path):
    (tmp_path / "group_vars").mkdir()
    (tmp_path / "group_vars" / "web.yml").write_text("ansible_user: webadmin\nansible_password: GVSECRET\n")
    (tmp_path / "group_vars" / "all.yml").write_text("$ANSIBLE_VAULT;1.1;AES256\n6162\n")   # vaulted → skipped
    (tmp_path / "host_vars").mkdir()
    (tmp_path / "host_vars" / "web2.yml").write_text("ansible_host: 10.0.0.2\n")
    inv_file = tmp_path / "inventory.ini"
    inv_file.write_text(
        "[web]\nweb1 ansible_host=10.0.0.1 ansible_user=deploy ansible_ssh_pass=HOSTSECRET\nweb2\n"
        "[win]\nwin1 ansible_host=10.0.0.9 ansible_connection=winrm ansible_port=5986 ansible_password='WINSECRET'\n"
        "[win:vars]\nansible_user=Administrator\n"
        "[prod:children]\nweb\nwin\n"
        "[local]\nlocalhost\n")
    out = inv.parsed(inv_file)
    hosts = {h["name"]: h for h in out["hosts"]}
    assert hosts["web1"] == {"name": "web1", "address": "10.0.0.1", "user": "deploy", "connection": "ssh",
                             "groups": ["prod", "web"]}
    assert hosts["web2"]["user"] == "webadmin" and hosts["web2"]["address"] == "10.0.0.2"
    assert hosts["win1"]["connection"] == "winrm" and hosts["win1"]["port"] == "5986"
    assert hosts["win1"]["user"] == "Administrator"
    assert hosts["localhost"]["connection"] == "local"
    blob = repr(out)
    for secret in ("HOSTSECRET", "WINSECRET", "GVSECRET", "ANSIBLE_VAULT"):
        assert secret not in blob


def test_parsed_yaml_host_details(tmp_path):
    f = tmp_path / "hosts.yml"
    f.write_text("all:\n  vars:\n    ansible_user: ops\n  children:\n    db:\n      hosts:\n"
                 "        db1: {ansible_host: 10.1.0.5, ansible_become_password: X}\n")
    h = inv.parsed(f)["hosts"][0]
    assert h == {"name": "db1", "address": "10.1.0.5", "user": "ops", "connection": "ssh", "groups": ["db"]}


def test_select_option_display_names(tmp_path):
    from app.core.playbook_scanner import _options
    values, labels = _options(["a", {"value": "ocid1.image.x", "label": "Oracle Linux 9"}, {"value": "b"},
                               {"label": "no value"}, None, "a", {"value": 5, "label": "5"}])
    assert values == ["a", "ocid1.image.x", "b", "5"]
    assert labels == {"ocid1.image.x": "Oracle Linux 9"}          # label equal to value is dropped
    scanner = PlaybookScanner.__new__(PlaybookScanner)
    pb = Playbook(name="img", path=tmp_path)
    scanner._apply_schema(pb, {"fields": [{"name": "image", "type": "select",
                                           "options": [{"value": "ocid1.image.a", "label": "OL9"}, "ocid1.image.b"]}]})
    f = pb.fields[0]
    assert f.options == ["ocid1.image.a", "ocid1.image.b"] and f.option_label("ocid1.image.a") == "OL9"
    assert f.option_label("ocid1.image.b") == "ocid1.image.b"
    assert f.to_dict()["option_labels"] == {"ocid1.image.a": "OL9"}


def test_scanner_rereads_schema_changed_on_disk(tmp_path):
    pb = tmp_path / "pbs" / "img"
    pb.mkdir(parents=True)
    (pb / "main.yml").write_text("- hosts: localhost\n  tasks: []\n")
    schema = pb / "ui_schema.yml"
    schema.write_text('fields:\n  - name: image\n    type: select\n    options:\n      - {value: "=\\tocid1.image.bad", label: OL9}\n')
    scanner = PlaybookScanner(tmp_path / "pbs")
    assert scanner.get_playbook("img").fields[0].options == ["=\tocid1.image.bad"]
    schema.write_text('fields:\n  - name: image\n    type: select\n    options:\n      - {value: "ocid1.image.good", label: OL9}\n')
    import os
    os.utime(schema, ns=(os.stat(schema).st_atime_ns, os.stat(schema).st_mtime_ns + 1_000_000))
    f = scanner.get_playbook("img").fields[0]
    assert f.options == ["ocid1.image.good"] and f.option_label("ocid1.image.good") == "OL9"
