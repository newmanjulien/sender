import csv
import hashlib
import random
import re
import smtplib
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import config
from email_sender import connect_smtp, send_followup_email, send_initial_email
from image_utils import optimize_image

FIELDNAMES = [
    "FirstName",
    "Email",
    "Company",
    "ContractType",
    "Link",
    "Image",
    "InitialSent",
    "FollowUpSent",
    "FollowUp2Sent",
    "InitialMessageID",
    "FollowUpMessageID",
    "C2_InitialSent",
    "C2_FollowUpSent",
    "C2_FollowUp2Sent",
    "C2_InitialMessageID",
    "C2_FollowUpMessageID",
]

CAMPAIGNS = ("campaign1", "campaign2")
CAMPAIGN_PREFIX = {"campaign1": "", "campaign2": "C2_"}
REQUIRED_FIELDS = {
    "campaign1": ("FirstName", "Email", "Company", "ContractType", "Link"),
    "campaign2": ("FirstName", "Email"),
}

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PLACEHOLDER_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
SEND_PRIORITY = {
    "followup2": 0,
    "followup": 1,
    "second_initial": 2,
    "first_initial": 3,
}


def col(campaign, name):
    return f"{CAMPAIGN_PREFIX[campaign]}{name}"


def get_missing_fields(contact, campaign, email_type):
    missing = []
    for field in REQUIRED_FIELDS[campaign]:
        value = contact.get(field, "").strip()
        if not value:
            missing.append(field)
        elif field == "Email" and not EMAIL_RE.match(value):
            missing.append("Email (invalid)")

    if campaign == "campaign1" and email_type in ("initial", "followup"):
        image_name = contact.get("Image", "").strip()
        if not image_name:
            missing.append("Image")
        elif Path(image_name).name != image_name:
            missing.append("Image (use a filename only, not a path)")
        elif not (config.IMAGES_DIR / image_name).is_file():
            missing.append(f"Image (file not found: images/{image_name})")
    return missing


