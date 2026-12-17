#!/usr/bin/env python3
"""The Odyssey IMAX 70mm seat watcher (AMC Lincoln Square). Sends ntfy alerts. Notify-only."""

import asyncio
import datetime as dt
import os
import random
import re
import time
from zoneinfo import ZoneInfo

import requests
from playwright.async_api import async_playwright
from playwright_stealth import Stealth

HERE = os.path.dirname(os.path.abspath(__file__))

# ============================ CONFIG ============================

MOVIE = "The Odyssey"
TITLE_MUST_CONTAIN = "odyssey"          # seat page must mention this (lowercase)

THEATRES = [
    {"short": "NYC", "name": "AMC Lincoln Square 13",
     "url": ("https://www.amctheatres.com/movie-theatres/new-york-city/"
             "amc-lincoln-square-13/showtimes?date={date}"),
     "tz": "America/New_York", "topic": "odyssey_nyc_all",
     "skip_rows": {"A", "B", "C", "D"}},
]

START_DATE = None                    # None = today
END_DATE = "2027-01-31"

CONCURRENCY = 4                      # browser tabs at once
POLL_SECONDS = 45                    # pause between sweeps
REDISCOVER_SECONDS = 600             # re-scan which shows exist
ALERT_COOLDOWN_SECONDS = 120         # same seat won't re-alert inside this
PHANTOM_AFTER_SECONDS = 120          # seat open this long non-stop = phantom, muted
PHANTOM_RECHECK_SECONDS = 1800       # muted seat gets one more alert after this
MAX_OPEN_TO_ALERT = 0                # skip shows with more open seats; 0 = no cap
LOTS_OF_SEATS_OVER = 15              # above this, alert says "Lots of seats" instead of a list
WANTED_TYPES = {"CanReserve"}        # ignores wheelchair / companion seats

QUEUE_MIN_PAGE_SIZE = 120000         # real pages are far bigger than the queue page
QUEUE_RETRY_SECONDS = 30
QUEUE_MAX_WAIT_SECONDS = 3600

HEADFUL = False

# ================================================================

DISCOVERY_TAG = "70mm"
VERIFY_TAG = "imax70mm"

SEAT_RE = re.compile(
    r'\{"available":(true|false),"column":(\d+),"row":(\d+),'
    r'"name":"([^"]*)","type":"([^"]*)","seatTier":"([^"]*)",'
    r'"shouldDisplay":(true|false)\}')
SHOWTIME_ID_RE = re.compile(r'(?:/showtimes/|"showtimeId":)(\d+)')
WHEN_RE = re.compile(
    r'"(?:when|showDateTimeUtc)":"(20\d\d-\d\d-\d\dT\d\d:\d\d:\d\d)')


def load_token():
    raw = os.environ.get("NTFY_TOKEN", "")
    if not re.search(r"tk_[A-Za-z0-9]+", raw):
        try:
            with open(os.path.join(HERE, "ntfy_token.txt"), errors="ignore") as f:
                raw = f.read()
        except OSError:
            raw = ""
    m = re.search(r"tk_[A-Za-z0-9]+", raw)
    return m.group(0) if m else ""


NTFY_TOKEN = load_token()


def date_range():
    start = dt.date.fromisoformat(START_DATE) if START_DATE else dt.date.today()
    end = dt.date.fromisoformat(END_DATE)
    return [(start + dt.timedelta(days=i)).isoformat()
            for i in range((end - start).days + 1)]


def show_label(html, date_str, tz):
    day = dt.date.fromisoformat(date_str).strftime("%a, %b %d").replace(" 0", " ")
    m = WHEN_RE.search(html)
    if not m:
        return day
    utc = dt.datetime.fromisoformat(m.group(1)).replace(tzinfo=dt.timezone.utc)
    t = utc.astimezone(ZoneInfo(tz)).strftime("%I:%M %p %Z").lstrip("0")
    return f"{day} - {t}"


