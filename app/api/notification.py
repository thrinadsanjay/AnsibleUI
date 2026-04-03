"""
Notification API endpoints for sending notifications (SMTP, Teams) on playbook events and schedules.
"""
from fastapi import APIRouter, HTTPException, Depends, Body
from pydantic import BaseModel
from typing import Optional
from ..auth.middleware import get_current_user
from ..core.licensing import require_feature
import smtplib, json, os, requests

router = APIRouter(
    prefix="/api/notifications",
    tags=["notifications"],
    dependencies=[Depends(require_feature("notifications"))],
)

NOTIFY_CONFIG = os.path.abspath(os.path.join(os.path.dirname(__file__), '../../config/notification_config.json'))

def load_config():
    if not os.path.isfile(NOTIFY_CONFIG):
        return {}
    with open(NOTIFY_CONFIG, 'r', encoding='utf-8') as f:
        return json.load(f)

def save_config(cfg):
    with open(NOTIFY_CONFIG, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, indent=2)

class NotificationSettings(BaseModel):
    smtp_server: Optional[str] = None
    smtp_port: Optional[int] = 587
    smtp_user: Optional[str] = None
    smtp_password: Optional[str] = None
    email_from: Optional[str] = None
    email_to: Optional[str] = None
    teams_webhook: Optional[str] = None
    enabled: bool = True
    notify_on_success: bool = True
    notify_on_failure: bool = True
    notify_on_start: bool = False
    teams_on_success: bool = True
    teams_on_failure: bool = True
    smtp_tls: bool = True

class NotificationMessage(BaseModel):
    subject: str
    body: str
    to: Optional[str] = None
    channel: Optional[str] = "email"  # email or teams

@router.get("/settings", response_model=NotificationSettings)
async def get_settings(user: str = Depends(get_current_user)):
    return load_config()

@router.post("/settings", response_model=NotificationSettings)
async def update_settings(cfg: NotificationSettings = Body(...), user: str = Depends(get_current_user)):
    existing = load_config()
    data = cfg.dict()
    # Preserve stored password if not being updated
    if not data.get('smtp_password'):
        data['smtp_password'] = existing.get('smtp_password')
    save_config(data)
    return data

@router.post("/send")
async def send_notification(msg: NotificationMessage = Body(...), user: str = Depends(get_current_user)):
    cfg = load_config()
    if not cfg.get("enabled", True):
        raise HTTPException(status_code=400, detail="Notifications are disabled.")
    if msg.channel == "email":
        smtp_server = cfg.get("smtp_server")
        if not smtp_server:
            raise HTTPException(status_code=400, detail="SMTP server not configured.")
        try:
            use_tls = cfg.get("smtp_tls", True)
            server = smtplib.SMTP(smtp_server, cfg.get("smtp_port", 587))
            if use_tls:
                server.starttls()
            if cfg.get("smtp_user") and cfg.get("smtp_password"):
                server.login(cfg["smtp_user"], cfg["smtp_password"])
            from_addr = cfg.get("email_from", cfg.get("smtp_user", "ansible@localhost"))
            to_addr = msg.to or cfg.get("email_to")
            if not to_addr:
                raise HTTPException(status_code=400, detail="No recipient email address configured.")
            message = f"Subject: {msg.subject}\nFrom: {from_addr}\nTo: {to_addr}\n\n{msg.body}"
            server.sendmail(from_addr, to_addr, message)
            server.quit()
            return {"status": "sent", "channel": "email"}
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Email send failed: {e}")
    elif msg.channel == "teams":
        webhook = cfg.get("teams_webhook")
        if not webhook:
            raise HTTPException(status_code=400, detail="Teams webhook not configured.")
        try:
            payload = {"text": f"**{msg.subject}**\n\n{msg.body}"}
            resp = requests.post(webhook, json=payload, timeout=10)
            if resp.status_code in (200, 202):
                return {"status": "sent", "channel": "teams"}
            else:
                raise HTTPException(status_code=500, detail=f"Teams send failed: {resp.text}")
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Teams send failed: {e}")
    else:
        raise HTTPException(status_code=400, detail="Unknown channel. Use 'email' or 'teams'.")
