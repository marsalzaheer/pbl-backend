"""E-mail: Jinja2 HTML templates + SMTP (aiosmtplib). Falls back to a dev outbox when SMTP is not configured."""
import base64
import logging
import re
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

import aiosmtplib
from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.config import settings
from app.core import timeutil as tu

log = logging.getLogger("smartpak.email")
TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates" / "email"
_env = Environment(loader=FileSystemLoader(str(TEMPLATE_DIR)), autoescape=select_autoescape(["html"]))


class EmailService:
    sent: list[dict] = []  # in-memory record (used by tests and the admin e-mail page)

    @staticmethod
    def mode() -> str:
        return "smtp" if settings.smtp_enabled else "outbox"

    @staticmethod
    def render(template: str, ctx: dict, qr_src: str | None = None) -> str:
        base = {"app_name": "SmartPak", "app_url": settings.FRONTEND_URL, "year": tu.utcnow().year, "qr_src": qr_src}
        return _env.get_template(f"{template}.html").render(**{**base, **ctx})

    @classmethod
    async def send(cls, to: str, subject: str, template: str, ctx: dict,
                   attachments: list[tuple[str, bytes, str]] | None = None, qr_png: bytes | None = None) -> dict:
        use_smtp = settings.smtp_enabled
        qr_src = None
        if qr_png:
            qr_src = "cid:qrcode" if use_smtp else "data:image/png;base64," + base64.b64encode(qr_png).decode()
        html = cls.render(template, ctx, qr_src)
        record = {"to": to, "subject": subject, "template": template, "html": html, "at": tu.utcnow(),
                  "attachments": [a[0] for a in (attachments or [])], "has_qr": bool(qr_png), "status": "outbox"}
        if use_smtp:
            try:
                msg = EmailMessage()
                msg["From"], msg["To"], msg["Subject"] = settings.SMTP_FROM, to, subject
                msg.set_content(re.sub(r"<[^>]+>", " ", html)[:2000])
                msg.add_alternative(html, subtype="html")
                if qr_png:
                    msg.get_payload()[1].add_related(qr_png, "image", "png", cid="<qrcode>")
                for name, data, mime in attachments or []:
                    maintype, subtype = mime.split("/")
                    msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
                await aiosmtplib.send(msg, hostname=settings.SMTP_HOST, port=settings.SMTP_PORT,
                                      username=settings.SMTP_USER, password=settings.SMTP_PASSWORD, start_tls=True, timeout=20)
                record["status"] = "sent"
            except Exception as exc:  # never crash the business flow because of mail
                log.error("SMTP send failed to %s: %s", to, exc)
                record["status"] = "failed"
                record["error"] = str(exc)
        else:
            cls._write_outbox(to, html, qr_png is not None)
            log.info("E-mail (dev outbox) to %s: %s", to, subject)
        cls.sent.append(record)
        del cls.sent[:-300]
        return record

    @staticmethod
    def _write_outbox(to: str, html: str, _qr: bool) -> None:
        try:
            folder = Path(settings.OUTBOX_DIR)
            folder.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            safe = re.sub(r"[^a-zA-Z0-9@._-]", "_", to)
            (folder / f"{stamp}_{safe}.html").write_text(html, encoding="utf-8")
        except OSError as exc:
            log.warning("Could not write outbox file: %s", exc)