def build_image(contact):
    """Load, compress, and describe the contact's inline image (follow-up 1)."""
    path = config.IMAGES_DIR / contact["Image"].strip()
    data, width, _height = optimize_image(path)
    return {
        "bytes": data,
        "display_width": min(config.IMAGE_DISPLAY_WIDTH_PX, max(1, width // 2)),
        "alt": personalize(config.IMAGE_ALT, contact),
        "link": contact["Link"].strip(),
    }


def load_template(campaign, filename):
    return (config.TEMPLATES_DIR / campaign / filename).read_text(encoding="utf-8")


def load_campaign_templates():
    templates = {}
    for campaign in CAMPAIGNS:
        subjects = {}
        for variant, filename in config.SUBJECT_TEMPLATES.items():
            text = load_template(campaign, filename).strip()
            if not text:
                raise ValueError(f"Subject template {campaign}/{filename} is empty")
            subjects[variant] = text
        templates[campaign] = {
            "subjects": subjects,
            "initial": load_template(campaign, "initial_body.txt"),
            "followup": load_template(campaign, "followup_body.txt"),
            "followup2": load_template(campaign, "followup2_body.txt"),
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
    if not contact[col(campaign, "FollowUpSent")]:
        if is_due(
            contact[col(campaign, "InitialSent")],
            now,
            timedelta(hours=config.FOLLOWUP_DELAY_HOURS),
        ):
            return "followup"
    elif not contact[col(campaign, "FollowUp2Sent")]:
        if is_due(
            contact[col(campaign, "FollowUpSent")],
            now,
            timedelta(hours=config.FOLLOWUP2_DELAY_HOURS),
        ):
            return "followup2"
    return None


def next_action(contact, now):
    """Return (campaign, email_type, priority_key, missing_fields) or None."""
    c1 = campaign_state(contact, "campaign1")
    c2 = campaign_state(contact, "campaign2")

    if c1 == "in_progress":
        step = next_followup(contact, "campaign1", now)
        if step:
            return ("campaign1", step, step, get_missing_fields(contact, "campaign1", step))
        return None
    if c2 == "in_progress":
        step = next_followup(contact, "campaign2", now)
        if step:
            return ("campaign2", step, step, get_missing_fields(contact, "campaign2", step))
        return None

    cooldown = timedelta(days=config.CAMPAIGN_COOLDOWN_DAYS)
    if c1 == "completed" and c2 == "not_started":
        if is_due(contact[col("campaign1", "FollowUp2Sent")], now, cooldown):
            return (
                "campaign2",
                "initial",
                "second_initial",
                get_missing_fields(contact, "campaign2", "initial"),
            )
        return None
    if c2 == "completed" and c1 == "not_started":
        if is_due(contact[col("campaign2", "FollowUp2Sent")], now, cooldown) and not get_missing_fields(
            contact, "campaign1", "initial"
        ):
            return ("campaign1", "initial", "second_initial", [])
        return None

    if c1 == "not_started" and c2 == "not_started":
        if not get_missing_fields(contact, "campaign1", "initial"):
            return ("campaign1", "initial", "first_initial", [])
        return (
            "campaign2",
            "initial",
            "first_initial",
            get_missing_fields(contact, "campaign2", "initial"),
        )

    return None


def validate_config():
    missing = [
        name
        for name, value in (
            ("EMAIL_ADDRESS", config.EMAIL_ADDRESS),
            ("EMAIL_PASSWORD", config.EMAIL_PASSWORD),
            ("SMTP_SERVER", config.SMTP_SERVER),
        )
        if not value
    ]
    if missing:
        print(f"Missing required environment variables: {', '.join(missing)}")
        sys.exit(1)


def main():
    validate_config()
    templates = load_campaign_templates()
    contacts = load_contacts()
    now = datetime.now(timezone.utc)

    pending = []
    skipped_missing_data = 0
    for row_num, contact in enumerate(contacts, start=2):
        action = next_action(contact, now)
        if action is None:
            continue

        campaign, email_type, priority_key, missing_fields = action
        if missing_fields:
            skipped_missing_data += 1
            label = contact["Email"].strip() or f"row {row_num}"
            print(
                f"Skipping {campaign} {email_type} email for {label} "
                f"(missing required CSV data: {', '.join(missing_fields)})"
            )
            continue

        pending.append((contact, campaign, email_type, priority_key))

    pending.sort(key=lambda item: SEND_PRIORITY[item[3]])

    sent_counts = {
        c: {"initial": 0, "A": 0, "B": 0, "followup": 0, "followup2": 0}
        for c in CAMPAIGNS
    }
    sent_this_run = 0
    errors = 0

    if pending:
        try:
            with connect_smtp() as server:
                for contact, campaign, email_type, _priority_key in pending:
                    if sent_this_run >= config.MAX_EMAILS_PER_RUN:
                        break

                    to_email = contact["Email"].strip()
                    try:
                        variant = pick_subject_variant(to_email)
                        subject = personalize(
                            templates[campaign]["subjects"][variant], contact
                        )
                        body = personalize(templates[campaign][email_type], contact)
                        image = (
                            build_image(contact)
                            if campaign == "campaign1" and email_type == "followup"
                            else None
                        )
                    except (ValueError, OSError) as exc:
                        errors += 1
                        print(f"Skipping {campaign} {email_type} email to {to_email}: {exc}")
                        continue

                    if sent_this_run > 0:
                        time.sleep(
                            random.randint(
                                config.MIN_DELAY_SECONDS, config.MAX_DELAY_SECONDS
                            )
                        )

                    try:
                        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
                        if email_type == "initial":
                            message_id = send_initial_email(server, to_email, subject, body)
                            contact[col(campaign, "InitialSent")] = now_iso
                            contact[col(campaign, "InitialMessageID")] = message_id
                            save_contacts(contacts)
                            sent_counts[campaign]["initial"] += 1
                            sent_counts[campaign][variant] += 1
                            sent_this_run += 1
                            print(f"Sent {campaign} initial email [{variant}] to {to_email}")
                        elif email_type == "followup":
                            ref_ids = [
                                mid for mid in (contact[col(campaign, "InitialMessageID")],) if mid
                            ]
                            message_id = send_followup_email(
                                server, to_email, subject, body, ref_ids, image
                            )
                            contact[col(campaign, "FollowUpSent")] = now_iso
                            contact[col(campaign, "FollowUpMessageID")] = message_id
                            save_contacts(contacts)
                            sent_counts[campaign]["followup"] += 1
                            sent_this_run += 1
                            print(f"Sent {campaign} follow-up 1 email [{variant}] to {to_email}")
                        else:
                            ref_ids = [
                                mid
                                for mid in (
                                    contact[col(campaign, "InitialMessageID")],
                                    contact[col(campaign, "FollowUpMessageID")],
                                )
                                if mid
                            ]
                            send_followup_email(server, to_email, subject, body, ref_ids)
                            contact[col(campaign, "FollowUp2Sent")] = now_iso
                            save_contacts(contacts)
                            sent_counts[campaign]["followup2"] += 1
                            sent_this_run += 1
                            print(f"Sent {campaign} follow-up 2 email [{variant}] to {to_email}")
                    except (smtplib.SMTPException, OSError) as exc:
                        errors += 1
                        print(f"Failed to send {campaign} {email_type} email to {to_email}: {exc}")
        except (smtplib.SMTPException, OSError) as exc:
            errors += 1
            print(f"SMTP connection error: {exc}")

    both_complete = sum(
        1
        for c in contacts
        if campaign_state(c, "campaign1") == "completed"
        and campaign_state(c, "campaign2") == "completed"
    )

    print("\n--- Run Summary ---")
    print(f"Sent this run:               {sent_this_run} / {config.MAX_EMAILS_PER_RUN}")
    for c in CAMPAIGNS:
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