#API credentials (ERD v2, phase 2b): who connects to a model provider and pays for it.

import os
import time
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from main import _call_google, _call_openai_compatible, _mask, query, require_admin, transaction

router = APIRouter()

PROVIDERS = Literal["google-genai", "openai-compatible"]


def _fernet():
    key = os.getenv("ENCRYPTION_KEY")
    if not key:
        raise HTTPException(status_code=503, detail="ENCRYPTION_KEY is not set on the server")
    from cryptography.fernet import Fernet
    try:
        return Fernet(key.encode())
    except ValueError:
        raise HTTPException(status_code=503, detail="ENCRYPTION_KEY is not a valid Fernet key")


def encrypt(plain: str) -> str:
    return _fernet().encrypt(plain.encode()).decode()


def decrypt(token: Optional[str]) -> Optional[str]:
    """The plain key, or None if there is none. Server-side use only (worker, model test)."""
    if not token:
        return None
    from cryptography.fernet import InvalidToken
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        raise HTTPException(status_code=500, detail="Stored key can't be decrypted: ENCRYPTION_KEY has changed")


class CredentialIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    provider: PROVIDERS = "google-genai"
    base_url: Optional[str] = Field(None, pattern=r"^(https?://\S+)?$")  # empty = provider default
    api_key: str = Field(min_length=1)
    visibility: Literal["private", "shared"] = "private"
    rpm_limit: Optional[int] = Field(None, gt=0)
    tpm_limit: Optional[int] = Field(None, gt=0)


class CredentialUpdate(BaseModel):
    """Only the fields sent are changed. An empty api_key keeps the stored key."""
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    provider: Optional[PROVIDERS] = None
    base_url: Optional[str] = Field(None, pattern=r"^(https?://\S+)?$")
    api_key: Optional[str] = None
    visibility: Optional[Literal["private", "shared"]] = None
    rpm_limit: Optional[int] = Field(None, gt=0)
    tpm_limit: Optional[int] = Field(None, gt=0)


class CredentialTestIn(BaseModel):
    model_id: Optional[str] = Field(None, description="empty = the model of a pipeline using this key")


LIST_SQL = """
    select c.credential_id, c.name, c.provider, c.base_url, c.api_key_encrypted, c.visibility,
           c.rpm_limit, c.tpm_limit, c.owner_user_id, c.updated_at,
           coalesce((select json_agg(p.name order by p.pipeline_id) from ref.pipeline p
                     where p.credential_id = c.credential_id), '[]') as pipelines
    from ref.api_credential c"""


def _public(row: dict) -> dict:
    """A credential as the browser may see it: the key masked, never in full."""
    row = dict(row)
    token = row.pop("api_key_encrypted", None)
    row["has_api_key"] = bool(token)
    try:
        row["api_key_masked"] = _mask(decrypt(token)) if token else None
    except HTTPException:
        row["api_key_masked"] = "(unreadable)"
    return row


def _get(credential_id: int) -> dict:
    rows = query(LIST_SQL + " where c.credential_id = %(id)s", {"id": credential_id})
    if not rows:
        raise HTTPException(status_code=404, detail="Credential not found")
    return rows[0]


def _name_taken(cur, name: str, except_id: Optional[int] = None) -> bool:
    cur.execute("select 1 from ref.api_credential where lower(name) = lower(%(n)s) "
                "and (%(id)s::int is null or credential_id <> %(id)s)", {"n": name, "id": except_id})
    return cur.fetchone() is not None


def credential_secret(credential_id: int) -> dict:
    """Provider, endpoint and the decrypted key: for the worker and the test endpoint only."""
    c = _get(credential_id)
    return {"provider": c["provider"], "base_url": c["base_url"], "api_key": decrypt(c["api_key_encrypted"]),
            "rpm_limit": c["rpm_limit"], "tpm_limit": c["tpm_limit"]}


@router.get("/api/credentials")
def list_credentials():
    """Every API credential, keys masked, with the pipelines that use each one."""
    return [_public(r) for r in query(LIST_SQL + " order by c.credential_id")]


@router.post("/api/credentials", dependencies=[Depends(require_admin)], status_code=201)
def add_credential(body: CredentialIn):
    token = encrypt(body.api_key.strip())
    with transaction() as cur:
        if _name_taken(cur, body.name):
            raise HTTPException(status_code=409, detail=f"A credential named '{body.name}' already exists")
        cur.execute("""insert into ref.api_credential (name, provider, base_url, api_key_encrypted, visibility,
                                                       rpm_limit, tpm_limit)
                       values (%(name)s, %(provider)s, %(base_url)s, %(key)s, %(vis)s, %(rpm)s, %(tpm)s)
                       returning credential_id""",
                    {"name": body.name.strip(), "provider": body.provider, "base_url": body.base_url or None,
                     "key": token, "vis": body.visibility, "rpm": body.rpm_limit, "tpm": body.tpm_limit})
        new_id = cur.fetchone()["credential_id"]
    return _public(_get(new_id))


