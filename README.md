# AMC IMAX 70mm Seat Alerts

Get a phone alert the moment a seat opens up on a sold-out AMC IMAX 70mm show.

This is a notification-only tool. It watches AMC showtimes and seat maps and sends a push notification through [ntfy](https://ntfy.sh) when a seat frees up. It never logs in, adds to cart, holds, or buys anything. You still have to go grab the seat yourself.

Not affiliated with AMC.

## Watchers

| File | Movie | Theatre |
|---|---|---|
| `dune_seat_watcher.py` | Dune: Part Three | AMC Lincoln Square 13 (NYC) |
| `odyssey_seat_watcher.py` | The Odyssey | AMC Lincoln Square 13 (NYC) |

Both files are the same code with different settings at the top.

## Just want the alerts?

Install the free ntfy app, then subscribe to a topic:

- `dune_nyc_all`
- `odyssey_nyc_all`

## Run it yourself

You need Python 3.9 or newer and Google Chrome.

```
pip install -r requirements.txt
playwright install chrome
python3 dune_seat_watcher.py
```

Before the first run, edit the settings at the top of the file (next section). On a Mac, keep it awake with `caffeinate -dimsu python3 dune_seat_watcher.py`. Press Ctrl+C to stop.

## Set your own theatre, topic and dates

Everything you need to change is in the `CONFIG` block at the top of the watcher file.

**1. Pick the movie**
```python
MOVIE = "Dune: Part Three"
TITLE_MUST_CONTAIN = "dune"      # lowercase; the seat page must mention this
```

**2. Pick your theatre and topic**

Each theatre is one entry in the `THEATRES` list:
```python
THEATRES = [
    {"short": "NYC",
     "name": "AMC Lincoln Square 13",
     "url": ("https://www.amctheatres.com/movie-theatres/new-york-city/"
             "amc-lincoln-square-13/showtimes?date={date}"),
     "tz": "America/New_York",
     "topic": "dune_nyc_all",
     "skip_rows": {"A", "B", "C", "D"}},
]
```

- **`url`**: open your theatre's showtimes page on amctheatres.com and copy the address. Replace the date at the end with `{date}`. It should look like `.../showtimes?date={date}`.
- **`tz`**: the theatre's time zone, such as `America/Chicago` or `America/Los_Angeles`. Alert times are shown in this zone.
- **`topic`**: any name only you know, such as `my_dune_alerts_x7k2`. In the ntfy app, subscribe to the same name. Anyone who knows a topic name can read it or post to it, so don't use an obvious one.
- **`skip_rows`**: front rows you don't want alerts for. Use `set()` to alert on every row.
- **Several theatres**: add another `{...}` entry to the list, each with its own `topic`.

**3. Pick the dates**
```python
START_DATE = None            # None means today
END_DATE = "2027-01-13"      # "YYYY-MM-DD"
```
Keep the window short. A longer window means slower sweeps and more load on AMC. If you get `IndexError: list index out of range` on startup, `END_DATE` is in the past.

**4. Optional: publish with an ntfy account**

A free ntfy account is enough for one person. To publish with your account, put your token in a file named `ntfy_token.txt` next to the script, or set the `NTFY_TOKEN` environment variable. The token file is git-ignored. Never commit it.

## What it does

- Scans AMC listing pages for IMAX 70mm shows, including sold-out ones, and rescans every 10 minutes.
- Opens each show's seat map and checks that it is the right movie in IMAX 70mm.
- Counts only normal seats. Wheelchair and companion seats are ignored, and so are the rows in `skip_rows`.
- Mutes "phantom" seats that stay open for minutes without being sold. They get one more alert after 30 minutes.
- Won't re-alert the same seat within 2 minutes.
- Sends the seat names when only a few are open, or "Lots of seats available" when there are many.
- Waits and retries when AMC shows a waiting-room or blocked page, then resumes by itself.

## Other settings

| Setting | What it does |
|---|---|
| `CONCURRENCY` | Browser tabs open at once. Keep it low. |
| `POLL_SECONDS` | Pause between sweeps. Please don't lower it much. |
| `MAX_OPEN_TO_ALERT` | Skip shows with more open seats than this. `0` means no cap. |
| `HEADFUL` | Set to `True` to watch the browser window while it runs. |

## Notes

- It uses your installed Chrome with a saved browser profile in `.browser_profile/`, which is git-ignored. AMC's site can block automated browsers, so results may vary.
- Please be gentle with AMC's servers. Run one copy, not many.
- Older scripts, including an experimental GitHub Actions version that is no longer maintained, are in `archive/`.
