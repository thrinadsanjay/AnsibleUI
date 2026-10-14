"""Key / password fields resolved on the server (core/secret_refs.py, api/secrets.py, run + schedule APIs)."""

import json
import os
import time

import pytest
from fastapi.testclient import TestClient

from app.auth.utils import create_session_token
from app.core import secret_refs as sr
from app.core import secure_files as sf
from app.main import app

PRIV = "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQ\n-----END OPENSSH PRIVATE KEY-----\n"
PUB = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGnD7r3oZ1QpX8wq0tqv0bWm8n6l2u5y6f5c4b3a2d1e deploy@lab"


@pytest.fixture
def keys(paths):
    store = sf.storage_roots()["app"].path
    (store / "keys").mkdir(parents=True, exist_ok=True)
    os.chmod(store, 0o700)
    (store / "keys" / "id_ed25519").write_text(PRIV)
    os.chmod(store / "keys" / "id_ed25519", 0o600)
    (store / "keys" / "id_ed25519.pub").write_text(PUB + "\n")
    yield store
    for f in ("id_ed25519", "id_ed25519.pub"):
        (store / "keys" / f).unlink(missing_ok=True)


@pytest.fixture
def client():
    with TestClient(app) as c:
        c.cookies.set("ansible_session", create_session_token("admin"))
        yield c


@pytest.fixture
def keypb(paths):
    pb = paths["base"] / "playbooks" / "keydemo"
    pb.mkdir(parents=True, exist_ok=True)
    (pb / "main.yml").write_text("- hosts: localhost\n  tasks: []\n")
    (pb / "ui_schema.yml").write_text(
        "fields:\n"
        "  - {name: ssh_pub, type: public_key}\n"
        "  - {name: ssh_key_file, type: private_key}\n"
        "  - {name: key_text, type: private_key, key_format: content}\n"
        "  - {name: db_conn, type: password}\n")
    return pb


def test_catalog_lists_names_and_fingerprints_only(keys):
    items = {i["path"]: i for i in sr.catalog() if i["root"] == "app"}
    assert items["keys/id_ed25519"]["kind"] == "private-key"
    pub = items["keys/id_ed25519.pub"]
    assert pub["kind"] == "public-key" and pub["fingerprint"].startswith("SHA256:") and pub["comment"] == "deploy@lab"
    assert "BEGIN" not in json.dumps(list(items.values()))


def test_resolve_rules(keys):
    values, files, secret = sr.resolve({
        "pub": {"source": "store", "id": "app:keys/id_ed25519.pub"},
        "priv": {"source": "store", "id": "app:keys/id_ed25519"},
        "priv_text": {"source": "inline", "content": PRIV, "as": "content"},
    }, {"pub": "public_key", "priv": "private_key", "priv_text": "private_key"})
    assert values["pub"] == PUB and files["priv"] == PRIV and values["priv_text"] == PRIV
    assert secret == {"priv", "priv_text"}
    with pytest.raises(sr.SecretRefError):           # kind mismatch
        sr.resolve({"pub": {"source": "store", "id": "app:keys/id_ed25519"}}, {"pub": "public_key"})
    with pytest.raises(sr.SecretRefError):           # outside the catalog
        sr.resolve({"k": {"source": "store", "id": "app:../../etc/passwd"}}, {"k": "private_key"})
    with pytest.raises(sr.SecretRefError):           # pasted junk
        sr.resolve({"k": {"source": "inline", "content": "hello"}}, {"k": "public_key"})
    with pytest.raises(sr.SecretRefError):
        sr.resolve({"bad-name": {"source": "inline", "content": PUB}}, {})


def test_api_lists_keys_and_previews_public_only(client, keys):
    data = client.get("/api/secrets/keys").json()["keys"]
    ids = {k["id"]: k for k in data}
    assert "app:keys/id_ed25519" in ids and "app:keys/id_ed25519.pub" in ids
    assert client.get("/api/secrets/keys/public", params={"id": "app:keys/id_ed25519.pub"}).json()["text"] == PUB
    assert client.get("/api/secrets/keys/public", params={"id": "app:keys/id_ed25519"}).status_code == 404
    client.cookies.set("ansible_session", create_session_token("guest"))
    assert client.get("/api/secrets/keys").status_code in (401, 403)


def _wait(client, eid):
    for _ in range(100):
        meta = client.get(f"/api/execute/meta/{eid}").json()
        if meta.get("status") not in ("running", "queued"):
            return meta
        time.sleep(0.1)
    raise AssertionError("run did not finish")


def test_run_with_saved_and_vault_secrets(client, keys, keypb, monkeypatch, tmp_path):
    record = tmp_path / "rec.json"
    monkeypatch.setenv("FAKE_PB_MODE", "echo")
    monkeypatch.setenv("FAKE_PB_RECORD", str(record))

    class FakeVault:
        def get_variable(self, name, password, key):
            if password != "vaultpw":
                raise PermissionError()
            return "Sup3r-Secret-Conn"
    monkeypatch.setattr("app.core.ansible_vault.get_ansible_vault_manager", lambda *a, **k: FakeVault())

    client.get("/api/playbooks/refresh")
    body = {"playbook_name": "keydemo", "extra_vars": {"region": "x"},
            "secret_refs": {
                "ssh_pub": {"source": "store", "id": "app:keys/id_ed25519.pub"},
                "ssh_key_file": {"source": "store", "id": "app:keys/id_ed25519"},
                "key_text": {"source": "inline", "content": PRIV},
                "db_conn": {"source": "vault", "vault": "prod", "key": "db", "password": "vaultpw"}}}
    r = client.post("/api/execute/async", json=body)
    assert r.status_code == 200, r.text
    eid = r.json()["execution_id"]
    _wait(client, eid)

    rec = json.loads(record.read_text())
    ev = json.loads(rec["argv"][rec["argv"].index("--extra-vars") + 1])
    assert ev["ssh_pub"] == PUB and ev["key_text"] == PRIV and ev["db_conn"] == "Sup3r-Secret-Conn"
    path = ev["ssh_key_file"]
    assert rec["secret_files"]["ssh_key_file"] == {"content": PRIV, "mode": "0o600"}
    assert not os.path.exists(path) and not os.path.exists(os.path.dirname(path))     # cleaned up

    hist = client.get(f"/api/execute/history/{eid}").json()
    assert hist["extra_vars"]["db_conn"] == "********" and hist["extra_vars"]["key_text"] == "********"
    blob = json.dumps(hist) + client.get(f"/api/execute/log/{eid}/download").text
    assert "Sup3r-Secret-Conn" not in blob and "b3BlbnNzaC1rZXktdjEA" not in blob

    # wrong vault password → 400, nothing runs
    body["secret_refs"]["db_conn"]["password"] = "nope"
    assert client.post("/api/execute/async", json=body).status_code == 400


def test_schedules_accept_saved_keys_only(client, keys, keypb):
    base = {"id": "", "playbook": "keydemo", "date": "2099-01-01", "time": "10:00", "recurrence": "once"}
    bad = client.post("/api/schedules", json={**base, "secret_refs": {"db_conn": {"source": "vault", "vault": "v", "key": "k", "password": "p"}}})
    assert bad.status_code == 400
    bad = client.post("/api/schedules", json={**base, "secret_refs": {"ssh_key_file": {"source": "inline", "content": PRIV}}})
    assert bad.status_code == 400
    ok = client.post("/api/schedules", json={**base, "secret_refs": {"ssh_key_file": {"source": "store", "id": "app:keys/id_ed25519"}}})
    assert ok.status_code == 200, ok.text
    client.delete(f"/api/schedules/{ok.json()['id']}")
