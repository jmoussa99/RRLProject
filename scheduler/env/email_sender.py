"""
Send emails via SMTP. Configure with environment variables for real delivery.
Used by the scheduler agent for meeting invites and notifications.
"""
import os
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import Optional


def send_email(
    to_email: str,
    subject: str,
    body: str,
    cc: Optional[str] = None,
) -> str:
    """
    Send a plain-text email. Returns a success or error message string.

    Environment variables (all optional; if missing, returns a no-op message):
    - SMTP_HOST: e.g. smtp.gmail.com
    - SMTP_PORT: e.g. 587
    - SMTP_USER: login username (often same as FROM_EMAIL)
    - SMTP_PASSWORD or SMTP_APP_PASSWORD: password or app password
    - FROM_EMAIL: sender address shown to recipient
    """
    host = os.environ.get("SMTP_HOST")
    port_str = os.environ.get("SMTP_PORT", "587")
    user = os.environ.get("SMTP_USER")
    password = os.environ.get("SMTP_PASSWORD") or os.environ.get("SMTP_APP_PASSWORD")
    from_email = os.environ.get("FROM_EMAIL") or user

    if not all([host, user, password]):
        return (
            "Email not configured. To send real emails, add to .env: "
            "SMTP_HOST, SMTP_PORT (e.g. 587), SMTP_USER, SMTP_PASSWORD (or SMTP_APP_PASSWORD), "
            "and optionally FROM_EMAIL. For now the invite was composed but not sent; "
            "you can copy it from the chat or configure SMTP to enable delivery."
        )

    try:
        port = int(port_str)
    except ValueError:
        port = 587

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = from_email
    msg["To"] = to_email
    if cc:
        msg["Cc"] = cc

    msg.attach(MIMEText(body, "plain", "utf-8"))

    recipients = [r.strip() for r in to_email.split(",")]
    if cc:
        recipients.extend(r.strip() for r in cc.split(","))

    try:
        with smtplib.SMTP(host, port) as server:
            server.starttls()
            server.login(user, password)
            server.sendmail(from_email, recipients, msg.as_string())
        return f"Email sent to {to_email}: {subject}"
    except smtplib.SMTPAuthenticationError as e:
        return f"Email failed (authentication): {e}. Check SMTP_USER and SMTP_PASSWORD (or use an app password)."
    except Exception as e:
        return f"Email failed: {e}"
