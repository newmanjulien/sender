import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

EMAIL_ADDRESS = os.getenv("EMAIL_ADDRESS")
EMAIL_PASSWORD = os.getenv("EMAIL_PASSWORD")
SMTP_SERVER = os.getenv("SMTP_SERVER")
SMTP_PORT = 465
SENDER_NAME = "Julien Newman"

CONTACTS_FILE = BASE_DIR / "contacts.csv"
TEMPLATES_DIR = BASE_DIR / "templates"
IMAGES_DIR = BASE_DIR / "images"
OPTIMIZED_IMAGES_DIR = IMAGES_DIR / ".optimized"

IMAGE_MAX_WIDTH_PX = 1200      # 2x for retina displays
IMAGE_MIN_WIDTH_PX = 800       # don't shrink below this when compressing
IMAGE_DISPLAY_WIDTH_PX = 600   # rendered width in the email
IMAGE_MAX_BYTES = 150_000
IMAGE_ALT = "Example annotation from {{ Company }}'s {{ ContractType }}"

MAX_EMAILS_PER_RUN = 2         # shared cap across both campaigns
MIN_DELAY_SECONDS = 30
MAX_DELAY_SECONDS = 120
FOLLOWUP_DELAY_HOURS = 96      # 4 days
FOLLOWUP2_DELAY_HOURS = 96     # 4 days
CAMPAIGN_COOLDOWN_DAYS = 60    # ~2 months between campaigns

SUBJECT_TEMPLATES = {"A": "subject_a.txt", "B": "subject_b.txt"}