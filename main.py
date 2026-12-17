import csv
import hashlib
import random
import re
import smtplib
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

import config
from email_sender import connect_smtp, optimize_image, send_email

CAMPAIGN_PREFIX = {"campaign1": "", "campaign2": "C2_"}
BASE_FIELDS = ("FirstName", "Email", "Company", "ContractType", "Link", "Image")
TRACKING_FIELDS = (
    "InitialSent",
    "FollowUpSent",
    "FollowUp2Sent",
    "InitialMessageID",
    "FollowUpMessageID",
)
FIELDNAMES = [
    *BASE_FIELDS,
    *(f"{prefix}{field}" for prefix in CAMPAIGN_PREFIX.values() for field in TRACKING_FIELDS),
]
REQUIRED_FIELDS = {
    "campaign1": ("FirstName", "Email", "Company", "ContractType", "Link"),
    "campaign2": ("FirstName", "Email"),
}
PLACEHOLDER_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")


class StepConfig(NamedTuple):
    sent_col: str
    id_col: str | None
    ref_cols: tuple[str, ...]
    prev_col: str | None
    delay_hours: int
    label: str


STEPS = {
    "initial": StepConfig("InitialSent", "InitialMessageID", (), None, 0, "initial"),
    "followup": StepConfig(
        "FollowUpSent", "FollowUpMessageID", ("InitialMessageID",), "InitialSent", config.FOLLOWUP_DELAY_HOURS, "follow-up 1"
    ),
    "followup2": StepConfig(
        "FollowUp2Sent", None, ("InitialMessageID", "FollowUpMessageID"), "FollowUpSent", config.FOLLOWUP2_DELAY_HOURS, "follow-up 2"
    ),
}


def col(campaign, name):
    return f"{CAMPAIGN_PREFIX[campaign]}{name}"


def get_missing_fields(contact, campaign, email_type):
    missing = [f for f in REQUIRED_FIELDS[campaign] if not contact.get(f, "").strip()]
    if campaign == "campaign1" and email_type in ("initial", "followup"):
        image_name = contact.get("Image", "").strip()
        if not image_name:
            missing.append("Image")
        elif not (config.IMAGES_DIR / image_name).is_file():
            missing.append(f"Image (file not found: images/{image_name})")
    return missing


