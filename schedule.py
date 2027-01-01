"""Who gets which email next, and who has to wait."""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import config
from campaigns import CAMPAIGNS, STEPS, col


def get_missing_fields(contact, campaign):
    cfg = CAMPAIGNS[campaign]
    return [f for f in cfg.required_fields if not contact.get(f, "").strip()]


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

    Lower priority sorts first: due follow-ups, then the earliest campaign.
    Contacts with equal priority keep their order in the CSV.
    """
    if contact.get("Replied", "").strip():
        return None

    states = {c: campaign_state(contact, c) for c in CAMPAIGNS}

    for c in CAMPAIGNS:
        if states[c] == "in_progress":
            step = next_followup(contact, c, now)
            if not step:
                return None
            priority = (0, 0 if step == "followup2" else 1)
            return (priority, c, step, get_missing_fields(contact, c))

    completed_times = [
        datetime.fromisoformat(campaign_completed_at(contact, c))
        for c, state in states.items()
        if state == "completed"
    ]

    for number, (c, cfg) in enumerate(CAMPAIGNS.items()):
        if states[c] != "not_started":
            continue
        if cfg.after and (
            not config.CAMPAIGN4_ENABLED
            or states[cfg.after] != "completed"
            or not contact["ContractPages"].strip()
        ):
            continue
        missing = get_missing_fields(contact, c)
        if completed_times and now - max(completed_times) < timedelta(days=cfg.gap_days):
            return None
        return ((1, number), c, "initial", missing)

    return None


def url_key(url):
    """Make different spellings of one address compare as equal."""
    url = re.sub(r"^https?://", "", url.strip().split("#")[0], flags=re.I)
    host, slash, path = url.partition("/")
    return f"{host.lower().removeprefix('www.')}{slash}{path}".rstrip("/")


PUBLIC_EMAIL_DOMAINS = {
    "gmail.com", "googlemail.com", "yahoo.com", "outlook.com",
    "hotmail.com", "icloud.com", "me.com", "aol.com", "proton.me",
    "protonmail.com",
}


def company_keys(contact):
    """Contacts sharing any of these addresses or corporate domain count as the same company."""
    urls = [contact["Link"], *contact["ContractPages"].split()]
    keys = {url_key(url) for url in urls if url.strip()}
    email = contact["Email"].strip().lower()
    if "@" in email:
        domain = email.split("@", 1)[1]
        if domain and domain not in PUBLIC_EMAIL_DOMAINS:
            keys.add(f"domain:{domain}")
    return keys


def local_date(moment):
    return moment.astimezone(ZoneInfo(config.TIMEZONE)).date()


def keys_emailed_today(contacts, now):
    sent_cols = [col(c, STEPS[s].sent_col) for c, cfg in CAMPAIGNS.items() for s in cfg.steps]
    today = local_date(now)
    taken = set()
    for contact in contacts:
        if any(
            contact[name] and local_date(datetime.fromisoformat(contact[name])) == today
            for name in sent_cols
        ):
            taken |= company_keys(contact)
    return taken
