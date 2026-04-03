#!/usr/bin/env python3
"""
Ansible UI — License Generator CLI
====================================
Two-key bundle system:

  MASTER KEY PAIR  (one-time setup, lives on admin machine only)
  ├─ master_private.pem  → signs every .lic bundle        ← NEVER share
  └─ master_public.pem   → embed in app/core/licensing.py as MASTER_PUBLIC_KEY_PEM

  PER-CUSTOMER KEY PAIR  (one per customer)
  ├─ license_private.pem → signs the license payload      ← NEVER share
  └─ license_public.pem  → packed inside the .lic bundle  (auto-extracted by app)

  .lic BUNDLE  (the single file you send to the customer)
  └─ base64( JSON { version, public_key_pem, license, bundle_signature } )
     wrapped with  -----BEGIN ANSIBLE UI LICENSE-----  header/footer

Workflow
--------
  # Step 1 — ONE TIME ONLY: generate master key pair, embed public key in app
  python generate_license.py master-keygen

  # Step 2 — For each customer: generate complete .lic bundle
  python generate_license.py generate \\
      --customer "Acme Corp"   \\
      --key      ACME-2026     \\
      --type     pro           \\
      --expiry   2027-12-31

  # Step 3 — Optionally verify a bundle before sending
  python generate_license.py verify ~/AnsibleUI-Licenses/customers/Acme-Corp/Acme-Corp.lic

  # Step 4 — List all issued licenses
  python generate_license.py list

File layout on admin machine
-----------------------------
  ~/AnsibleUI-Licenses/
    master/
      master_private.pem   ← NEVER share or deploy
      master_public.pem    ← paste into licensing.py MASTER_PUBLIC_KEY_PEM
    customers/
      Acme-Corp/
        license_private.pem
        license_public.pem
        license.json         (plain copy, for reference)
        Acme-Corp.lic        ← SEND THIS to the customer

Requirements:
    pip install cryptography
"""

import argparse
import base64
import json
import sys
from datetime import date, datetime
from pathlib import Path

try:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa, padding
    from cryptography.hazmat.backends import default_backend
    from cryptography.hazmat.primitives.serialization import (
        load_pem_private_key,
        load_pem_public_key,
    )
except ImportError:
    print("ERROR: 'cryptography' package is required.")
    print("       pip install cryptography")
    sys.exit(1)


# ---------------------------------------------------------------------------
# Directory layout
# ---------------------------------------------------------------------------

HOME_DIR      = Path.home() / "AnsibleUI-Licenses"
MASTER_DIR    = HOME_DIR / "master"
CUSTOMERS_DIR = HOME_DIR / "customers"

MASTER_PRIVATE_PATH = MASTER_DIR / "master_private.pem"
MASTER_PUBLIC_PATH  = MASTER_DIR / "master_public.pem"

LIC_HEADER = "-----BEGIN ANSIBLE UI LICENSE-----"
LIC_FOOTER = "-----END ANSIBLE UI LICENSE-----"


# ---------------------------------------------------------------------------
# Low-level crypto helpers
# ---------------------------------------------------------------------------

