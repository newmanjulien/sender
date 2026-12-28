"""Find when a contract page was last updated.

Run by hand to test pages:  python update_check.py URL [URL ...]
"""
import re
import sys
import urllib.request
from datetime import date
from html.parser import HTMLParser

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

RECENT_DAYS = 30

SKIP_TAGS = {"script", "style", "noscript", "template", "nav", "aside", "footer"}

MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
DAY = r"\d{1,2}(?:st|nd|rd|th)?"
DATE_RE = re.compile(
    r"\b(?P<label>updated|modified|revised|last\s+update|last\s+revision|revision\s+date|"
    r"effective(?:\s+(?:date|as\s+of|on))?)"
    r"(?:\s+on)?\s*[:\-–—]?\s*"
    r"(?P<date>\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}|"
    rf"\b{MONTH}\s+{DAY},?\s+\d{{4}}|"
    rf"{DAY}\s+(?:of\s+)?{MONTH},?\s+\d{{4}})",
    re.I,
)
MONTH_NUMBERS = {m: i for i, m in enumerate(
    "jan feb mar apr may jun jul aug sep oct nov dec".split(), start=1)}


class _TextExtractor(HTMLParser):
    """Collect visible text, leaving out menus, sidebars and footers."""

    def __init__(self):
        super().__init__()
        self.skipping = 0
        self.in_main = 0
        self.all_text = []
        self.main_text = []

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self.skipping += 1
        elif tag == "main":
            self.in_main += 1

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS:
            self.skipping = max(0, self.skipping - 1)
        elif tag == "main":
            self.in_main = max(0, self.in_main - 1)

    def handle_data(self, data):
        if not self.skipping:
            self.all_text.append(data)
            if self.in_main:
                self.main_text.append(data)


def page_text(page):
    parser = _TextExtractor()
    parser.feed(page)
    parser.close()
    main = " ".join(parser.main_text)
    text = main if main.strip() else " ".join(parser.all_text)
    return text.replace("\u200b", "").replace("\u200d", "")


def parse(raw):
    """Return a date, or None if it is invalid or ambiguous."""
    s = raw.lower().replace(",", " ").replace(".", " ")
    try:
        if "-" in s:
            return date.fromisoformat(s)
        if "/" in s:
            first, second, year = (int(part) for part in s.split("/"))
            if first != second and first <= 12 and second <= 12:
                return None  # 05/12/2026 could be May or December
            month, day = (second, first) if first > 12 else (first, second)
            return date(year, month, day)
        words = [w for w in s.split() if w != "of"]
        first, second, year = words
        month, day = (first, second) if first[0].isalpha() else (second, first)
        return date(int(year), MONTH_NUMBERS[month[:3]], int(re.sub(r"\D", "", day)))
    except (ValueError, KeyError):
        return None


def last_updated(page):
    """Return the first labelled date in the page text.

    "Updated", "modified" and "revised" win over "effective". Future dates are
    ignored. An ambiguous date gives None rather than falling through to another.
    """
    matches = list(DATE_RE.finditer(page_text(page)))
    matches.sort(key=lambda m: m["label"].lower().startswith("effective"))
    for match in matches:
        found = parse(match["date"])
        if found is None:
            return None
        if found <= date.today():
            return found
    return None


def is_recent(found):
    return (date.today() - found).days <= RECENT_DAYS


def fetch_simple(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=25) as resp:
        return resp.read().decode("utf-8", errors="replace")


def fetch_browser(url):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(user_agent=UA)
            response = page.goto(url, wait_until="networkidle", timeout=30000)
            if response and not response.ok:
                raise RuntimeError(f"HTTP {response.status}")
            return page.content()
        finally:
            browser.close()


def check(url):
    """Return (date, None) or (None, reason). Never raises."""
    if not url.lower().startswith(("http://", "https://")):
        url = f"https://{url}"
    error = "no clear date found"
    for fetch in (fetch_simple, fetch_browser):
        try:
            found = last_updated(fetch(url))
            if found:
                return found, None
        except Exception as exc:
            error = str(exc).split("\n")[0]
    return None, error


def main():
    exit_code = 0
    for url in sys.argv[1:]:
        found, error = check(url)
        if not found:
            print(f"[UNKNOWN] {url}: {error}")
            exit_code = 1
        else:
            print(f"[{'RECENT' if is_recent(found) else 'OLDER'}] {url}: {found}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())