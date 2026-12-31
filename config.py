import json
import os
import re
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

SMTP_SERVER = os.getenv("SMTP_SERVER")
SMTP_PORT = 465
SENDER_NAME = "Julien Newman"

CONTACTS_FILE = BASE_DIR / "contacts.csv"
TEMPLATES_DIR = BASE_DIR / "templates"

MAX_EMAILS_PER_RUN = 2         # campaigns 1-3 share this; campaign 4 gets the same again
MIN_DELAY_SECONDS = 30
MAX_DELAY_SECONDS = 120
FOLLOWUP_DELAY_HOURS = 96      # 4 days
FOLLOWUP2_DELAY_HOURS = 96     # 4 days
CAMPAIGN_COOLDOWN_DAYS = 60    # ~2 months between campaigns
CAMPAIGN4_COOLDOWN_DAYS = 30   # earliest campaign 4 after that contact's campaign 3
CAMPAIGN4_ENABLED = False      # set to True once your list has finished campaign 3
PAGE_CHECK_BUDGET_SECONDS = 420  # most time one run spends on campaign 4 page checks

TIMEZONE = "America/New_York"  # "one email per company per day" uses this calendar
SUBJECT_TEMPLATES = {"A": "subject_a.txt", "B": "subject_b.txt"}

ACCOUNT_VAR = re.compile(r"^EMAIL_([1-9]\d*)_(ADDRESS|PASSWORD)$")


def load_accounts():
    raw_json = (os.getenv("EMAIL_SECRETS_JSON") or "").strip()
    parsed = json.loads(raw_json) if raw_json else {}
    if not isinstance(parsed, dict):
        raise ValueError("EMAIL_SECRETS_JSON must be a JSON object")
    values = {
        key: value
        for key, value in {**parsed, **os.environ}.items()
        if ACCOUNT_VAR.match(key) and isinstance(value, str)
    }

    numbers = sorted({int(ACCOUNT_VAR.match(key).group(1)) for key in values})
    accounts = []
    for number in numbers:
        prefix = f"EMAIL_{number}"
        address = values.get(f"{prefix}_ADDRESS", "").strip()
        password = values.get(f"{prefix}_PASSWORD", "").strip()
        if bool(address) != bool(password):
            raise ValueError(f"Set both {prefix}_ADDRESS and {prefix}_PASSWORD")
        if address:
            accounts.append({"number": number, "address": address, "password": password})
    if not accounts:
        raise ValueError("Configure at least one EMAIL_N_ADDRESS/EMAIL_N_PASSWORD pair")
    return accounts