def build_image(contact):
    """Load, compress, and describe the contact's inline image (follow-up 1)."""
    path = config.IMAGES_DIR / contact["Image"].strip()
    data, width = optimize_image(path)
    return {
        "bytes": data,
        "display_width": min(config.IMAGE_DISPLAY_WIDTH_PX, max(1, width // 2)),
        "alt": personalize(config.IMAGE_ALT, contact),
        "link": contact["Link"].strip(),
    }


def load_campaign_templates():
    templates = {}
    for campaign in CAMPAIGN_PREFIX:
        camp_dir = config.TEMPLATES_DIR / campaign
        subjects = {}
        for variant, filename in config.SUBJECT_TEMPLATES.items():
            text = (camp_dir / filename).read_text(encoding="utf-8").strip()
            if not text:
                raise ValueError(f"Subject template {campaign}/{filename} is empty")
            subjects[variant] = text
        templates[campaign] = {
            "subjects": subjects,
            "initial": (camp_dir / "initial_body.txt").read_text(encoding="utf-8"),
            "followup": (camp_dir / "followup_body.txt").read_text(encoding="utf-8"),
            "followup2": (camp_dir / "followup2_body.txt").read_text(encoding="utf-8"),
        }
    return templates


def pick_subject_variant(email):
    """Deterministically assign a 50/50 subject variant from the email address."""
    variants = list(config.SUBJECT_TEMPLATES.keys())
    digest = hashlib.sha256(email.strip().lower().encode("utf-8")).digest()
    return variants[digest[0] % len(variants)]


def personalize(text, contact):
    def replace(match):
        key = match.group(1)
        if key not in contact:
            raise ValueError(f"Unknown template variable: {{{{ {key} }}}}")
        value = contact[key].strip()
        if not value:
            raise ValueError(f"Empty value for template variable: {key}")
        return value

    rendered = PLACEHOLDER_RE.sub(replace, text)
    if "{{" in rendered or "}}" in rendered:
        raise ValueError("Unclosed or malformed template placeholder")
    return rendered


def load_contacts():
    with open(config.CONTACTS_FILE, mode="r", encoding="utf-8", newline="") as f:
        return [
            {field: row.get(field) or "" for field in FIELDNAMES}
            for row in csv.DictReader(f)
        ]


def save_contacts(contacts):
    temp_file = config.CONTACTS_FILE.with_suffix(".csv.tmp")
    with open(temp_file, mode="w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(contacts)
    temp_file.replace(config.CONTACTS_FILE)


def is_due(sent_at_str, now, delay):
    return now - datetime.fromisoformat(sent_at_str) >= delay


def campaign_state(contact, campaign):
    if contact[col(campaign, "FollowUp2Sent")]:
        return "completed"
    if contact[col(campaign, "InitialSent")]:
        return "in_progress"
    return "not_started"


def next_followup(contact, campaign, now):
    for name in ("followup", "followup2"):
        step = STEPS[name]
        if not contact[col(campaign, step.sent_col)]:
            due = is_due(contact[col(campaign, step.prev_col)], now, timedelta(hours=step.delay_hours))
            return name if due else None
    return None


def next_action(contact, now):
    """Return (priority, campaign, email_type, missing_fields) or None.

    Priority: 0=followup2, 1=followup, 2=second campaign initial, 3=first campaign initial.
    """
    states = {c: campaign_state(contact, c) for c in CAMPAIGN_PREFIX}

    for c in CAMPAIGN_PREFIX:
        if states[c] == "in_progress":
            step = next_followup(contact, c, now)
            if not step:
                return None
            priority = 0 if step == "followup2" else 1
            return (priority, c, step, get_missing_fields(contact, c, step))

    cooldown = timedelta(days=config.CAMPAIGN_COOLDOWN_DAYS)
    for done, nxt in (("campaign1", "campaign2"), ("campaign2", "campaign1")):
        if states[done] == "completed" and states[nxt] == "not_started":
            if not is_due(contact[col(done, "FollowUp2Sent")], now, cooldown):
                return None
            missing = get_missing_fields(contact, nxt, "initial")
            if nxt == "campaign1" and missing:
                return None
            return (2, nxt, "initial", missing)

    if all(s == "not_started" for s in states.values()):
        if not get_missing_fields(contact, "campaign1", "initial"):
            return (3, "campaign1", "initial", [])
        return (3, "campaign2", "initial", get_missing_fields(contact, "campaign2", "initial"))

    return None


def send_contact_email(server, contact, campaign, email_type, templates, contacts, sent_this_run):
    """Render and send one email, update CSV state, and return the variant (or None on error)."""
    to_email = contact["Email"].strip()
    try:
        variant = pick_subject_variant(to_email)
        subject = personalize(templates[campaign]["subjects"][variant], contact)
        body = personalize(templates[campaign][email_type], contact)
        image = build_image(contact) if campaign == "campaign1" and email_type == "followup" else None
    except (ValueError, OSError) as exc:
        print(f"Skipping {campaign} {email_type} email to {to_email}: {exc}")
        return None

    if sent_this_run > 0:
        time.sleep(random.randint(config.MIN_DELAY_SECONDS, config.MAX_DELAY_SECONDS))

    try:
        step = STEPS[email_type]
        ref_ids = [mid for c in step.ref_cols if (mid := contact[col(campaign, c)])]
        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
        message_id = send_email(
            server,
            to_email,
            subject,
            body,
            reference_ids=ref_ids,
            image=image,
            is_reply=(email_type != "initial"),
        )
        contact[col(campaign, step.sent_col)] = now_iso
        if step.id_col:
            contact[col(campaign, step.id_col)] = message_id
        save_contacts(contacts)
        print(f"Sent {campaign} {step.label} email [{variant}] to {to_email}")
        return variant
    except (smtplib.SMTPException, OSError) as exc:
        print(f"Failed to send {campaign} {email_type} email to {to_email}: {exc}")
        return None


def main():
    templates = load_campaign_templates()
    contacts = load_contacts()
    now = datetime.now(timezone.utc)

    pending = []
    skipped_missing_data = 0
    for row_num, contact in enumerate(contacts, start=2):
        action = next_action(contact, now)
        if action is None:
            continue
        priority, campaign, email_type, missing_fields = action
        if missing_fields:
            skipped_missing_data += 1
            label = contact["Email"].strip() or f"row {row_num}"
            print(
                f"Skipping {campaign} {email_type} email for {label} "
                f"(missing required CSV data: {', '.join(missing_fields)})"
            )
            continue
        pending.append((priority, contact, campaign, email_type))

    pending.sort(key=lambda item: item[0])

    sent_counts = {c: Counter() for c in CAMPAIGN_PREFIX}
    sent_this_run = 0
    errors = 0

    if pending:
        try:
            with connect_smtp() as server:
                for _priority, contact, campaign, email_type in pending:
                    if sent_this_run >= config.MAX_EMAILS_PER_RUN:
                        break
                    variant = send_contact_email(
                        server, contact, campaign, email_type, templates, contacts, sent_this_run
                    )
                    if variant is None:
                        errors += 1
                        continue
                    sent_counts[campaign][email_type] += 1
                    if email_type == "initial":
                        sent_counts[campaign][variant] += 1
                    sent_this_run += 1
        except (smtplib.SMTPException, OSError) as exc:
            errors += 1
            print(f"SMTP connection error: {exc}")

    both_complete = sum(
        1 for c in contacts if all(campaign_state(c, camp) == "completed" for camp in CAMPAIGN_PREFIX)
    )
    print("\n--- Run Summary ---")
    print(f"Sent this run:               {sent_this_run} / {config.MAX_EMAILS_PER_RUN}")
    for c in CAMPAIGN_PREFIX:
        sc = sent_counts[c]
        print(
            f"{c}:                   "
            f"initial={sc['initial']} (A:{sc['A']}, B:{sc['B']}), "
            f"followup1={sc['followup']}, followup2={sc['followup2']}"
        )
    print(f"Skipped (missing data):      {skipped_missing_data}")
    print(f"Both campaigns complete:     {both_complete}")
    print(f"Sending errors:              {errors}")

    if errors > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()