import io
import json
import os
import stat
import time

import pytest
from fastapi.testclient import TestClient

from app.auth.utils import create_session_token
from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _as(client, username):
    client.cookies.clear()
    client.cookies.set("ansible_session", create_session_token(username))
    return client


def _sse_events(text):
    events = []
    for frame in text.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in frame.splitlines() if ": " in line and not line.startswith(":"))
        if "event" in fields:
            events.append((fields["event"], json.loads(fields["data"]), fields.get("id")))
    return events


ADMIN_ENDPOINTS = [
    ("get", "/api/admin/packages/environments"),
    ("get", "/api/admin/galaxy/overview"),
    ("get", "/api/admin/credentials/roots"),
    ("get", "/api/admin/jobs"),
]


@pytest.mark.parametrize("method,url", ADMIN_ENDPOINTS)
def test_admin_endpoints_require_authentication(client, method, url):
    client.cookies.clear()
    assert getattr(client, method)(url).status_code == 401


@pytest.mark.parametrize("method,url", ADMIN_ENDPOINTS)
def test_admin_endpoints_reject_non_admins(client, method, url):
    _as(client, "bob")
    assert getattr(client, method)(url).status_code == 403


def test_credentials_upload_read_download_delete(client, paths):
    _as(client, "admin")
    pem = b"-----BEGIN RSA PRIVATE KEY-----\nMIIBOgIBAAJBAK\n-----END RSA PRIVATE KEY-----\n"
    r = client.post("/api/admin/credentials/upload", data={"root": "app", "path": "oci"},
                    files={"file": ("oci_api_key.pem", io.BytesIO(pem))})
    # parent folder does not exist yet
    assert r.status_code == 404
    assert client.post("/api/admin/credentials/mkdir", json={"root": "app", "path": "oci"}).status_code == 200
    r = client.post("/api/admin/credentials/upload", data={"root": "app", "path": "oci"},
                    files={"file": ("oci_api_key.pem", io.BytesIO(pem))})
    assert r.status_code == 200, r.text
    assert r.json()["mode"] == "0600" and r.json()["kind"] == "private-key"
    key_path = paths["data"] / "secrets" / "oci" / "oci_api_key.pem"
    assert stat.S_IMODE(os.stat(key_path).st_mode) == 0o600

    # second upload without overwrite is refused
    r = client.post("/api/admin/credentials/upload", data={"root": "app", "path": "oci"},
                    files={"file": ("oci_api_key.pem", io.BytesIO(pem))})
    assert r.status_code == 409

    r = client.get("/api/admin/credentials/file", params={"root": "app", "path": "oci/oci_api_key.pem"})
    assert r.status_code == 200 and r.json()["content"] is None and b"MIIB" not in r.content
    assert client.get("/api/admin/credentials/download",
                      params={"root": "app", "path": "oci/oci_api_key.pem"}).status_code == 403
    r = client.get("/api/admin/credentials/download",
                   params={"root": "app", "path": "oci/oci_api_key.pem", "reveal": "true"})
    assert r.status_code == 200 and r.content == pem

    listing = client.get("/api/admin/credentials/list", params={"root": "app", "path": "oci"}).json()
    assert [e["name"] for e in listing["entries"]] == ["oci_api_key.pem"]

    assert client.post("/api/admin/credentials/delete", json={
        "root": "app", "path": "oci/oci_api_key.pem", "confirm_name": "wrong"}).status_code == 400
    assert client.post("/api/admin/credentials/delete", json={
        "root": "app", "path": "oci/oci_api_key.pem", "confirm_name": "oci_api_key.pem"}).status_code == 200
    assert not key_path.exists()


@pytest.mark.parametrize("path", ["../../etc", "/etc/passwd", "a/../../x", ".ssh"])
def test_credentials_reject_unauthorized_paths(client, path):
    _as(client, "admin")
    r = client.put("/api/admin/credentials/file", json={"root": "app", "path": path, "content": "x"})
    assert r.status_code == 400
    assert client.get("/api/admin/credentials/list", params={"root": "app", "path": path}).status_code in (400, 404)


def test_credentials_unknown_root_and_privileged_confirmation(client, paths):
    _as(client, "admin")
    assert client.get("/api/admin/credentials/list", params={"root": "etc"}).status_code == 404
    body = {"root": "oci", "path": "api-config", "content": "[DEFAULT]\n"}
    assert client.put("/api/admin/credentials/file", json=body).status_code == 403
    r = client.put("/api/admin/credentials/file", json={**body, "confirm_privileged": True})
    assert r.status_code == 200 and r.json()["mode"] == "0600"


