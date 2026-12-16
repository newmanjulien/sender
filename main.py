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
    "ImageAlt",
    "InitialSent",
    "FollowUpSent",
    "FollowUp2Sent",
    "InitialMessageID",
    "FollowUpMessageID",
]

REQUIRED_FIELDS = (
    "FirstName",
    "Email",
    "Company",
    "ContractType",
    "Link",
)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PLACEHOLDER_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
SEND_PRIORITY = {"followup2": 0, "followup": 1, "initial": 2}


def get_missing_fields(contact, email_type):
    missing = []
    for field in REQUIRED_FIELDS:
        value = contact.get(field, "").strip()
        if not value:
            missing.append(field)
        elif field == "Email" and not EMAIL_RE.match(value):
            missing.append("Email (invalid)")

    if email_type == "followup":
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
    alt_template = contact.get("ImageAlt", "").strip() or config.DEFAULT_IMAGE_ALT
    return {
        "bytes": data,
        "display_width": min(config.IMAGE_DISPLAY_WIDTH_PX, max(1, width // 2)),
        "alt": personalize(alt_template, contact),
        "link": contact["Link"].strip(),
    }


def load_template(filename):
    return (config.TEMPLATES_DIR / filename).read_text(encoding="utf-8")


def load_subject_templates():
    templates = {}
    for variant, filename in config.SUBJECT_TEMPLATES.items():
        text = load_template(filename).strip()
        if not text:
            raise ValueError(f"Subject template {filename} is empty")
        templates[variant] = text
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


def is_followup_due(sent_at_str, now, delay_hours):
    sent_at = datetime.fromisoformat(sent_at_str)
    return now - sent_at >= timedelta(hours=delay_hours)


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
    subject_templates = load_subject_templates()
    initial_body_template = load_template("initial_body.txt")
    followup_body_template = load_template("followup_body.txt")
    followup2_body_template = load_template("followup2_body.txt")

    contacts = load_contacts()
    now = datetime.now(timezone.utc)

    pending = []
    skipped_missing_data = 0
    for row_num, contact in enumerate(contacts, start=2):
        email_type = None
        if not contact["InitialSent"]:
            email_type = "initial"
        elif not contact["FollowUpSent"]:
            if is_followup_due(contact["InitialSent"], now, config.FOLLOWUP_DELAY_HOURS):
                email_type = "followup"
        elif not contact["FollowUp2Sent"]:
            if is_followup_due(contact["FollowUpSent"], now, config.FOLLOWUP2_DELAY_HOURS):
                email_type = "followup2"

        if email_type is None:
            continue

        missing_fields = get_missing_fields(contact, email_type)
        if missing_fields:
            skipped_missing_data += 1
            label = contact["Email"].strip() or f"row {row_num}"
            print(
                f"Skipping {email_type} email for {label} "
                f"(missing required CSV data: {', '.join(missing_fields)})"
            )
            continue

        pending.append((contact, email_type))

    pending.sort(key=lambda item: SEND_PRIORITY[item[1]])

    initial_sent_count = 0
    initial_sent_by_variant = {v: 0 for v in config.SUBJECT_TEMPLATES}
    followup_sent_count = 0
    followup2_sent_count = 0
    errors = 0

    if pending:
        try:
            with connect_smtp() as server:
                for contact, email_type in pending:
                    sent_this_run = (
                        initial_sent_count + followup_sent_count + followup2_sent_count
                    )
                    if sent_this_run >= config.MAX_EMAILS_PER_RUN:
                        break

                    to_email = contact["Email"].strip()
                    body_template = {
                        "initial": initial_body_template,
                        "followup": followup_body_template,
                        "followup2": followup2_body_template,
                    }[email_type]
                    try:
                        variant = pick_subject_variant(to_email)
                        subject = personalize(subject_templates[variant], contact)
                        body = personalize(body_template, contact)
                        image = build_image(contact) if email_type == "followup" else None
                    except (ValueError, OSError) as exc:
                        errors += 1
                        print(f"Skipping {email_type} email to {to_email}: {exc}")
                        continue

                    if sent_this_run > 0:
                        time.sleep(
                            random.randint(
                                config.MIN_DELAY_SECONDS, config.MAX_DELAY_SECONDS
                            )
                        )

                    try:
                        if email_type == "initial":
                            message_id = send_initial_email(server, to_email, subject, body)
                            contact["InitialSent"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                            contact["InitialMessageID"] = message_id
                            save_contacts(contacts)
                            initial_sent_count += 1
                            initial_sent_by_variant[variant] += 1
                            print(f"Sent initial email [{variant}] to {to_email}")
                        elif email_type == "followup":
                            reference_ids = [
                                mid for mid in (contact["InitialMessageID"],) if mid
                            ]
                            message_id = send_followup_email(
                                server,
                                to_email,
                                subject,
                                body,
                                reference_ids,
                                image,
                            )
                            contact["FollowUpSent"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                            contact["FollowUpMessageID"] = message_id
                            save_contacts(contacts)
                            followup_sent_count += 1
                            print(f"Sent follow-up 1 email [{variant}] to {to_email}")
                        else:
                            reference_ids = [
                                mid
                                for mid in (
                                    contact["InitialMessageID"],
                                    contact["FollowUpMessageID"],
                                )
                                if mid
                            ]
                            send_followup_email(
                                server,
                                to_email,
                                subject,
                                body,
                                reference_ids,
                            )
                            contact["FollowUp2Sent"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                            save_contacts(contacts)
                            followup2_sent_count += 1
                            print(f"Sent follow-up 2 email [{variant}] to {to_email}")
                    except (smtplib.SMTPException, OSError) as exc:
                        errors += 1
                        print(f"Failed to send {email_type} email to {to_email}: {exc}")
        except (smtplib.SMTPException, OSError) as exc:
            errors += 1
            print(f"SMTP connection error: {exc}")

    waiting_for_followup = sum(
        1 for c in contacts if c["InitialSent"] and not c["FollowUpSent"]
    )
    waiting_for_followup2 = sum(
        1 for c in contacts if c["FollowUpSent"] and not c["FollowUp2Sent"]
    )
    sequence_complete = sum(
        1
        for c in contacts
        if c["InitialSent"] and c["FollowUpSent"] and c["FollowUp2Sent"]
    )

    print("\n--- Run Summary ---")
    print(f"Initial emails sent:         {initial_sent_count} (A: {initial_sent_by_variant['A']}, B: {initial_sent_by_variant['B']})")
    print(f"Follow-up 1 emails sent:     {followup_sent_count}")
    print(f"Follow-up 2 emails sent:     {followup2_sent_count}")
    print(f"Skipped (missing data):      {skipped_missing_data}")
    print(f"Waiting for follow-up 1:     {waiting_for_followup}")
    print(f"Waiting for follow-up 2:     {waiting_for_followup2}")
    print(f"Email sequence complete:     {sequence_complete}")
    print(f"Sending errors:              {errors}")

    if errors > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()