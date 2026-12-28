import html
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from itertools import groupby

import config

QUOTE_LINE_RE = re.compile(r"^>\s?(.*)$")
ITALIC_RE = re.compile(r"\*(?!\s)([^*\n]+?)(?<!\s)\*")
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


def _normalize_href(url):
    url = url.strip()
    return url if url.lower().startswith(("http://", "https://")) else f"https://{url}"


def _format_html_inline(text, linkify_standalone_url=False):
    stripped = text.strip()
    if linkify_standalone_url and URL_RE.match(stripped):
        href = html.escape(_normalize_href(stripped), quote=True)
        return f'<a href="{href}">{html.escape(stripped)}</a>'
    return ITALIC_RE.sub(r"<em>\1</em>", html.escape(text))


def _render_plain_body(body):
    lines = []
    for line in body.replace("\r\n", "\n").split("\n"):
        quote_match = QUOTE_LINE_RE.match(line)
        text = quote_match.group(1) if quote_match else line
        lines.append(ITALIC_RE.sub(r"\1", text))
    return "\n".join(lines)


def _render_html_body(body):
    lines = body.replace("\r\n", "\n").strip().split("\n")
    kind_of = lambda l: "quote" if QUOTE_LINE_RE.match(l) else "text"
    parts = []
    for kind, group in groupby(lines, key=kind_of):
        if kind == "quote":
            inner = "<br>".join(
                _format_html_inline(QUOTE_LINE_RE.match(l).group(1), linkify_standalone_url=True)
                for l in group
            )
            parts.append(f'<blockquote style="{QUOTE_STYLE}">{inner}</blockquote>')
        else:
            parts.append("<br>".join(_format_html_inline(l) for l in group))
    return f"<html><body>{''.join(parts)}</body></html>"


def send_email(server, to_email, subject, body, reference_ids=None, is_reply=False):
    domain = config.EMAIL_ADDRESS.split("@")[1]
    message_id = make_msgid(domain=domain)
    cleaned_subject = subject.strip()
    if (is_reply or reference_ids) and not cleaned_subject.lower().startswith("re:"):
        cleaned_subject = f"Re: {cleaned_subject}"

    msg = EmailMessage()
    msg["From"] = formataddr((config.SENDER_NAME, config.EMAIL_ADDRESS))
    msg["To"] = to_email
    msg["Subject"] = cleaned_subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = message_id
    if reference_ids:
        msg["In-Reply-To"] = reference_ids[-1]
        msg["References"] = " ".join(reference_ids)

    msg.set_content(_render_plain_body(body))
    has_quote = any(QUOTE_LINE_RE.match(l) for l in body.replace("\r\n", "\n").split("\n"))
    if has_quote or ITALIC_RE.search(body):
        msg.add_alternative(_render_html_body(body), subtype="html")

    server.send_message(msg)
    return message_id