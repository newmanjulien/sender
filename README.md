# Email Follow-Up Tool

A minimal Python script for sending personalized plain-text initial emails and two threaded follow-up emails via Namecheap Private Email.

## Setup

### 1. Create a virtual environment and install dependencies

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure Namecheap Private Email credentials

Copy `.env.example` to `.env`:

```bash
cp .env.example .env
```

Edit `.env` with your Namecheap Private Email credentials:

```env
EMAIL_ADDRESS=you@yourdomain.com
EMAIL_PASSWORD=your_email_password
SMTP_SERVER=mail.privateemail.com
```

The script connects over SSL on port `465`.

### 3. Edit `contacts.csv`

`contacts.csv` uses these columns:

```csv
FirstName,Email,InitialSent,FollowUpSent,FollowUp2Sent,InitialMessageID,FollowUpMessageID
```

- For new contacts, fill in `FirstName` and `Email`, and leave the remaining columns empty.
- Do not modify the sent timestamps or message IDs after emails are sent — the script updates these automatically after each successful send.
- Remove a contact's row manually when they reply or should no longer receive emails.

### 4. Edit email templates

Edit the plain-text files inside `templates/`:

- `templates/subject.txt` — Subject line for the thread (sent as-is for the initial email, and with a single `Re:` prefix for both follow-ups).
- `templates/initial_body.txt` — Body for the initial email.
- `templates/followup_body.txt` — Body for the 1st follow-up email.
- `templates/followup2_body.txt` — Body for the 2nd follow-up email.

Use `{{ FirstName }}` anywhere you want the contact's first name inserted.

## Running (Day-to-Day Usage)

After the initial setup above, each time you want to send emails:

1. Open a terminal and navigate to this project folder.
2. Update `contacts.csv` (add any new contacts, and remove anyone who has replied).
3. Activate the virtual environment and run the script:

```bash
source .venv/bin/activate
python main.py
```

*(On Windows PowerShell, activate with `.venv\Scripts\Activate.ps1` instead of `source .venv/bin/activate`.)*

When you're finished, you can exit the virtual environment with:

```bash
deactivate
```

Each run:
- Sends up to 10 emails total (prioritizing due follow-ups ahead of new initial emails), waiting a random 15–45 seconds between sends.
- Sends Follow-Up 1 once at least 7 full days (168 hours) have elapsed since `InitialSent`, threaded to the original email via `In-Reply-To`, `References`, and a `Re:` subject.
- Sends Follow-Up 2 once at least 7 full days (168 hours) have elapsed since `FollowUpSent`, chained onto the same thread via `In-Reply-To` (`FollowUpMessageID`) and `References` (`InitialMessageID FollowUpMessageID`).
- Updates `contacts.csv` immediately after each successful send and prints a summary at the end.

## Automated Scheduled Runs (GitHub Actions)

The workflow in `.github/workflows/send-emails.yml` runs `python main.py` automatically on a schedule and commits the updated `contacts.csv` back to `main`.

### One-Time Setup on GitHub

1. In your private GitHub repository, go to **Settings → Secrets and variables → Actions → New repository secret** and add:
   - `EMAIL_ADDRESS`
   - `EMAIL_PASSWORD`
   - `SMTP_SERVER`
2. Go to the **Actions** tab, select **Send Scheduled Emails**, and click **Run workflow** to test a manual run.

### Managing Contacts & Schedule

- **Add/remove contacts:** Edit `contacts.csv` directly on GitHub.com (or locally and `git push`). Avoid editing `contacts.csv` while a workflow run is actively in progress.
- **Change schedule:** Edit the `cron` line in `.github/workflows/send-emails.yml` (times are in UTC; default is `15 14 * * 1-5`, i.e., weekdays at 9:15 AM EST / 10:15 AM EDT).
- **Note:** GitHub automatically pauses scheduled workflows if a repository has no commits for 60 consecutive days; clicking **Enable workflow** in the Actions tab resumes it.
