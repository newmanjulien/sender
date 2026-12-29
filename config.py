import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

EMAIL_ADDRESS = os.environ["EMAIL_ADDRESS"]
EMAIL_PASSWORD = os.environ["EMAIL_PASSWORD"]
SMTP_SERVER = os.environ["SMTP_SERVER"]
SMTP_PORT = 465
SENDER_NAME = "Julien Newman"

CONTACTS_FILE = BASE_DIR / "contacts.csv"
TEMPLATES_DIR = BASE_DIR / "templates"

MAX_EMAILS_PER_RUN = 1         # campaigns 1-3 share this; campaign 4 gets the same again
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
