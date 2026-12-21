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

class StepConfig(NamedTuple):
    sent_col: str
    id_col: str | None
    ref_cols: tuple[str, ...]
    prev_col: str | None
    delay_hours: int
    label: str


class CampaignConfig(NamedTuple):
    prefix: str
    steps: tuple[str, ...]
    required_fields: tuple[str, ...]
    has_image: bool = False


STEPS = {
    "initial": StepConfig("InitialSent", "InitialMessageID", (), None, 0, "initial"),
    "followup": StepConfig(
        "FollowUpSent", "FollowUpMessageID", ("InitialMessageID",), "InitialSent", config.FOLLOWUP_DELAY_HOURS, "follow-up 1"
    ),
    "followup2": StepConfig(
        "FollowUp2Sent", None, ("InitialMessageID", "FollowUpMessageID"), "FollowUpSent", config.FOLLOWUP2_DELAY_HOURS, "follow-up 2"
    ),
}
CAMPAIGNS = {
    "campaign1": CampaignConfig("", ("initial",), ("FirstName", "Email")),
    "campaign2": CampaignConfig(
        "C2_",
        ("initial", "followup", "followup2"),
        ("FirstName", "Email", "Company", "ContractType", "Link"),
        has_image=True,
    ),
    "campaign3": CampaignConfig(
        "C3_",
        ("initial", "followup", "followup2"),
        ("FirstName", "Email"),
    ),
}
BASE_FIELDS = ("FirstName", "Email", "Company", "ContractType", "Link", "Image")
FIELDNAMES = [
    *BASE_FIELDS,
    *(
        f"{cfg.prefix}{field}"
        for cfg in CAMPAIGNS.values()
        for field in (
            *(STEPS[s].sent_col for s in cfg.steps),
            *(STEPS[s].id_col for s in cfg.steps[:-1] if STEPS[s].id_col),
        )
    ),
]
PLACEHOLDER_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")


def col(campaign, name):
    return f"{CAMPAIGNS[campaign].prefix}{name}"


def get_missing_fields(contact, campaign, email_type):
    cfg = CAMPAIGNS[campaign]
    missing = [f for f in cfg.required_fields if not contact.get(f, "").strip()]
    if cfg.has_image and email_type in ("initial", "followup"):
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
    for campaign, cfg in CAMPAIGNS.items():
        camp_dir = config.TEMPLATES_DIR / campaign
        subjects = {}
        for variant, filename in config.SUBJECT_TEMPLATES.items():
            text = (camp_dir / filename).read_text(encoding="utf-8").strip()
            if not text:
                raise ValueError(f"Subject template {campaign}/{filename} is empty")
            subjects[variant] = text
        templates[campaign] = {
            "subjects": subjects,
            **{step: (camp_dir / f"{step}_body.txt").read_text(encoding="utf-8") for step in cfg.steps},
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


def campaign_completed_at(contact, campaign):
    last_step = CAMPAIGNS[campaign].steps[-1]
    return contact[col(campaign, STEPS[last_step].sent_col)]


def campaign_state(contact, campaign):
    if campaign_completed_at(contact, campaign):
        return "completed"
    if contact[col(campaign, "InitialSent")]:
        return "in_progress"
    return "not_started"


def next_followup(contact, campaign, now):
    for name in CAMPAIGNS[campaign].steps[1:]:
        step = STEPS[name]
        if not contact[col(campaign, step.sent_col)]:
            due = is_due(contact[col(campaign, step.prev_col)], now, timedelta(hours=step.delay_hours))
            return name if due else None
    return None


def next_action(contact, now):
    """Return (priority, campaign, email_type, missing_fields) or None.

    Priority: 0=followup2, 1=followup, 2=subsequent campaign initial, 3=first campaign initial.
    """
    states = {c: campaign_state(contact, c) for c in CAMPAIGNS}

    for c in CAMPAIGNS:
        if states[c] == "in_progress":
            step = next_followup(contact, c, now)
            if not step:
                return None
            priority = 0 if step == "followup2" else 1
            return (priority, c, step, get_missing_fields(contact, c, step))

    completed_times = [
        datetime.fromisoformat(campaign_completed_at(contact, c))
        for c, state in states.items()
        if state == "completed"
    ]
    if completed_times and now - max(completed_times) < timedelta(days=config.CAMPAIGN_COOLDOWN_DAYS):
        return None

    priority = 2 if completed_times else 3
    for c, cfg in CAMPAIGNS.items():
        if states[c] != "not_started":
            continue
        missing = get_missing_fields(contact, c, "initial")
        if cfg.has_image and missing:
            continue
        return (priority, c, "initial", missing)

    return None


def send_contact_email(server, contact, campaign, email_type, templates, contacts, sent_this_run):
    """Render and send one email, update CSV state, and return the variant (or None on error)."""
    to_email = contact["Email"].strip()
    try:
        variant = pick_subject_variant(to_email)
        subject = personalize(templates[campaign]["subjects"][variant], contact)
        body = personalize(templates[campaign][email_type], contact)
        image = build_image(contact) if CAMPAIGNS[campaign].has_image and email_type == "followup" else None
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
        if step.id_col and email_type != CAMPAIGNS[campaign].steps[-1]:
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

    sent_counts = {c: Counter() for c in CAMPAIGNS}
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

    all_complete = sum(
        1 for c in contacts if all(campaign_state(c, camp) == "completed" for camp in CAMPAIGNS)
    )
    print("\n--- Run Summary ---")
    print(f"Sent this run:               {sent_this_run} / {config.MAX_EMAILS_PER_RUN}")
    for c, cfg in CAMPAIGNS.items():
        sc = sent_counts[c]
        details = [
            f"initial={sc['initial']} (A:{sc['A']}, B:{sc['B']})",
            *(f"{STEPS[s].label}={sc[s]}" for s in cfg.steps[1:]),
        ]
        print(f"{c}:                   {', '.join(details)}")
    print(f"Skipped (missing data):      {skipped_missing_data}")
    print(f"All campaigns complete:      {all_complete}")
    print(f"Sending errors:              {errors}")

    if errors > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()