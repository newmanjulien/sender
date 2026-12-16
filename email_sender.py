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
BULLET_LINE_RE = re.compile(r"^[-•]\s+(.*)$")
LIST_STYLE = "margin:0;padding-left:1.4em"
QUOTE_STYLE = "margin:0 0 0 0.8ex;border-left:1px solid #ccc;padding-left:1ex"
IMAGE_PLACEHOLDER = "[[IMAGE]]"
IMAGE_STYLE = "display:block;max-width:100%;height:auto;border:1px solid #eee"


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


def _normalize_href(url):
    url = url.strip()
    if url.lower().startswith(("http://", "https://")):
        return url
    return f"https://{url}"


def _render_plain_body(body, image=None):
    lines = []
    for line in body.replace("\r\n", "\n").split("\n"):
        if line.strip() == IMAGE_PLACEHOLDER:
            if image:
                lines.append(f"[{image['alt']}]")
            continue
        quote_match = QUOTE_LINE_RE.match(line)
        if quote_match:
            line = quote_match.group(1)
        lines.append(ITALIC_RE.sub(r"\1", line))
    return "\n".join(lines)


def _format_html_inline(text, linkify_standalone_url=False):
    stripped = text.strip()
    if linkify_standalone_url and URL_RE.match(stripped):
        href = _normalize_href(stripped)
        return f'<a href="{html.escape(href, quote=True)}">{html.escape(stripped)}</a>'
    escaped = html.escape(text)
    return ITALIC_RE.sub(r"<em>\1</em>", escaped)


def _render_image_html(image, cid):
    img = (
        f'<img src="cid:{cid}" alt="{html.escape(image["alt"], quote=True)}" '
        f'width="{image["display_width"]}" style="{IMAGE_STYLE}">'
    )
    if image.get("link"):
        href = html.escape(_normalize_href(image["link"]), quote=True)
        return f'<a href="{href}">{img}</a>'
    return img


def _render_html_body(body, image=None, image_cid=None):
    lines = body.replace("\r\n", "\n").strip().split("\n")
    parts = []
    quote_buffer = []
    bullet_buffer = []
    prev_type = None

    def flush_bullets():
        nonlocal prev_type
        if not bullet_buffer:
            return
        items = "".join(
            f"<li>{_format_html_inline(b)}</li>" for b in bullet_buffer
        )
        parts.append(f'<ul style="{LIST_STYLE}">{items}</ul>')
        bullet_buffer.clear()
        prev_type = "list"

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
        bullet_match = BULLET_LINE_RE.match(line)
        if bullet_match:
            flush_quote()
            bullet_buffer.append(bullet_match.group(1))
            continue
        flush_bullets()
        if line.strip() == IMAGE_PLACEHOLDER:
            flush_quote()
            if not image:
                continue
            if prev_type == "text":
                parts.append("<br>")
            parts.append(_render_image_html(image, image_cid))
            prev_type = "image"
        elif quote_match:
            quote_buffer.append(quote_match.group(1))
        else:
            flush_quote()
            if prev_type in ("text", "list"):
                parts.append("<br>")
            parts.append(_format_html_inline(line))
            prev_type = "text"

    flush_quote()
    flush_bullets()
    return f"<html><body>{''.join(parts)}</body></html>"


def _set_email_body(msg, body, image=None):
    """Set the plain-text body, plus an HTML alternative when needed.

    `image` (optional) is a dict with keys: bytes, display_width, alt, link.
    It's embedded inline (CID) where the [[IMAGE]] placeholder line appears.
    """
    plain_body = _render_plain_body(body, image)
    msg.set_content(plain_body)

    has_quote = any(
        QUOTE_LINE_RE.match(line) for line in body.replace("\r\n", "\n").split("\n")
    )
    has_bullets = any(
        BULLET_LINE_RE.match(line) for line in body.replace("\r\n", "\n").split("\n")
    )
    if not (image or ITALIC_RE.search(body) or has_quote or has_bullets):
        return

    image_cid = make_msgid(domain=config.EMAIL_ADDRESS.split("@")[1]) if image else None
    cid_value = image_cid[1:-1] if image_cid else None
    msg.add_alternative(_render_html_body(body, image, cid_value), subtype="html")

    if image:
        html_part = msg.get_payload()[1]
        html_part.add_related(
            image["bytes"],
            maintype="image",
            subtype="png",
            cid=image_cid,
            disposition="inline",
            filename="example.png",
        )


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


def build_followup_email(to_email, subject, body, reference_ids, image=None):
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
    _set_email_body(msg, body, image)
    return msg, message_id


def send_initial_email(server, to_email, subject, body):
    msg, message_id = build_initial_email(to_email, subject, body)
    server.send_message(msg)
    return message_id


def send_followup_email(server, to_email, subject, body, reference_ids, image=None):
    msg, message_id = build_followup_email(to_email, subject, body, reference_ids, image)
    server.send_message(msg)
    return message_id