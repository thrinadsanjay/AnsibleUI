"""Inventory Manager API: optimistic concurrency, validation, YAML view, playbook references."""

import pytest
from fastapi.testclient import TestClient

from app.auth.utils import create_session_token
from app.core import inventory_sources as inv
from app.main import app


@pytest.fixture
def client():
    with TestClient(app) as c:
        c.cookies.set("ansible_session", create_session_token("admin"))
        yield c


@pytest.fixture
def master(paths):
    p = paths["base"] / "inventory" / "inventory.ini"
    original = p.read_text()
    p.write_text("# keep me\n[web]\nweb1 ansible_host=10.0.0.1\n\n[web:vars]\nansible_user=ops\n")
    yield p
    p.write_text(original)


def test_master_returns_etag_and_save_checks_it(client, master):
    data = client.get("/api/inventory/master").json()
    assert data["etag"] == inv.content_etag(master.read_text())
    assert [h["name"] for h in data["hosts"]] == ["web1"]

    new = data["raw_content"].replace("web1 ansible_host=10.0.0.1\n", "web1 ansible_host=10.0.0.1\nweb2\n")
    r = client.post("/api/inventory/master", json={"content": new, "format": "ini", "expected_etag": data["etag"]})
    assert r.status_code == 200, r.text
    assert r.json()["etag"] == inv.content_etag(new)
    assert master.read_text() == new                      # comments preserved verbatim

    # a second save with the old etag is a conflict, and nothing is written
    stale = client.post("/api/inventory/master", json={"content": "[x]\n", "format": "ini", "expected_etag": data["etag"]})
    assert stale.status_code == 409
    assert stale.json()["detail"]["etag"] == inv.content_etag(new)
    assert master.read_text() == new

    # no etag → legacy behaviour (still validated)
    assert client.post("/api/inventory/master", json={"content": new, "format": "ini"}).status_code == 200


@pytest.mark.parametrize("bad, line", [
    ("[web\nhost1\n", 1),
    ("[web:vars]\nnot a var\n", 2),
    ("[web]\nhost1 ansible_host='10.0.0.1\n", 2),
    ("[web:children]\ntwo words\n", 2),
    ("[web]\nhost1 junk\n", 2),
])
def test_invalid_ini_is_rejected(client, master, bad, line):
    before = master.read_text()
    r = client.post("/api/inventory/master", json={"content": bad, "format": "ini"})
    assert r.status_code == 400
    assert r.json()["detail"]["errors"][0]["line"] == line
    assert master.read_text() == before


def test_valid_ini_forms_accepted():
    text = ("# c\nungrouped1\n[web]\nweb[01:03].example.com ansible_port=2222 note=\"a b\"\n"
            "[web:vars]\nx = 1\n[prod:children]\nweb\n")
    assert inv.validate_ini(text) == []


def test_yaml_validation_and_tree(client, paths):
    pb = paths["base"] / "playbooks" / "yamlpb"
    pb.mkdir(parents=True, exist_ok=True)
    (pb / "main.yml").write_text("- hosts: dbs\n  tasks: []\n")
    (pb / "inventory.yml").write_text("all:\n  children:\n    dbs:\n      vars: {ansible_user: pg}\n      hosts:\n        db1: {ansible_host: 10.2.0.1}\n")
    data = client.get("/api/inventory/playbook/yamlpb").json()
    assert data["file_info"]["format"] == "yaml"
    assert data["hosts"][0]["name"] == "db1" and data["hosts"][0]["ansible_host"] == "10.2.0.1"
    assert {g["name"]: g for g in data["groups"]}["dbs"]["variables"] == {"ansible_user": "pg"}
    bad = client.post("/api/inventory/playbook/yamlpb", json={"content": "all: [1, 2\n", "format": "yaml"})
    assert bad.status_code == 400
    ok = client.post("/api/inventory/playbook/yamlpb",
                     json={"content": "all:\n  hosts:\n    db2:\n", "format": "yaml", "expected_etag": data["etag"]})
    assert ok.status_code == 200, ok.text


def test_references(client, paths):
    pb = paths["base"] / "playbooks" / "refpb"
    pb.mkdir(parents=True, exist_ok=True)
    (pb / "main.yml").write_text("- hosts: web:&prod:!db1\n  tasks: []\n- hosts: \"{{ target_hosts }}\"\n  tasks: []\n")
    (pb / "other.yml").write_text("- hosts: [db1, cache]\n  tasks: []\n")
    names = lambda n: {(r["playbook"], r["file"]) for r in client.get("/api/inventory/references", params={"name": n}).json()["references"]}
    assert ("refpb", "main.yml") in names("web")
    assert ("refpb", "main.yml") in names("prod")
    assert names("db1") >= {("refpb", "main.yml"), ("refpb", "other.yml")}
    assert ("refpb", "main.yml") not in names("target_hosts")
    assert names("nothing") == set()


def test_guest_cannot_save(client, master):
    client.cookies.set("ansible_session", create_session_token("guest"))
    r = client.post("/api/inventory/master", json={"content": "[x]\n", "format": "ini"})
    assert r.status_code in (401, 403)
