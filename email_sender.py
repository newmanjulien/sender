import html
import io
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from itertools import groupby

from PIL import Image

import config

QUOTE_LINE_RE = re.compile(r"^>\s?(.*)$")
ITALIC_RE = re.compile(r"\*(?!\s)([^*\n]+?)(?<!\s)\*")
URL_RE = re.compile(
    r"^(?:https?://)?[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?:/\S*)?$", re.IGNORECASE
)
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


def _to_rgb(img):
    """Flatten transparency onto white and convert to RGB."""
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.split()[-1])
        return background
    return img.convert("RGB")


def optimize_image(path):
    """Return (png_bytes, width_px) for an email-ready version of `path`."""
    with Image.open(path) as source:
        base = _to_rgb(source)

    width = min(base.width, config.IMAGE_MAX_WIDTH_PX)
    while True:
        resized = base.copy()
        resized.thumbnail((width, base.height), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        resized.quantize(
            colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE
        ).save(buf, format="PNG", optimize=True)
        data = buf.getvalue()

        if len(data) <= config.IMAGE_MAX_BYTES:
            return data, resized.width
        next_width = int(width * 0.85)
        if next_width < config.IMAGE_MIN_WIDTH_PX or next_width >= width:
            print(
                f"Warning: {path.name} is {len(data) // 1000} KB after compression "
                f"(target {config.IMAGE_MAX_BYTES // 1000} KB); sending anyway"
            )
            return data, resized.width
        width = next_width


def _normalize_href(url):
    url = url.strip()
    return url if url.lower().startswith(("http://", "https://")) else f"https://{url}"


def _format_html_inline(text, linkify_standalone_url=False):
    stripped = text.strip()
    if linkify_standalone_url and URL_RE.match(stripped):
        href = html.escape(_normalize_href(stripped), quote=True)
        return f'<a href="{href}">{html.escape(stripped)}</a>'
    return ITALIC_RE.sub(r"<em>\1</em>", html.escape(text))


def _render_plain_body(body, image=None):
    lines = []
    for line in body.replace("\r\n", "\n").split("\n"):
        if line.strip() == IMAGE_PLACEHOLDER:
            if image:
                lines.append(f"[{image['alt']}]")
            continue
        quote_match = QUOTE_LINE_RE.match(line)
        text = quote_match.group(1) if quote_match else line
        lines.append(ITALIC_RE.sub(r"\1", text))
    return "\n".join(lines)


def _render_html_body(body, image=None, image_cid=None):
    lines = [
        line
        for line in body.replace("\r\n", "\n").strip().split("\n")
        if image or line.strip() != IMAGE_PLACEHOLDER
    ]
    kind_of = lambda l: (
        "image" if l.strip() == IMAGE_PLACEHOLDER
        else "quote" if QUOTE_LINE_RE.match(l)
        else "text"
    )
    parts = []
    for kind, group in groupby(lines, key=kind_of):
        if kind == "quote":
            inner = "<br>".join(
                _format_html_inline(QUOTE_LINE_RE.match(l).group(1), linkify_standalone_url=True)
                for l in group
            )
            parts.append(f'<blockquote style="{QUOTE_STYLE}">{inner}</blockquote>')
        elif kind == "image":
            img_tag = (
                f'<img src="cid:{image_cid}" alt="{html.escape(image["alt"], quote=True)}" '
                f'width="{image["display_width"]}" style="{IMAGE_STYLE}">'
            )
            if image.get("link"):
                href = html.escape(_normalize_href(image["link"]), quote=True)
                img_tag = f'<a href="{href}">{img_tag}</a>'
            parts.extend(img_tag for _ in group)
        else:
            parts.append("<br>".join(_format_html_inline(l) for l in group))
    return f"<html><body>{''.join(parts)}</body></html>"


def send_email(server, to_email, subject, body, reference_ids=None, image=None, is_reply=False):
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

    msg.set_content(_render_plain_body(body, image))
    has_quote = any(QUOTE_LINE_RE.match(l) for l in body.replace("\r\n", "\n").split("\n"))
    if image or has_quote or ITALIC_RE.search(body):
        image_cid = make_msgid(domain=domain) if image else None
        html_body = _render_html_body(body, image, image_cid[1:-1] if image_cid else None)
        msg.add_alternative(html_body, subtype="html")
        if image:
            msg.get_payload()[1].add_related(
                image["bytes"],
                maintype="image",
                subtype="png",
                cid=image_cid,
                disposition="inline",
                filename="example.png",
            )

    server.send_message(msg)
    return message_id