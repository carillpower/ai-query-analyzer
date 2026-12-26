# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage

from app.config import Settings

log = logging.getLogger(__name__)
app_name = 'B-Query'

class EmailError(RuntimeError):
    pass


class EmailSender:


    def __init__(self, settings: Settings) -> None:

        self._settings = settings

    @property
    def enabled(self) -> bool:

        return self._settings.email_enabled

    async def send_magic_link(self, to_email: str, link: str) -> bool:

        if not self.enabled:

            log.warning(
                "SMTP disabled — MAGIC LINK (dev only)",
                extra={"fields": {"to": to_email, "link": link}},
            )
            return False

        subject = "Your sign-in link for "+app_name
        text = (
            "Sign in to "+app_name+" using the link below.\n\n"
            f"{link}\n\n"
            f"The link expires in {self._settings.magic_link_ttl_minutes} minutes and can "
            "be used once.\n\n"
            "If you did not request this, you can ignore this email.\n"
        )
        html = (
            "<p>Sign in to "+app_name+":</p>"
            f'<p><a href="{link}">Sign in</a></p>'
            f"<p>The link expires in {self._settings.magic_link_ttl_minutes} minutes and "
            "can be used once.</p>"
            "<p>If you did not request this, you can ignore this email.</p>"
        )

        import asyncio

        await asyncio.to_thread(self._send_sync, to_email, subject, text, html)
        return True

    def _send_sync(self, to_email: str, subject: str, text: str, html: str) -> None:








        settings = self._settings
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = f"{app_name} <{settings.smtp_from}>"
        message["To"] = to_email
        message.set_content(text)
        message.add_alternative(html, subtype="html")

        try:
            if settings.smtp_port == 465:
                context = ssl.create_default_context()
                with smtplib.SMTP_SSL(
                    settings.smtp_host, settings.smtp_port,
                    timeout=settings.smtp_timeout_seconds, context=context,
                ) as smtp:
                    smtp.login(settings.smtp_user, settings.smtp_pass)
                    smtp.send_message(message)
            else:
                with smtplib.SMTP(
                    settings.smtp_host, settings.smtp_port,
                    timeout=settings.smtp_timeout_seconds,
                ) as smtp:
                    smtp.ehlo()
                    smtp.starttls(context=ssl.create_default_context())
                    smtp.ehlo()
                    smtp.login(settings.smtp_user, settings.smtp_pass)
                    smtp.send_message(message)
        except smtplib.SMTPAuthenticationError as exc:

            raise EmailError(
                "SMTP authentication failed. Gmail requires an App Password (16 characters) "
                "with 2-Step Verification enabled — the account password is rejected with "
                f"535 5.7.8. Server said: {exc.smtp_code} {exc.smtp_error!r}"
            ) from exc
        except smtplib.SMTPRecipientsRefused as exc:
            raise EmailError(f"recipient refused: {exc.recipients}") from exc
        except (smtplib.SMTPException, OSError) as exc:
            raise EmailError(f"could not send email: {exc}") from exc
