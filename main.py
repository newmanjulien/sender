"""Load contacts, send what is due and print a summary."""
import csv
import hashlib
import random
import re
import smtplib
import sys
import time
from collections import Counter
from datetime import datetime, timezone

import config
import update_check
from campaigns import CAMPAIGNS, FIELDNAMES, STEPS, col
from email_sender import connect_smtp, send_email
from schedule import campaign_state, company_keys, keys_emailed_today, next_action


PLACEHOLDER_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")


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
    # "utf-8-sig" also reads files that Excel saves with a byte order mark.
    with open(config.CONTACTS_FILE, mode="r", encoding="utf-8-sig", newline="") as f:
        blank = dict.fromkeys(FIELDNAMES, "")
        return [
            blank | {key: value or "" for key, value in row.items() if key}
            for row in csv.DictReader(f)
        ]


def save_contacts(contacts):
    temp_file = config.CONTACTS_FILE.with_suffix(".csv.tmp")
    with open(temp_file, mode="w", encoding="utf-8", newline="") as f:
        # Columns you added yourself are written back too.
        writer = csv.DictWriter(f, fieldnames=list(contacts[0]) if contacts else FIELDNAMES)
        writer.writeheader()
        writer.writerows(contacts)
    temp_file.replace(config.CONTACTS_FILE)


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def update_finder(unreadable):
    """Return a function that says whether a contact's contract was just updated.

    Each page is fetched once per run. After PAGE_CHECK_BUDGET_SECONDS of
    fetching, no new pages are fetched.
    """
    results = {}
    spent = 0.0

    def has_update(contact):
        nonlocal spent
        for url in contact["ContractPages"].split():
            if url not in results:
                if spent >= config.PAGE_CHECK_BUDGET_SECONDS:
                    continue
                started = time.monotonic()
                results[url] = update_check.check(url)
                spent += time.monotonic() - started
            found, error = results[url]
            if not found:
                unreadable[url] = error
            elif update_check.is_recent(found):
                print(f"Update found for {contact['Email'].strip()}: {url} ({found})")
                return True
        return False

    return has_update


def pick_account(contact, accounts):
    """Reuse the contact's pinned sender account, or pick randomly for a new contact."""
    saved = contact["Sender"].strip().lower()
    if saved:
        if found := next((a for a in accounts if a["address"].lower() == saved), None):
            return found
        print(
            f"Warning: saved sender {saved} not configured; "
            f"picking another account for {contact['Email'].strip()}"
        )
    return random.choice(accounts)


def send_contact_email(contact, campaign, email_type, templates, contacts, accounts, sent_this_run):
    """Render and send one email, update CSV state, and return the variant (or None on error)."""
    to_email = contact["Email"].strip()
    try:
        variant = pick_subject_variant(to_email)
        subject = personalize(templates[campaign]["subjects"][variant], contact)
        body = personalize(templates[campaign][email_type], contact)
    except (ValueError, OSError) as exc:
        print(f"Skipping {campaign} {email_type} email to {to_email}: {exc}")
        return None

    if sent_this_run > 0:
        time.sleep(random.randint(config.MIN_DELAY_SECONDS, config.MAX_DELAY_SECONDS))

    account = pick_account(contact, accounts)

    # A failed connection or login is raised to the caller, which stops the batch.
    server = connect_smtp(account)
    try:
        step = STEPS[email_type]
        ref_ids = [mid for c in step.ref_cols if (mid := contact[col(campaign, c)])]
        sent_at = now_iso()
        message_id = send_email(
            server,
            account,
            to_email,
            subject,
            body,
            reference_ids=ref_ids,
            is_reply=(email_type != "initial"),
        )
        contact["Sender"] = account["address"]
        contact[col(campaign, step.sent_col)] = sent_at
        if step.id_col and email_type != CAMPAIGNS[campaign].steps[-1]:
            contact[col(campaign, step.id_col)] = message_id
        save_contacts(contacts)
        print(f"Sent {campaign} {step.label} email [{variant}] to {to_email} from {account['address']}")
        return variant
    except (smtplib.SMTPException, OSError) as exc:
        print(f"Failed to send {campaign} {email_type} email to {to_email}: {exc}")
        return None
    finally:
        server.close()


