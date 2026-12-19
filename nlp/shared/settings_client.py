"""Model settings for labeling runs.

Reads a model from ref.model_config (the table behind the dashboard's Settings page) and gives a
client with the same interface as GenAIClient in relevance_v2.py: generate(prompt) -> str, plus
a .calls counter. Used by nlp/run_with_settings.py; the existing scripts are not changed.

Needs DATABASE_URL (environment variable, or the line in backend/.env) and: pip install psycopg2-binary
"""
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
AUTH_ERROR = re.compile(r"API key|API_KEY_INVALID|UNAUTHENTICATED|PERMISSION_DENIED|\b401\b|\b403\b")


def database_url() -> str:
    url = os.getenv("DATABASE_URL")
    if url:
        return url
    env = REPO / "backend" / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("DATABASE_URL="):
                return line.split("=", 1)[1].split(" #", 1)[0].strip().strip('"').strip("'")
    raise SystemExit("DATABASE_URL not found: set it as an environment variable or put it in backend/.env")


def load_model_config(config_id=None, need_key: bool = True) -> dict:
    """The active model from Settings (or the one with this config_id), including its API key."""
    import psycopg2
    import psycopg2.extras

    conn = psycopg2.connect(database_url())
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """select config_id, display_name, provider, model_id, base_url, api_key, temperature, is_active
                   from ref.model_config
                   where (%(id)s::int is null and is_active) or config_id = %(id)s""",
                {"id": config_id})
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        raise SystemExit(f"Model config {config_id} not found" if config_id else
                         "No active model: choose one on the Settings page (PUT /api/settings/active)")
    cfg = dict(row)
    cfg["temperature"] = float(cfg["temperature"])
    if need_key and not cfg["api_key"]:
        raise SystemExit(f"No API key saved for '{cfg['display_name']}': add it on the Settings page")
    return cfg


class SettingsClient:
    """Calls the model described by a ref.model_config row. Errors are raised the same way as
    GenAIClient, so the scripts' retry/backoff keeps working: auth problems raise `fatal_error`
    (stop at once), anything else raises RuntimeError with the message (retried; "429" in the
    message triggers the long quota backoff). The API key is never included in error messages."""

    def __init__(self, cfg: dict, fatal_error=RuntimeError, json_mode: bool = True, timeout_s: int = 120):
        self.cfg, self.fatal_error, self.json_mode, self.timeout_s = cfg, fatal_error, json_mode, timeout_s
        self.model, self.temperature = cfg["model_id"], cfg["temperature"]
        self.calls = 0
        if cfg["provider"] == "google-genai":
            try:
                from google import genai
                from google.genai import types
            except ImportError:
                raise SystemExit("google-genai is not installed: pip install google-genai")
            self.types = types
            opts = {"timeout": timeout_s * 1000}
            if cfg["base_url"]:
                opts["base_url"] = cfg["base_url"]
            self.client = genai.Client(api_key=cfg["api_key"], http_options=types.HttpOptions(**opts))
        elif cfg["provider"] == "openai-compatible":
            if not cfg["base_url"]:
                raise SystemExit("openai-compatible models need a base_url (e.g. https://host/v1) in Settings")
        else:
            raise SystemExit(f"Unknown provider: {cfg['provider']}")

    def generate(self, prompt: str) -> str:
        self.calls += 1
        try:
            if self.cfg["provider"] == "google-genai":
                return self._google(prompt)
            return self._openai(prompt)
        except Exception as e:
            msg = str(e)
            if self.cfg["api_key"]:
                msg = msg.replace(self.cfg["api_key"], "****")
            if AUTH_ERROR.search(msg):
                raise self.fatal_error(msg[:300]) from None
            if self.json_mode and re.search(r"mime|json mode|response_schema", msg, re.I) and "429" not in msg:
                print("  ! this model doesn't support JSON mode; continuing without it")
                self.json_mode = False
                return self.generate(prompt)
            raise RuntimeError(msg) from None

    def _google(self, prompt: str) -> str:
        kwargs = {"temperature": self.temperature}
        if self.json_mode:
            kwargs["response_mime_type"] = "application/json"
        resp = self.client.models.generate_content(
            model=self.model, contents=prompt, config=self.types.GenerateContentConfig(**kwargs))
        return resp.text or ""

    def _openai(self, prompt: str) -> str:
        # no response_format: the prompts ask for a JSON list, which OpenAI's json_object mode doesn't allow
        req = urllib.request.Request(
            self.cfg["base_url"].rstrip("/") + "/chat/completions",
            data=json.dumps({"model": self.model, "temperature": self.temperature,
                             "messages": [{"role": "user", "content": prompt}]}).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.cfg['api_key']}"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                return json.load(r)["choices"][0]["message"]["content"] or ""
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"HTTP {e.code}: {e.read().decode(errors='replace')[:200]}")
