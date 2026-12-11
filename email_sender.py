import html
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

import config

ITALIC_RE = re.compile(r"\*([^*\r\n]+)\*")


def connect_smtp():
    context = ssl.create_default_context()
    server = smtplib.SMTP_SSL(
        config.SMTP_SERVER, config.SMTP_PORT, context=context, timeout=30
    )
    server.login(config.EMAIL_ADDRESS, config.EMAIL_PASSWORD)
    return server


def _generate_message_id():
    domain = config.EMAIL_ADDRESS.split("@")[1]
    return make_msgid(domain=domain)


def format_reply_subject(subject):
    cleaned = subject.strip()
    if cleaned.lower().startswith("re:"):
        return cleaned
    return f"Re: {cleaned}"


def _set_email_body(msg, body):
    plain_body = ITALIC_RE.sub(r"\1", body)
    msg.set_content(plain_body)

    if ITALIC_RE.search(body):
        escaped = html.escape(body.replace("\r\n", "\n").strip())
        html_body = ITALIC_RE.sub(r"<em>\1</em>", escaped).replace("\n", "<br>")
        msg.add_alternative(f"<html><body>{html_body}</body></html>", subtype="html")


def build_initial_email(to_email, subject, body):
    message_id = _generate_message_id()
    msg = EmailMessage()
    msg["From"] = formataddr((config.SENDER_NAME, config.EMAIL_ADDRESS))
    msg["To"] = to_email
    msg["Subject"] = subject.strip()
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = message_id
    _set_email_body(msg, body)
    return msg, message_id


def build_followup_email(to_email, subject, body, reference_ids):
    message_id = _generate_message_id()
    msg = EmailMessage()
    msg["From"] = formataddr((config.SENDER_NAME, config.EMAIL_ADDRESS))
    msg["To"] = to_email
    msg["Subject"] = format_reply_subject(subject)
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = message_id
    if reference_ids:
        msg["In-Reply-To"] = reference_ids[-1]
        msg["References"] = " ".join(reference_ids)
    _set_email_body(msg, body)
    return msg, message_id


def send_initial_email(server, to_email, subject, body):
    msg, message_id = build_initial_email(to_email, subject, body)
    server.send_message(msg)
    return message_id


def send_followup_email(server, to_email, subject, body, reference_ids):
    msg, message_id = build_followup_email(to_email, subject, body, reference_ids)
    server.send_message(msg)
    return message_id