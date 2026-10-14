import os
import stat

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.core import secure_files as sf


@pytest.fixture
def app_root(paths):
    root = paths["data"] / "secrets"
    if root.exists():
        import shutil
        shutil.rmtree(root)
    return root


def _key_pem() -> bytes:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()
    )


def _mode(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


@pytest.mark.parametrize("bad", ["../x", "/etc/passwd", "a/../../b", "a/./b", ".hidden", "a\\b", "a//..", "x\x00y"])
def test_rejects_traversal_and_hidden_names(app_root, bad):
    with pytest.raises(sf.SecureFileError):
        sf.write_file("app", bad, b"data")


def test_unknown_root_rejected():
    with pytest.raises(sf.NotFound):
        sf.list_dir("etc", "")


def test_write_creates_restrictive_permissions(app_root):
    res = sf.write_file("app", "oci/config", b"[DEFAULT]\nregion=x\n", create_parents=True)
    assert res["mode"] == "0600"
    assert _mode(app_root) == 0o700
    assert _mode(app_root / "oci") == 0o700
    assert _mode(app_root / "oci" / "config") == 0o600


def test_no_silent_overwrite_and_etag_check(app_root):
    sf.write_file("app", "a.txt", b"one")
    with pytest.raises(sf.Conflict):
        sf.write_file("app", "a.txt", b"two")
    with pytest.raises(sf.Conflict):
        sf.write_file("app", "a.txt", b"two", overwrite=True, expected_etag="deadbeef")
    etag = sf.etag_of(b"one")
    sf.write_file("app", "a.txt", b"two", overwrite=True, expected_etag=etag)
    assert (app_root / "a.txt").read_bytes() == b"two"


def test_overwrite_preserves_mode_unless_private_key(app_root):
    sf.write_file("app", "cfg.ini", b"x=1", mode=0o644)
    sf.write_file("app", "cfg.ini", b"x=2", overwrite=True)
    assert _mode(app_root / "cfg.ini") == 0o644
    sf.write_file("app", "cfg.ini", _key_pem(), overwrite=True)
    assert _mode(app_root / "cfg.ini") == 0o600


def test_private_key_cannot_be_group_readable(app_root):
    with pytest.raises(sf.SecureFileError):
        sf.write_file("app", "k.pem", _key_pem(), mode=0o644)
    sf.write_file("app", "k.pem", _key_pem())
    with pytest.raises(sf.SecureFileError):
        sf.set_mode("app", "k.pem", 0o644)
    sf.set_mode("app", "k.pem", 0o400)
    assert _mode(app_root / "k.pem") == 0o400


def test_symlinks_are_never_followed(app_root, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "victim").write_text("secret")
    sf.make_dir("app", "real")
    os.symlink(outside, app_root / "link")
    os.symlink(outside / "victim", app_root / "real" / "victim-link")

    with pytest.raises(sf.SecureFileError):
        sf.write_file("app", "link/new", b"x")
    assert not (outside / "new").exists()
    with pytest.raises(sf.SecureFileError):
        sf.read_bytes("app", "link/victim")
    with pytest.raises(sf.SecureFileError):
        sf.read_bytes("app", "real/victim-link")
    with pytest.raises(sf.Conflict):
        sf.write_file("app", "real/victim-link", b"pwned", overwrite=True)
    assert (outside / "victim").read_text() == "secret"

    listing = sf.list_dir("app", "")
    kinds = {e["name"]: e["type"] for e in listing["entries"]}
    assert kinds["link"] == "symlink"


def test_privileged_root_requires_confirmation(paths):
    with pytest.raises(sf.Forbidden):
        sf.write_file("oci", "unit-config", b"[DEFAULT]\n")
    res = sf.write_file("oci", "unit-config", b"[DEFAULT]\n", privileged_confirmed=True)
    assert res["abs_path"] == str(paths["home"] / ".oci" / "unit-config")
    assert _mode(paths["home"] / ".oci") == 0o700


def test_read_text_masks_secrets(app_root):
    sf.write_file("app", "k.pem", _key_pem())
    hidden = sf.read_text("app", "k.pem")
    assert hidden["content"] is None and hidden["masked"] and hidden["kind"] == "private-key"
    shown = sf.read_text("app", "k.pem", reveal=True)
    assert "PRIVATE KEY" in shown["content"]

    sf.write_file("app", "app.env", b"DB_HOST=db\nDB_PASSWORD=hunter2\napi_token: abc\n")
    masked = sf.read_text("app", "app.env")
    assert "hunter2" not in masked["content"] and "abc" not in masked["content"]
    assert "DB_HOST=db" in masked["content"]
    assert masked["editable"] is False


def test_delete_requires_exact_confirmation(app_root):
    sf.write_file("app", "dir/x.txt", b"x", create_parents=True)
    with pytest.raises(sf.SecureFileError):
        sf.delete("app", "dir/x.txt", "y.txt")
    with pytest.raises(sf.Conflict):
        sf.delete("app", "dir", "dir")          # not empty
    sf.delete("app", "dir/x.txt", "x.txt")
    sf.delete("app", "dir", "dir")
    assert not (app_root / "dir").exists()


def test_rename_within_directory(app_root):
    sf.write_file("app", "a.txt", b"x")
    sf.write_file("app", "b.txt", b"y")
    with pytest.raises(sf.Conflict):
        sf.rename("app", "a.txt", "b.txt")
    with pytest.raises(sf.SecureFileError):
        sf.rename("app", "a.txt", "../c.txt")
    sf.rename("app", "a.txt", "c.txt")
    assert (app_root / "c.txt").read_bytes() == b"x"


def test_listing_reports_kind_and_permission_warning(app_root):
    sf.write_file("app", "k.pem", _key_pem())
    os.chmod(app_root / "k.pem", 0o644)   # simulate a file copied in with lax permissions
    entry = next(e for e in sf.list_dir("app", "")["entries"] if e["name"] == "k.pem")
    assert entry["kind"] == "private-key" and entry["sensitive"]
    assert entry["warning"]


def test_size_limit(app_root):
    with pytest.raises(sf.SecureFileError):
        sf.write_file("app", "big", b"x" * (sf.MAX_FILE_BYTES + 1))


def test_oci_config_build_and_fingerprint(app_root):
    pem = _key_pem()
    fp = sf.public_key_fingerprint(pem, None)
    assert len(fp.split(":")) == 16
    values = {
        "user": "ocid1.user.oc1..aaaabbbb",
        "fingerprint": fp.upper(),
        "tenancy": "ocid1.tenancy.oc1..cccc",
        "region": "ap-hyderabad-1",
        "key_file": "/root/.oci/oci_api_key.pem",
    }
    text = sf.build_oci_config("[OTHER]\nregion=us-ashburn-1\n", "DEFAULT", values)
    parsed = sf.parse_oci_config(text)
    assert parsed["DEFAULT"]["fingerprint"] == fp
    assert parsed["OTHER"]["region"] == "us-ashburn-1"
    for key, bad in [("user", "ocid1.tenancy.oc1..x"), ("fingerprint", "zz"), ("region", "Hyderabad"),
                     ("key_file", "relative.pem"), ("key_file", "/x\n[evil]")]:
        with pytest.raises(sf.SecureFileError):
            sf.build_oci_config("", "DEFAULT", {**values, key: bad})


def test_locate_abs(paths):
    assert sf.locate_abs(str(paths["data"] / "secrets" / "oci" / "config")) == ("app", "oci/config")
    assert sf.locate_abs("/etc/passwd") is None
    assert sf.locate_abs(str(paths["data"] / "secrets" / ".." / "x")) is None
