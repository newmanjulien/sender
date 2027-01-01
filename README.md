# Sender

Sends a sequence of email campaigns to the people in `contacts.csv`.

cron-job.org triggers the GitHub workflow. Each run sends what is due, then commits `contacts.csv` back with what was sent.

## Campaigns

| Campaign                   | Emails | Needs (besides `FirstName`, `Email`)               |
| -------------------------- | ------ | -------------------------------------------------- |
| 1. Speaker invite          | 2      |                                                    |
| 2. Updated contract        | 3      | `Company`, `ContractType`, `Link`                  |
| 3. Without lawyers         | 3      | `Link`                                             |
| 4. They updated a contract | 2      | `Company`, `ContractType`, `Link`, `ContractPages` |

## Rules

- Follow-ups go 4 days apart. There are at least 60 days between campaigns.
- Due follow-ups are sent first, then the earliest campaign. Ties go in file order, so **put new contacts at the top**.
- One email per company per day (New York time). Contacts are the same company if they share a `Link`, a page in `ContractPages`, or a non-public email domain.
- `MAX_EMAILS_PER_RUN` caps campaigns 1 to 3 together. Campaign 4 gets the same number on top.

## Campaign 4

It is off until you set `CAMPAIGN4_ENABLED = True` in `config.py`. Do that once your list has finished campaign 3. Each run summary says how many contacts are left.

It then sends when a page in `ContractPages` is dated within the last 30 days, at least 30 days after that contact finished campaign 3. Contacts with no pages stop after campaign 3.

## Contacts

- You fill in `FirstName`, `Email`, `Company`, `ContractType`, `Link` and `ContractPages`. Separate several pages with spaces.
- Put anything (e.g. `yes` or a date) in `Replied` to stop all future follow-ups and campaigns for that contact while keeping their row and history.
- The other columns are filled in by the sender. Don't clear them, or emails will be sent again.
- Don't edit `contacts.csv` while a run is going, or the run may fail to save what it sent.

## Files

| File              | What it does                            |
| ----------------- | --------------------------------------- |
| `main.py`         | Sends the emails and prints the summary |
| `campaigns.py`    | Campaign definitions and CSV columns    |
| `schedule.py`     | Who gets what next                      |
| `update_check.py` | Finds the date on a contract page       |
| `email_sender.py` | Builds and sends each email             |
| `config.py`       | Settings                                |
| `templates/`      | Subjects and bodies                     |

## Running it yourself

Install with `pip install -r requirements.txt` and `python -m playwright install chromium`.

- Test contract pages: `python update_check.py URL1 URL2`
- `python main.py` sends real emails. It needs a `.env` file based on `.env.example`.