def send_batch(batch, templates, contacts, accounts, sent_counts, sent_before, taken, is_ready=None):
    """Send up to MAX_EMAILS_PER_RUN emails from `batch`. Return (sent, errors, held).

    `taken` holds the companies already emailed today and is updated in place.
    `is_ready` is an optional last check on each contact before sending.
    """
    sent = errors = held = 0
    try:
        for _priority, contact, campaign, email_type in batch:
            if sent >= config.MAX_EMAILS_PER_RUN:
                break
            keys = company_keys(contact)
            if keys & taken:
                held += 1
                continue
            if is_ready and not is_ready(contact):
                continue
            variant = send_contact_email(
                contact, campaign, email_type, templates, contacts, accounts, sent_before + sent
            )
            if variant is None:
                errors += 1
                continue
            sent_counts[campaign][email_type] += 1
            if email_type == "initial":
                sent_counts[campaign][variant] += 1
            sent += 1
            taken |= keys
    except (smtplib.SMTPException, OSError) as exc:
        errors += 1
        print(f"SMTP connection error: {exc}")
    return sent, errors, held


def main():
    try:
        accounts = config.load_accounts()
    except ValueError as exc:
        print(f"Config error: {exc}")
        sys.exit(1)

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
    regular = [item for item in pending if not CAMPAIGNS[item[2]].after]
    triggered = [item for item in pending if CAMPAIGNS[item[2]].after]
    sent_counts = {c: Counter() for c in CAMPAIGNS}

    # Campaigns 1-3 go first, so slow page checks can't delay them.
    taken = keys_emailed_today(contacts, now)
    sent_regular, errors, held = send_batch(regular, templates, contacts, accounts, sent_counts, 0, taken)

    # Campaign 4 has its own cap. Contacts are checked in random order,
    # so everyone gets a turn when there isn't time to check them all.
    random.shuffle(triggered)
    unreadable = {}
    sent_triggered, triggered_errors, _ = send_batch(
        triggered, templates, contacts, accounts, sent_counts, sent_regular, taken,
        is_ready=update_finder(unreadable),
    )
    errors += triggered_errors

    replied = sum(1 for c in contacts if c.get("Replied", "").strip())
    all_complete = sum(
        1 for c in contacts if all(campaign_state(c, camp) == "completed" for camp in CAMPAIGNS)
    )
    print("\n--- Run Summary ---")
    print(f"Sent, campaigns 1-3:         {sent_regular} / {config.MAX_EMAILS_PER_RUN}")
    print(f"Sent, campaign 4:            {sent_triggered} / {config.MAX_EMAILS_PER_RUN}")
    for c, cfg in CAMPAIGNS.items():
        sc = sent_counts[c]
        details = [
            f"initial={sc['initial']} (A:{sc['A']}, B:{sc['B']})",
            *(f"{STEPS[s].label}={sc[s]}" for s in cfg.steps[1:]),
        ]
        print(f"{c}:                   {', '.join(details)}")
    print(f"Skipped (missing data):      {skipped_missing_data}")
    print(f"Held (company emailed):      {held}")
    print(f"Stopped (replied):           {replied}")
    print(f"All campaigns complete:      {all_complete}")
    print(f"Sending errors:              {errors}")
    if not config.CAMPAIGN4_ENABLED:
        unfinished = sum(
            1
            for c in contacts
            if not c.get("Replied", "").strip() and campaign_state(c, "campaign3") != "completed"
        )
        print(f"Campaign 4 is off. Contacts yet to finish campaign 3: {unfinished}")
    for url, reason in unreadable.items():
        print(f"Couldn't read page {url}: {reason}")

    if errors > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