def test_oci_wizard_validate(client, paths):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from app.core.secure_files import public_key_fingerprint

    _as(client, "admin")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    client.put("/api/admin/credentials/file", json={
        "root": "app", "path": "wiz/oci_api_key.pem", "content": key.decode(), "create_parents": True})
    key_path = str(paths["data"] / "secrets" / "wiz" / "oci_api_key.pem")
    r = client.post("/api/admin/credentials/oci/config", json={
        "root": "app", "dir": "wiz", "profile": "DEFAULT",
        "user": "ocid1.user.oc1..aaaa", "tenancy": "ocid1.tenancy.oc1..bbbb", "region": "ap-hyderabad-1",
        "fingerprint": public_key_fingerprint(key, None), "key_file": key_path,
    })
    assert r.status_code == 200, r.text
    cfg_path = str(paths["data"] / "secrets" / "wiz" / "config")
    r = client.post("/api/admin/credentials/oci/validate", json={"config_path": cfg_path, "profile": "DEFAULT"})
    checks = {c["name"]: c["status"] for c in r.json()["checks"]}
    assert checks["Required keys"] == "pass"
    assert checks["Key fingerprint"] == "pass"
    assert checks["Key file readable by the execution process"] == "pass"

    assert client.post("/api/admin/credentials/oci/validate",
                       json={"config_path": "/etc/passwd"}).status_code == 400
    r = client.put("/api/admin/credentials/oci/playbook-config", json={"config_path": cfg_path})
    assert r.status_code == 200 and r.json()["configured"] == cfg_path


def test_package_and_galaxy_input_validation(client):
    _as(client, "admin")
    r = client.post("/api/admin/packages/install", json={"name": "oci; os_name=='nt'"})
    assert r.status_code == 400
    r = client.post("/api/admin/packages/install", json={"name": "--index-url=http://x"})
    assert r.status_code == 400
    r = client.post("/api/admin/galaxy/roles/install", json={"name": "not a role"})
    assert r.status_code == 400
    r = client.post("/api/admin/galaxy/collections/install", json={"name": "Bad.Name"})
    assert r.status_code == 400
    r = client.put("/api/admin/galaxy/target", json={"scope": "shared", "shared_dir": "../escape"})
    assert r.status_code == 400
    envs = client.get("/api/admin/packages/environments").json()["environments"]
    assert envs[0]["id"] == "ansible" and envs[0]["runs_ansible"]


def _wait_finished(client, eid, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        meta = client.get(f"/api/execute/meta/{eid}").json()
        if meta["status"] != "running":
            return meta
        time.sleep(0.1)
    raise AssertionError("execution did not finish")


def test_async_execution_stream_and_authorization(client, playbook, monkeypatch):
    monkeypatch.setenv("FAKE_PB_MODE", "ok")
    _as(client, "admin")
    body = {"playbook_name": "demo", "extra_vars": {"ansible_password": "s3cret"}, "client_request_id": "req-1"}
    first = client.post("/api/execute/async", json=body)
    assert first.status_code == 200, first.text
    eid = first.json()["execution_id"]
    again = client.post("/api/execute/async", json=body)
    assert again.json()["execution_id"] == eid   # duplicate click → same execution

    meta = _wait_finished(client, eid)
    assert meta["status"] == "success" and meta["user"] == "admin"

    r = client.get(f"/api/execute/stream/{eid}")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = _sse_events(r.text)
    assert events[0][0] == "hello"
    assert events[-1][0] == "end" and events[-1][1]["status"] == "success"
    output = "".join(t for name, data, _ in events if name == "chunk" for _, t in data)
    assert "PLAY RECAP" in output and "s3cret" not in output

    # resume after the last id → only the end event
    last_id = [i for name, _, i in events if name == "chunk"][-1]
    resumed = _sse_events(client.get(f"/api/execute/stream/{eid}", headers={"Last-Event-ID": last_id}).text)
    assert [name for name, _, _ in resumed] == ["hello", "end"]

    log = client.get(f"/api/execute/log/{eid}/download")
    assert log.status_code == 200 and "s3cret" not in log.text and "attachment" in log.headers["content-disposition"]
    assert client.get(f"/api/execute/history/{eid}").json()["extra_vars"]["ansible_password"] == "********"

    _as(client, "bob")
    assert client.get(f"/api/execute/stream/{eid}").status_code == 403
    assert client.get(f"/api/execute/log/{eid}/download").status_code == 403
    assert client.post(f"/api/execute/cancel/{eid}").status_code == 403
    assert client.get("/api/execute/stream/../../etc").status_code in (400, 404)
    assert client.get("/api/execute/stream/doesnotexist").status_code == 404


def test_cancel_running_execution_via_api(client, playbook, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_PB_MODE", "slow")
    monkeypatch.setenv("FAKE_PB_CHILD_PID", str(tmp_path / "pid"))
    _as(client, "admin")
    eid = client.post("/api/execute/async", json={"playbook_name": "demo"}).json()["execution_id"]
    for _ in range(100):
        if any(m["execution_id"] == eid for m in client.get("/api/execute/active").json()["executions"]):
            break
        time.sleep(0.05)
    assert client.get(f"/api/execute/meta/{eid}").json()["can_cancel"] is True
    assert client.post(f"/api/execute/cancel/{eid}").status_code == 200
    meta = _wait_finished(client, eid)
    assert meta["status"] == "cancelled" and meta["termination_reason"] == "cancelled"