def _canonical(payload: dict) -> bytes:
    """Deterministic sorted-key JSON for signing (must match app side)."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()


def _gen_rsa_pair():
    """Return (priv_pem_bytes, pub_pem_bytes, private_key_object)."""
    key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
        backend=default_backend(),
    )
    priv = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    pub = key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return priv, pub, key


def _load_priv(path: Path):
    return load_pem_private_key(path.read_bytes(), password=None, backend=default_backend())


def _load_pub(path: Path):
    return load_pem_public_key(path.read_bytes(), backend=default_backend())


def _sign(private_key, data: bytes) -> str:
    sig = private_key.sign(
        data,
        padding.PSS(
            mgf=padding.MGF1(hashes.SHA256()),
            salt_length=padding.PSS.MAX_LENGTH,
        ),
        hashes.SHA256(),
    )
    return base64.b64encode(sig).decode()


def _verify_sig(public_key, data: bytes, sig_b64: str) -> bool:
    try:
        public_key.verify(
            base64.b64decode(sig_b64),
            data,
            padding.PSS(
                mgf=padding.MGF1(hashes.SHA256()),
                salt_length=padding.PSS.MAX_LENGTH,
            ),
            hashes.SHA256(),
        )
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Bundle encode / decode
# ---------------------------------------------------------------------------

def _encode_bundle(bundle: dict) -> str:
    """Wrap a bundle dict in a PEM-like .lic text format."""
    b64 = base64.b64encode(json.dumps(bundle, indent=2).encode()).decode()
    return f"{LIC_HEADER}\n{b64}\n{LIC_FOOTER}\n"


def _decode_bundle(text: str) -> dict:
    """Decode .lic text back to a dict. Raises ValueError on bad format."""
    lines = [l for l in text.strip().splitlines() if not l.startswith("-----")]
    b64 = "".join(lines).strip()
    try:
        return json.loads(base64.b64decode(b64).decode())
    except Exception as exc:
        raise ValueError(f"Cannot decode bundle: {exc}") from exc


def _slug(name: str) -> str:
    return name.strip().replace(" ", "-").replace("/", "-")


# ---------------------------------------------------------------------------
# Sub-commands
# ---------------------------------------------------------------------------

def cmd_master_keygen(args):
    """Generate the one-time master RSA-2048 key pair."""
    MASTER_DIR.mkdir(parents=True, exist_ok=True)

    if MASTER_PRIVATE_PATH.exists() and not getattr(args, "force", False):
        print("Master keys already exist.")
        print(f"  Private : {MASTER_PRIVATE_PATH}")
        print(f"  Public  : {MASTER_PUBLIC_PATH}")
        print()
        print("Use --force to regenerate.")
        print("⚠️  Regenerating invalidates ALL previously issued .lic bundles!")
        print()
        print("Current master public key (embed in licensing.py as MASTER_PUBLIC_KEY_PEM):")
        print("─" * 64)
        print(MASTER_PUBLIC_PATH.read_text())
        return

    priv, pub, _ = _gen_rsa_pair()
    MASTER_PRIVATE_PATH.write_bytes(priv)
    MASTER_PRIVATE_PATH.chmod(0o600)
    MASTER_PUBLIC_PATH.write_bytes(pub)

    print("✅ Master RSA-2048 key pair generated.")
    print()
    print(f"  Private key → {MASTER_PRIVATE_PATH}")
    print(f"               ⚠️  NEVER share or deploy this file")
    print(f"  Public key  → {MASTER_PUBLIC_PATH}")
    print()
    print("NEXT STEP ──────────────────────────────────────────────────────")
    print("Copy the public key below into  app/core/licensing.py")
    print("Replace the  MASTER_PUBLIC_KEY_PEM  constant, then redeploy.")
    print("─" * 64)
    print(pub.decode())
    print("─" * 64)


def cmd_generate(args):
    """
    Create a complete .lic bundle for a customer.

    Steps performed automatically:
      1. Generate (or reuse) per-customer RSA key pair
      2. Sign the license payload with the customer private key
      3. Sign the bundle {public_key + license} with the master private key
      4. Encode everything into a single .lic file
    """
    # ── Validate inputs ──────────────────────────────────────────────────────
    if args.type not in ("normal", "pro"):
        print("ERROR: --type must be 'normal' or 'pro'")
        sys.exit(1)
    try:
        datetime.strptime(args.expiry, "%Y-%m-%d")
    except ValueError:
        print("ERROR: --expiry must be YYYY-MM-DD")
        sys.exit(1)

    if not MASTER_PRIVATE_PATH.exists():
        print(f"ERROR: Master private key not found at {MASTER_PRIVATE_PATH}")
        print("       Run first:  python generate_license.py master-keygen")
        sys.exit(1)

    # ── Customer directory ───────────────────────────────────────────────────
    slug      = _slug(args.customer)
    cust_dir  = CUSTOMERS_DIR / slug
    cust_dir.mkdir(parents=True, exist_ok=True)

    cust_priv_path = cust_dir / "license_private.pem"
    cust_pub_path  = cust_dir / "license_public.pem"

    # ── 1. Customer RSA key pair ─────────────────────────────────────────────
    if cust_priv_path.exists() and not getattr(args, "new_keys", False):
        print(f"Reusing existing customer keys from {cust_dir}")
        cust_priv = _load_priv(cust_priv_path)
        pub_pem   = cust_pub_path.read_text()
    else:
        priv_bytes, pub_bytes, cust_priv = _gen_rsa_pair()
        cust_priv_path.write_bytes(priv_bytes)
        cust_priv_path.chmod(0o600)
        cust_pub_path.write_bytes(pub_bytes)
        pub_pem = pub_bytes.decode()
        print(f"Generated new customer key pair → {cust_dir}")

    # ── 2. Build & sign license payload ─────────────────────────────────────
    license_payload = {
        "expiry":      args.expiry,
        "issued_to":   args.customer,
        "license_key": args.key,
        "type":        args.type,
    }
    if getattr(args, "machine", None):
        license_payload["machine_id"] = args.machine

    license_sig  = _sign(cust_priv, _canonical(license_payload))
    license_data = {**license_payload, "signature": license_sig}

    # Save a plain license.json alongside for reference / auditing
    (cust_dir / "license.json").write_text(json.dumps(license_data, indent=2))

    # ── 3. Build bundle & sign with master key ───────────────────────────────
    # Signed payload includes BOTH the customer public key and the full license
    # (including license.signature), so neither can be tampered with.
    bundle_signing_payload = {
        "license":        license_data,
        "public_key_pem": pub_pem,
    }
    master_priv = _load_priv(MASTER_PRIVATE_PATH)
    bundle_sig  = _sign(master_priv, _canonical(bundle_signing_payload))

    bundle = {
        "version":          1,
        "public_key_pem":   pub_pem,
        "license":          license_data,
        "bundle_signature": bundle_sig,
    }

    # ── 4. Write .lic file ───────────────────────────────────────────────────
    lic_path = cust_dir / f"{slug}.lic"
    lic_path.write_text(_encode_bundle(bundle))

    print()
    print("✅ License bundle created!")
    print()
    print(f"  Customer  : {args.customer}")
    print(f"  Type      : {args.type.upper()}")
    print(f"  Key       : {args.key}")
    print(f"  Expires   : {args.expiry}")
    if getattr(args, "machine", None):
        print(f"  Machine   : {args.machine}")
    print()
    print(f"  Files in  : {cust_dir}")
    print(f"    license_private.pem  ← KEEP SECRET, do not share")
    print(f"    license_public.pem   ← embedded inside bundle")
    print(f"    license.json         ← plain copy for reference")
    print(f"    {slug}.lic           ← SEND THIS TO CUSTOMER")
    print()
    print("  Customer uploads the .lic file via  Settings → License → Activate")


def cmd_verify(args):
    """Verify a .lic bundle or a plain license.json."""
    path = Path(args.file)
    if not path.exists():
        print(f"ERROR: File not found: {path}")
        sys.exit(1)

    content = path.read_text().strip()

    if LIC_HEADER in content:
        _verify_bundle_content(content)
    else:
        _verify_plain_json(content, path)


def _verify_bundle_content(content: str):
    print("File type : .lic bundle")
    print()
    try:
        bundle = _decode_bundle(content)
    except ValueError as e:
        print(f"❌ Decode error: {e}")
        sys.exit(1)

    pub_pem      = bundle.get("public_key_pem", "")
    license_data = bundle.get("license", {})
    bundle_sig   = bundle.get("bundle_signature", "")

    # Verify master (bundle) signature
    if not MASTER_PUBLIC_PATH.exists():
        print(f"⚠️  Master public key not found at {MASTER_PUBLIC_PATH}")
        print("   Skipping bundle signature check.")
    else:
        master_pub = _load_pub(MASTER_PUBLIC_PATH)
        payload    = {"license": license_data, "public_key_pem": pub_pem}
        ok = _verify_sig(master_pub, _canonical(payload), bundle_sig)
        print(f"{'✅' if ok else '❌'} Bundle signature  : {'VALID  (master key)' if ok else 'INVALID'}")
        if not ok:
            sys.exit(1)

    # Verify inner license signature using bundled public key
    if pub_pem:
        try:
            cust_pub    = load_pem_public_key(pub_pem.encode(), backend=default_backend())
            lic_sig     = license_data.get("signature", "")
            lic_payload = {k: v for k, v in license_data.items() if k != "signature"}
            ok = _verify_sig(cust_pub, _canonical(lic_payload), lic_sig)
            print(f"{'✅' if ok else '❌'} License signature : {'VALID  (customer key)' if ok else 'INVALID'}")
        except Exception as e:
            print(f"❌ License signature : ERROR — {e}")

    _print_summary(license_data)


def _verify_plain_json(content: str, path: Path):
    print("File type : plain license.json")
    print()
    try:
        data = json.loads(content)
    except Exception:
        print("❌ Cannot parse JSON")
        sys.exit(1)

    sig_b64 = data.get("signature", "")
    payload = {k: v for k, v in data.items() if k != "signature"}

    pub_path = path.parent / "license_public.pem"
    if not pub_path.exists():
        print(f"⚠️  Customer public key not found at {pub_path}")
        print("   Skipping license signature check.")
    else:
        try:
            cust_pub = _load_pub(pub_path)
            ok = _verify_sig(cust_pub, _canonical(payload), sig_b64)
            print(f"{'✅' if ok else '❌'} License signature : {'VALID' if ok else 'INVALID'}")
        except Exception as e:
            print(f"❌ License signature : ERROR — {e}")

    _print_summary(data)


def _print_summary(data: dict):
    print()
    print(f"  Type      : {data.get('type', '?').upper()}")
    print(f"  Issued to : {data.get('issued_to', '?')}")
    print(f"  Key       : {data.get('license_key', '?')}")
    expiry = data.get("expiry", "")
    if expiry:
        try:
            exp   = datetime.strptime(expiry, "%Y-%m-%d").date()
            today = date.today()
            delta = (exp - today).days
            status = f"⚠️  EXPIRED {abs(delta)}d ago" if delta < 0 else f"({delta} days remaining)"
            print(f"  Expires   : {expiry}  {status}")
        except ValueError:
            print(f"  Expires   : {expiry}")
    if data.get("machine_id"):
        print(f"  Machine   : {data['machine_id']}")


def cmd_list(args):
    """List all customer directories and their license metadata."""
    if not CUSTOMERS_DIR.exists() or not any(CUSTOMERS_DIR.iterdir()):
        print("No customers found.")
        return

    print(f"{'Customer':<32} {'Type':<8} {'Key':<22} {'Expires':<12} .lic")
    print("─" * 84)
    for d in sorted(CUSTOMERS_DIR.iterdir()):
        if not d.is_dir():
            continue
        jp = d / "license.json"
        has_lic = bool(list(d.glob("*.lic")))
        if jp.exists():
            try:
                data = json.loads(jp.read_text())
                print(
                    f"{data.get('issued_to', d.name):<32} "
                    f"{data.get('type', '?'):<8} "
                    f"{data.get('license_key', '?'):<22} "
                    f"{data.get('expiry', '?'):<12} "
                    f"{'✅' if has_lic else '—'}"
                )
            except Exception:
                print(f"{d.name:<32} (unreadable)")
        else:
            print(f"{d.name:<32} (no license.json)")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Ansible UI License Generator",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # master-keygen
    p_mk = sub.add_parser("master-keygen", help="Generate master RSA key pair (run ONCE)")
    p_mk.add_argument("--force", action="store_true",
                      help="Overwrite existing master keys (invalidates all existing bundles!)")
    p_mk.set_defaults(func=cmd_master_keygen)

    # generate
    p_gen = sub.add_parser("generate", help="Create a signed .lic bundle for a customer")
    p_gen.add_argument("--customer", required=True,
                       help="Customer name, e.g. 'Acme Corp'  (used as directory name too)")
    p_gen.add_argument("--key",      required=True, help="License key string, e.g. ACME-2026-PRO")
    p_gen.add_argument("--type",     required=True, choices=["normal", "pro"])
    p_gen.add_argument("--expiry",   required=True, help="Expiry date YYYY-MM-DD")
    p_gen.add_argument("--machine",  default=None,  help="Bind license to a specific hostname")
    p_gen.add_argument("--new-keys", action="store_true",
                       help="Generate fresh customer key pair (previous .lic for this customer becomes invalid)")
    p_gen.set_defaults(func=cmd_generate)

    # verify
    p_vfy = sub.add_parser("verify", help="Verify a .lic bundle or plain license.json")
    p_vfy.add_argument("file", help="Path to .lic file or license.json")
    p_vfy.set_defaults(func=cmd_verify)

    # list
    p_lst = sub.add_parser("list", help="List all generated customer licenses")
    p_lst.set_defaults(func=cmd_list)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