def parse_seats(html, skip_rows):
    open_seats, other = [], []
    for m in SEAT_RE.finditer(html):
        if m.group(1) != "true" or m.group(7) != "true":
            continue
        name, stype = m.group(4), m.group(5)
        if stype in WANTED_TYPES and name[:1].upper() not in skip_rows:
            open_seats.append(name)
        else:
            other.append(f"{name}({stype})")
    key = lambda n: (n[:1], int(re.sub(r"\D", "", n) or 0))
    return sorted(set(open_seats), key=key), other


def notify(topic, title, body, url):
    headers = {"Title": title.encode("latin-1", "ignore").decode("latin-1"),
               "Priority": "high", "Tags": "clapper,ticket", "Click": url}
    if NTFY_TOKEN:
        headers["Authorization"] = f"Bearer {NTFY_TOKEN}"
    try:
        r = requests.post(f"https://ntfy.sh/{topic}", data=body.encode("utf-8"),
                          headers=headers, timeout=15)
        if r.status_code == 429:
            print(f"[warn] ntfy rate-limited on {topic} (429): alert dropped")
        elif not r.ok:
            print(f"[warn] ntfy {topic} HTTP {r.status_code}: {r.text[:100]}")
        else:
            print("\a", end="", flush=True)
            return True
    except Exception as e:
        print(f"[warn] ntfy push to {topic} failed: {e}")
    return False


async def block_assets(route):
    if route.request.resource_type in ("image", "media", "font", "stylesheet"):
        await route.abort()
    else:
        await route.continue_()


async def fetch_html(context, url, sem, wait_ms=1500):
    async with sem:
        page = await context.new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            await page.wait_for_timeout(wait_ms)
            return (await page.content()).replace('\\"', '"')
        finally:
            await page.close()


async def wait_out_queue(context, sem):
    url = THEATRES[0]["url"].format(date=date_range()[0])
    waited = 0
    while True:
        try:
            html = await fetch_html(context, url, sem)
        except Exception:
            html = ""
        stamp = time.strftime("%H:%M:%S")
        if len(html) > QUEUE_MIN_PAGE_SIZE:
            print(f"[{stamp}] site is live ({len(html)} chars). starting sweeps.")
            return
        if waited >= QUEUE_MAX_WAIT_SECONDS:
            print(f"[{stamp}] still queued after {waited}s -> proceeding anyway.")
            return
        print(f"[{stamp}] AMC queue/block page (got {len(html)} chars). "
              f"retrying in {QUEUE_RETRY_SECONDS}s...")
        await asyncio.sleep(QUEUE_RETRY_SECONDS)
        waited += QUEUE_RETRY_SECONDS


async def fetch_listing(context, ti, date_str, sem):
    url = THEATRES[ti]["url"].format(date=date_str)
    try:
        html = await fetch_html(context, url, sem, wait_ms=1200)
    except Exception as e:
        print(f"[warn] discovery {THEATRES[ti]['short']} {date_str}: {e}")
        return {}
    found = {}
    for m in re.finditer(DISCOVERY_TAG, html, re.IGNORECASE):
        window = html[max(0, m.start() - 1200): m.start() + 1200]
        for sid in SHOWTIME_ID_RE.findall(window):
            found.setdefault(sid, (ti, date_str))
    return found


async def discover(context, sem):
    jobs = [fetch_listing(context, ti, d, sem)
            for ti in range(len(THEATRES)) for d in date_range()]
    found = {}
    for chunk in await asyncio.gather(*jobs):
        for sid, v in chunk.items():
            found.setdefault(sid, v)
    return found


async def check_show(context, sid, ti, date_str, sem):
    t = THEATRES[ti]
    url = f"https://www.amctheatres.com/showtimes/{sid}/seats"
    try:
        html = await fetch_html(context, f"{url}?_={int(time.time() * 1000)}", sem)
    except Exception as e:
        print(f"[warn] {sid}: {e}")
        return sid, ti, date_str, None, [], [], url, f"show {sid}"
    low = html.lower()
    match = VERIFY_TAG in low and TITLE_MUST_CONTAIN in low
    open_seats, other = parse_seats(html, t["skip_rows"])
    return sid, ti, date_str, match, open_seats, other, url, show_label(html, date_str, t["tz"])


