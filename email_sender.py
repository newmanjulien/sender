import html
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

import config

ITALIC_RE = re.compile(r"\*([^*\r\n]+)\*")
QUOTE_LINE_RE = re.compile(r"^>\s?(.*)$")
URL_RE = re.compile(
    r"^(?:https?://)?[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?:/\S*)?$", re.IGNORECASE
)
QUOTE_STYLE = "margin:0 0 0 0.8ex;border-left:1px solid #ccc;padding-left:1ex"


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


def _render_plain_body(body):
    lines = []
    for line in body.replace("\r\n", "\n").split("\n"):
        quote_match = QUOTE_LINE_RE.match(line)
        if quote_match:
            line = quote_match.group(1)
        lines.append(ITALIC_RE.sub(r"\1", line))
    return "\n".join(lines)


def _format_html_inline(text, linkify_standalone_url=False):
    stripped = text.strip()
    if linkify_standalone_url and URL_RE.match(stripped):
        href = (
            stripped
            if stripped.lower().startswith(("http://", "https://"))
            else f"https://{stripped}"
        )
        return f'<a href="{html.escape(href, quote=True)}">{html.escape(stripped)}</a>'
    escaped = html.escape(text)
    return ITALIC_RE.sub(r"<em>\1</em>", escaped)


def _render_html_body(body):
    lines = body.replace("\r\n", "\n").strip().split("\n")
    parts = []
    quote_buffer = []
    prev_type = None

    def flush_quote():
        nonlocal prev_type
        if not quote_buffer:
            return
        inner = "<br>".join(
            _format_html_inline(qline, linkify_standalone_url=True)
            for qline in quote_buffer
        )
        parts.append(f'<blockquote style="{QUOTE_STYLE}">{inner}</blockquote>')
        quote_buffer.clear()
        prev_type = "quote"

    for line in lines:
        quote_match = QUOTE_LINE_RE.match(line)
        if quote_match:
            quote_buffer.append(quote_match.group(1))
        else:
            flush_quote()
            if prev_type == "text":
                parts.append("<br>")
            parts.append(_format_html_inline(line))
            prev_type = "text"

    flush_quote()
    return f"<html><body>{''.join(parts)}</body></html>"


def _set_email_body(msg, body):
    plain_body = _render_plain_body(body)
    msg.set_content(plain_body)

    has_quote = any(
        QUOTE_LINE_RE.match(line) for line in body.replace("\r\n", "\n").split("\n")
    )
    if ITALIC_RE.search(body) or has_quote:
        msg.add_alternative(_render_html_body(body), subtype="html")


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