@router.put("/api/credentials/{credential_id}", dependencies=[Depends(require_admin)])
def update_credential(credential_id: int, body: CredentialUpdate):
    values = body.model_dump(exclude_unset=True)
    if "api_key" in values:
        key = (values.pop("api_key") or "").strip()
        if key:
            values["api_key_encrypted"] = encrypt(key)
    if "base_url" in values and not values["base_url"]:
        values["base_url"] = None
    for k in ("name", "provider", "visibility"):
        if k in values and values[k] is None:
            raise HTTPException(status_code=400, detail=f"{k} cannot be empty")
    if not values:
        raise HTTPException(status_code=400, detail="Nothing to change")
    with transaction() as cur:
        if "name" in values and _name_taken(cur, values["name"], credential_id):
            raise HTTPException(status_code=409, detail=f"A credential named '{values['name']}' already exists")
        sets = ", ".join(f"{k} = %({k})s" for k in values)  # names come from the model's fixed fields
        cur.execute(f"update ref.api_credential set {sets}, updated_at = now() "
                    f"where credential_id = %(id)s returning credential_id", {**values, "id": credential_id})
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Credential not found")
    return _public(_get(credential_id))


@router.delete("/api/credentials/{credential_id}", dependencies=[Depends(require_admin)])
def delete_credential(credential_id: int):
    """Remove a credential. Refused while a pipeline uses it: give that pipeline another key first."""
    c = _get(credential_id)
    if c["pipelines"]:
        raise HTTPException(status_code=409, detail="Still used by: " + ", ".join(c["pipelines"]))
    with transaction() as cur:
        cur.execute("delete from ref.api_credential where credential_id = %(id)s", {"id": credential_id})
    return {"deleted": credential_id}


@router.post("/api/credentials/{credential_id}/test", dependencies=[Depends(require_admin)])
def test_credential(credential_id: int, body: CredentialTestIn):
    """Send one tiny prompt with this key to check that the key, endpoint and model work."""
    c = _get(credential_id)
    model_id = body.model_id
    if not model_id:
        rows = query("select model_id from ref.pipeline where credential_id = %(id)s order by pipeline_id desc limit 1",
                     {"id": credential_id})
        if not rows:
            raise HTTPException(status_code=400, detail="Give a model_id: no pipeline uses this key yet")
        model_id = rows[0]["model_id"]
    secret = credential_secret(credential_id)
    if not secret["api_key"]:
        return {"ok": False, "credential_id": credential_id, "error": "No API key saved"}
    cfg = {**secret, "model_id": model_id, "temperature": 0}
    started = time.monotonic()
    try:
        reply = _call_google(cfg) if c["provider"] == "google-genai" else _call_openai_compatible(cfg)
    except Exception as e:  # report the failure to the page instead of a 500
        return {"ok": False, "credential_id": credential_id, "model_id": model_id,
                "error": str(e).replace(secret["api_key"], "****")[:300]}
    return {"ok": True, "credential_id": credential_id, "model_id": model_id, "reply": reply.strip()[:100],
            "latency_ms": round(1000 * (time.monotonic() - started))}


@router.post("/api/credentials/import-from-settings", dependencies=[Depends(require_admin)])
def import_from_settings():
    """One-time move: copy the keys saved on the old Settings page (ref.model_config) into encrypted
    credentials. The same key used by several models becomes ONE credential. Entries with a broken
    endpoint or no key are skipped. Safe to run again: keys already imported are skipped."""
    old = query("""select config_id, display_name, provider, base_url, api_key from ref.model_config
                   order by is_active desc, config_id""")
    existing = {(r["provider"], r["base_url"], decrypt(r["api_key_encrypted"]))
                for r in query("select provider, base_url, api_key_encrypted from ref.api_credential")}
    created, skipped = [], []
    with transaction() as cur:
        for r in old:
            url = r["base_url"] or None
            if not r["api_key"] or (url and not url.startswith(("http://", "https://"))):
                skipped.append(f"{r['display_name']}: no key or invalid endpoint")
                continue
            sig = (r["provider"], url, r["api_key"])
            if sig in existing:
                skipped.append(f"{r['display_name']}: same key already imported")
                continue
            name = r["display_name"] if not _name_taken(cur, r["display_name"]) else f"{r['display_name']} ({r['config_id']})"
            cur.execute("""insert into ref.api_credential (name, provider, base_url, api_key_encrypted, visibility)
                           values (%(n)s, %(p)s, %(u)s, %(k)s, 'shared') returning credential_id""",
                        {"n": name, "p": r["provider"], "u": url, "k": encrypt(r["api_key"])})
            created.append({"credential_id": cur.fetchone()["credential_id"], "name": name,
                            "from_config_id": r["config_id"]})
            existing.add(sig)
    return {"created": created, "skipped": skipped}
