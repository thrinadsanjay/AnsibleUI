"""
Saved keys for the run form's key fields (see core/secret_refs.py).

Lists keys stored in Settings → Credentials & Files by name, type and
fingerprint only. Private-key contents are never returned; public keys can be
previewed.
"""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query

from ..auth.middleware import require_non_guest
from ..core import secret_refs as sr

router = APIRouter(prefix="/api/secrets", tags=["secrets"])


@router.get("/keys")
async def list_saved_keys(user: str = Depends(require_non_guest)):
    items = await asyncio.to_thread(sr.catalog)
    return {"keys": [{k: v for k, v in i.items() if k in
                      ("id", "name", "path", "kind", "root", "root_label", "fingerprint", "key_type", "comment", "modified")}
                     for i in items]}


@router.get("/keys/public")
async def public_key(id: str = Query(..., max_length=600), user: str = Depends(require_non_guest)):
    try:
        text = await asyncio.to_thread(sr.public_key_text, id)
    except sr.SecretRefError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"id": id, "text": text, "fingerprint": sr.fingerprint(text)}
