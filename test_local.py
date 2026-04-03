"""Local test script — prints scraped EO Boston events to the terminal."""

import sys
from unittest.mock import MagicMock

# Mock Cloudflare-specific modules BEFORE importing the worker
for mod in ("js", "pyodide", "pyodide.ffi"):
    sys.modules[mod] = MagicMock()

from eo_forum_events import EventParser, EVENTS_URL

import requests

resp = requests.get(EVENTS_URL)
resp.raise_for_status()

parser = EventParser()
parser.feed(resp.text)

if not parser.events:
    print("No events found.")
    sys.exit(0)

for i, ev in enumerate(parser.events, 1):
    print(f"\n--- Event {i} ---")
    print(f"  Name:     {ev['name']}")
    print(f"  Date:     {ev['date']}")
    print(f"  Time:     {ev['time']}")
    print(f"  Venue:    {ev['venue']}")
    print(f"  Location: {ev['location']}")
    print(f"  Link:     {ev['link']}")

print(f"\nTotal: {len(parser.events)} events")
