import hmac
import os
from typing import Optional

from dotenv import load_dotenv
from fastapi import Header, HTTPException

load_dotenv()
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN")  # required for every settings change (POST/PUT/DELETE)


def require_admin(x_admin_token: Optional[str] = Header(None)):
    """Every settings change must send the header X-Admin-Token with the value of ADMIN_TOKEN."""
    if not ADMIN_TOKEN:
        raise HTTPException(status_code=503, detail="ADMIN_TOKEN is not set on the server")
    if not x_admin_token or not hmac.compare_digest(x_admin_token, ADMIN_TOKEN):
        raise HTTPException(status_code=401, detail="Missing or wrong admin token")
