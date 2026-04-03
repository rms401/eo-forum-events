"""
Cloudflare Worker (Python) that scrapes upcoming events from
member.eonetwork.org/boston and posts them to a Slack channel.

Requirements:
  - Cloudflare Workers free plan (no paid features needed)
  - Slack Incoming Webhook URL stored as a secret: SLACK_WEBHOOK_URL

Deploy:
  npx wrangler secret put SLACK_WEBHOOK_URL
  npx wrangler deploy
"""

import re
from html.parser import HTMLParser
from js import Object, Response, console, JSON
from pyodide.ffi import to_js

EVENTS_URL = "https://member.eonetwork.org/boston/Pages/upcoming-events.aspx?i=1&s=50"
EVENT_BASE = "https://member.eonetwork.org"


# ---------------------------------------------------------------------------
# HTML parser for EO Boston events
# ---------------------------------------------------------------------------

class EventParser(HTMLParser):
    """
    Parses the server-rendered HTML from member.eonetwork.org.

    Actual HTML structure per event:
        <h4><span id="lblEventTitle">Event Name</span></h4>
        <h5 class="subheader"><span id="lblStartDate">7 April 2026 ...</span></h5>
        <h5 class="subheader">
            <b>Venue: </b><span id="lblVenue">...</span>
            <b>Location: </b><span id="lblLocation">...</span>
        </h5>
        <a href="...event-details?eventid=...">Registration</a>
    """

    def __init__(self):
        super().__init__()
        self.events = []
        self._current = None
        self._capture = None  # "name" | "date" | "venue" | "location" | None

    def _new_event(self):
        return {
            "name": "",
            "date": "",
            "time": "",
            "venue": "",
            "location": "",
            "link": "",
        }

    def handle_starttag(self, tag, attrs):
        attrs_dict = dict(attrs)

        if tag == "span":
            sid = attrs_dict.get("id", "")
            if sid == "lblEventTitle":
                self._current = self._new_event()
                self._capture = "name"
            elif sid == "lblStartDate" and self._current is not None:
                self._capture = "date"
            elif sid == "lblVenue" and self._current is not None:
                self._capture = "venue"
            elif sid == "lblLocation" and self._current is not None:
                self._capture = "location"

        elif tag == "a" and self._current is not None:
            href = attrs_dict.get("href", "")
            if "event-details" in href:
                if href.startswith("/"):
                    href = EVENT_BASE + href
                self._current["link"] = href

    def handle_endtag(self, tag):
        if tag == "span" and self._capture is not None:
            if self._capture == "date" and self._current is not None:
                self._parse_datetime(self._current["date"])
            self._capture = None

        elif tag == "a" and self._current is not None and self._current["link"]:
            self.events.append(self._current)
            self._current = None

    def handle_data(self, data):
        if self._capture and self._current is not None:
            if self._capture == "name":
                self._current["name"] += data
            elif self._capture == "date":
                self._current["date"] += data
            elif self._capture == "venue":
                self._current["venue"] += data
            elif self._capture == "location":
                self._current["location"] += data

    def _parse_datetime(self, text):
        """
        Parse strings like:
          "7 April 2026 05:30 PM (GMT-08:00) Pacific Time (US & Canada)"
          "27 April 2026 1:00 PM – 6:00 PM EDT"
        Into separate date and time fields.
        """
        text = text.strip()
        cleaned = re.sub(r"\(GMT[^)]*\)\s*", "", text)
        cleaned = re.sub(r"\([^)]*\)\s*$", "", cleaned).strip()

        m = re.match(
            r"(\d{1,2}\s+\w+\s+\d{4})\s+(.+)",
            cleaned,
        )
        if m:
            self._current["date"] = m.group(1).strip()
            self._current["time"] = m.group(2).strip()
        else:
            self._current["date"] = cleaned


# ---------------------------------------------------------------------------
# Scraping
# ---------------------------------------------------------------------------

async def scrape_events():
    """Fetches the events page HTML and parses it."""
    from js import fetch

    resp = await fetch(EVENTS_URL)
    if not resp.ok:
        raise Exception(f"Failed to fetch events page: {resp.status}")

    html = await resp.text()
    parser = EventParser()
    parser.feed(str(html))
    return parser.events


# ---------------------------------------------------------------------------
# Slack posting
# ---------------------------------------------------------------------------

async def post_to_slack(env, events):
    """Posts the events as a formatted Block Kit message via Slack Webhook."""
    from js import fetch

    if not events:
        blocks = [
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "*EO Boston Upcoming Events*\n\nNo upcoming events found.",
                },
            }
        ]
    else:
        blocks = [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": "EO Boston Upcoming Events",
                },
            },
            {"type": "divider"},
        ]

        for ev in events:
            location = ev["venue"]
            if ev["location"]:
                location += f" — {ev['location']}" if location else ev["location"]

            lines = [f"*<{ev['link']}|{ev['name']}>*"]
            lines.append(f"Date: {ev['date']}")
            if ev["time"]:
                lines.append(f"Time: {ev['time']}")
            if location:
                lines.append(f"Location: {location}")

            blocks.append(
                {
                    "type": "section",
                    "text": {"type": "mrkdwn", "text": "\n".join(lines)},
                }
            )
            blocks.append({"type": "divider"})

    payload = {"blocks": blocks}

    resp = await fetch(
        env.SLACK_WEBHOOK_URL,
        to_js(
            {
                "method": "POST",
                "headers": {"Content-Type": "application/json"},
                "body": JSON.stringify(to_js(payload)),
            },
            dict_converter=Object.fromEntries,
        ),
    )

    if not resp.ok:
        body = await resp.text()
        raise Exception(f"Slack webhook failed ({resp.status}): {body}")


# ---------------------------------------------------------------------------
# Worker entry points
# ---------------------------------------------------------------------------

async def on_fetch(request, env):
    """HTTP trigger — hit the Worker URL to scrape and post immediately."""
    try:
        events = await scrape_events()
        await post_to_slack(env, events)
        return Response.new(
            JSON.stringify(to_js({"ok": True, "events_posted": len(events)})),
            headers=to_js({"content-type": "application/json"}),
        )
    except Exception as e:
        console.error(f"Worker error: {e}")
        return Response.new(
            JSON.stringify(to_js({"ok": False, "error": str(e)})),
            status=500,
            headers=to_js({"content-type": "application/json"}),
        )


async def on_scheduled(controller, env, ctx):
    """Cron trigger — runs on the schedule defined in wrangler.toml."""
    events = await scrape_events()
    await post_to_slack(env, events)
