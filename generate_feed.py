#!/usr/bin/env python3
"""
Web-to-RSS generator for https://www.justice.gov/olc/opinions

Outputs:
  - public/feed.xml   (RSS 2.0)
  - state.json        (seen items for "new item" detection)
Optionally emails when new items are found (SMTP).
"""

from __future__ import annotations

import hashlib
import json
import os
import smtplib
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import List, Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

PAGE_URL = "https://www.justice.gov/olc/opinions"
SITE_URL = "https://www.justice.gov"
OUT_DIR = Path("public")
FEED_PATH = OUT_DIR / "feed.xml"
STATE_PATH = Path("state.json")

@dataclass(frozen=True)
class Item:
    title: str
    link: str
    guid: str
    pubdate_rfc2822: str
    description: str

def rfc2822_now() -> str:
    # RFC 2822 date for RSS <pubDate>
    return datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S %z")

def stable_guid(link: str) -> str:
    return hashlib.sha256(link.encode("utf-8")).hexdigest()

def fetch_html(url: str) -> str:
    resp = requests.get(url, timeout=30)
    resp.raise_for_status()
    return resp.text

def parse_items(html: str) -> List[Item]:
    soup = BeautifulSoup(html, "html.parser")

    # The DOJ site layout can change; this parser is intentionally defensive.
    # Strategy:
    #  - collect all internal links that look like opinion detail pages
    #  - use surrounding text as title
    #  - RSS pubDate: if we can find a date near the link, use it; else "now"
    candidates = []

    for a in soup.select("a[href]"):
        href = a.get("href", "").strip()
        if not href:
            continue
        # Keep internal links; many DOJ pages use relative links.
        abs_link = href if href.startswith("http") else urljoin(SITE_URL, href)

        # Heuristic: OLC opinion entries typically link to a DOJ page under /olc/
        # Avoid the listing page itself.
        if "/olc/" not in abs_link or abs_link.rstrip("/") == PAGE_URL.rstrip("/"):
            continue

        title = " ".join(a.get_text(" ", strip=True).split())
        if not title:
            continue

        # Attempt to find a date in nearby text (same parent container).
        pub = None
        container_text = ""
        parent = a.parent
        if parent:
            container_text = " ".join(parent.get_text(" ", strip=True).split())

        # Very lightweight date sniffing (Month dd, yyyy)
        # If not found, fall back to now.
        import re
        m = re.search(
            r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),\s+(\d{4})\b",
            container_text,
        )
        if m:
            month, day, year = m.group(1), int(m.group(2)), int(m.group(3))
            dt = datetime.strptime(f"{month} {day} {year}", "%B %d %Y").replace(tzinfo=timezone.utc)
            pub = dt.strftime("%a, %d %b %Y %H:%M:%S %z")

        pubdate = pub or rfc2822_now()

        candidates.append(
            Item(
                title=title,
                link=abs_link,
                guid=stable_guid(abs_link),
                pubdate_rfc2822=pubdate,
                description=container_text or title,
            )
        )

    # Deduplicate by GUID and keep most recent-looking first (stable order).
    seen = set()
    items = []
    for it in candidates:
        if it.guid in seen:
            continue
        seen.add(it.guid)
        items.append(it)

    return items[:50]  # cap feed size

def load_state() -> dict:
    if STATE_PATH.exists():
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    return {"seen_guids": []}

def save_state(state: dict) -> None:
    STATE_PATH.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")

def build_rss(items: List[Item]) -> str:
    # Minimal RSS 2.0 feed
    channel_title = "DOJ OLC Opinions (Unofficial RSS)"
    channel_link = PAGE_URL
    channel_desc = "Unofficial RSS feed generated from the DOJ Office of Legal Counsel Opinions page."

    rss_items = []
    for it in items:
        rss_items.append(
            f"""
      <item>
        <title><![CDATA[{it.title}]]></title>
        <link>{it.link}</link>
        <guid isPermaLink="false">{it.guid}</guid>
        <pubDate>{it.pubdate_rfc2822}</pubDate>
        <description><![CDATA[{it.description}]]></description>
      </item>""".rstrip()
        )

    rss = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title><![CDATA[{channel_title}]]></title>
    <link>{channel_link}</link>
    <description><![CDATA[{channel_desc}]]></description>
    <lastBuildDate>{{rfc2822_now()}}</lastBuildDate>
{chr(10).join(rss_items)}
  </channel>
</rss>
"""
    return rss

def send_email(new_items: List[Item]) -> None:
    smtp_host = os.environ.get("SMTP_HOST")
    smtp_port = int(os.environ.get("SMTP_PORT", "587"))
    smtp_user = os.environ.get("SMTP_USER")
    smtp_pass = os.environ.get("SMTP_PASS")
    mail_to = os.environ.get("MAIL_TO")
    mail_from = os.environ.get("MAIL_FROM", smtp_user or "")

    if not all([smtp_host, smtp_user, smtp_pass, mail_to, mail_from]):
        print("Email not configured; skipping email.", file=sys.stderr)
        return

    msg = EmailMessage()
    msg["Subject"] = f"New DOJ OLC opinions items: {len(new_items)}"
    msg["From"] = mail_from
    msg["To"] = mail_to

    lines = ["New items detected on the OLC opinions page:", ""]
    for it in new_items:
        lines.append(f"- {it.title}")
        lines.append(f"  {it.link}")
    lines.append("")
    lines.append(f"Source listing: {PAGE_URL}")
    msg.set_content("\n".join(lines))

    with smtplib.SMTP(smtp_host, smtp_port) as s:
        s.starttls()
        s.login(smtp_user, smtp_pass)
        s.send_message(msg)

def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    html = fetch_html(PAGE_URL)
    items = parse_items(html)

    rss_xml = build_rss(items)
    FEED_PATH.write_text(rss_xml, encoding="utf-8")

    state = load_state()
    seen = set(state.get("seen_guids", []))
    current = [it.guid for it in items]
    new = [it for it in items if it.guid not in seen]

    # Update state to include everything currently in the feed
    state["seen_guids"] = list(dict.fromkeys(current + list(seen)))[:5000]
    save_state(state)

    if new:
        send_email(new)
        print(f"New items: {len(new)}")
    else:
        print("No new items.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