async def run():
    window = date_range()
    print(f"Watching {MOVIE} IMAX 70mm: " + ", ".join(t["name"] for t in THEATRES))
    print("Publishing: " + ("AUTHENTICATED" if NTFY_TOKEN else "ANONYMOUS (low quota)"))
    print(f"Date window: {window[0]} through {window[-1]}")
    for t in THEATRES:
        print(f"  {t['short']:<4} -> ntfy topic: {t['topic']}")
    print()

    alerted_at, open_since = {}, {}
    shows, last_discovery = {}, 0.0
    profile_dir = os.path.join(HERE, ".browser_profile")

    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(
            profile_dir, headless=not HEADFUL, channel="chrome",
            user_agent=("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/126.0 Safari/537.36"))
        await Stealth().apply_stealth_async(context)
        await context.route("**/*", block_assets)
        sem = asyncio.Semaphore(CONCURRENCY)

        await wait_out_queue(context, sem)

        while True:
            if time.time() - last_discovery > REDISCOVER_SECONDS:
                shows = await discover(context, sem)
                if not shows:
                    await wait_out_queue(context, sem)
                    shows = await discover(context, sem)
                last_discovery = time.time()
                print(f"[{time.strftime('%H:%M:%S')}] discovered {len(shows)} "
                      f"candidate showtime(s)")

            tasks = [check_show(context, sid, ti, ds, sem)
                     for sid, (ti, ds) in shows.items()]
            sent_this_sweep = 0
            for fut in asyncio.as_completed(tasks):
                sid, ti, date_str, match, open_list, other, url, label = await fut
                t = THEATRES[ti]
                tag = f"{t['short']} {label}"
                stamp = time.strftime("%H:%M:%S")
                if match is None:
                    continue
                if not match:
                    print(f"[{stamp}] {t['short']} show {sid}: skipped (not {MOVIE} IMAX 70mm)")
                    continue
                n = len(open_list)
                if n == 0:
                    note = (f"  [{len(other)} available but filtered: "
                            f"{', '.join(other[:8])}]") if other else ""
                    print(f"[{stamp}] {tag}: sold out{note}")
                    continue
                if MAX_OPEN_TO_ALERT and n > MAX_OPEN_TO_ALERT:
                    print(f"[{stamp}] {tag}: {n} open (above cap; skipped)")
                    continue

                now = time.time()
                streaks = open_since.setdefault(sid, {})
                for s in list(streaks):
                    if s not in open_list:
                        del streaks[s]
                eligible, phantom = [], []
                for s in open_list:
                    streaks.setdefault(s, now)
                    age = now - streaks[s]
                    if age >= PHANTOM_RECHECK_SECONDS:
                        streaks[s] = now
                        eligible.append(s)
                    elif age >= PHANTOM_AFTER_SECONDS:
                        phantom.append(s)
                    else:
                        eligible.append(s)

                line = f"OPEN -> {', '.join(eligible) if eligible else '(none eligible)'}"
                if phantom:
                    line += f"  [phantom-muted: {', '.join(phantom)}]"
                print(f"[{stamp}] {tag}: {line}")

                seen = alerted_at.setdefault(sid, {})
                fresh = [s for s in eligible
                         if s not in seen or now - seen[s] > ALERT_COOLDOWN_SECONDS]
                if not fresh:
                    continue

                if len(eligible) > LOTS_OF_SEATS_OVER:
                    body = f"Lots of seats available ({len(eligible)})\n{url}"
                else:
                    body = f"{', '.join(eligible)}\n{url}"
                title = f"{MOVIE} ({t['short']}) - {label}"
                if await asyncio.to_thread(notify, t["topic"], title, body, url):
                    sent_this_sweep += 1
                    print(f"  -> alert sent: {t['topic']}")
                else:
                    print("  -> alert NOT delivered (see warning above)")
                for s in eligible:
                    seen[s] = now

            if sent_this_sweep:
                print(f"[{time.strftime('%H:%M:%S')}] sweep sent "
                      f"{sent_this_sweep} ntfy message(s)")
            await asyncio.sleep(max(15, POLL_SECONDS + random.uniform(-6, 6)))


if __name__ == "__main__":
    asyncio.run(run())
