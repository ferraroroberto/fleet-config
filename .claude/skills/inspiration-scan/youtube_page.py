"""Fallback read of a YouTube channel for /inspiration-scan when its feed fails.

The channel's Videos tab answers a plain GET with its list embedded as JSON
(`ytInitialData`), so no API key and no browser are needed. It carries less than
the feed: no description, no Shorts, and an age such as "6d ago" in place of a
date. A channel neither read gets an answer from stays `not-read`.

stdlib only.
"""

from __future__ import annotations

import datetime as _dt
import json
import logging
import re
import urllib.parse
from typing import Any, Callable, Iterator, List, Optional

import feeds
from sources import KIND_YOUTUBE, Source

log = logging.getLogger(__name__)

CHANNEL_PAGE = "https://www.youtube.com/channel/{channel_id}/videos"
WATCH_URL = "https://www.youtube.com/watch?v={video_id}"

_DATA_RE = re.compile(r"ytInitialData\s*=\s*")
_AGE_RE = re.compile(r"(\d+)\s*(second|sec|s|minute|min|m|hour|hr|h|day|d|week|wk|w|month|mo|year|yr|y)s?\s+ago\b")
_UNIT_SECONDS = {"s": 1, "sec": 1, "second": 1, "m": 60, "min": 60, "minute": 60,
                 "h": 3600, "hr": 3600, "hour": 3600, "d": 86400, "day": 86400,
                 "w": 604800, "wk": 604800, "week": 604800,
                 "mo": 2592000, "month": 2592000, "y": 31536000, "yr": 31536000, "year": 31536000}


class PageError(ValueError):
    """The channel page answered but its video list could not be read."""


def _find(node: Any, key: str) -> Iterator[Any]:
    """Every value stored under `key`, anywhere in the page data."""
    if isinstance(node, dict):
        if key in node:
            yield node[key]
        for value in node.values():
            yield from _find(value, key)
    elif isinstance(node, list):
        for value in node:
            yield from _find(value, key)


def _published(entry: dict, now: _dt.datetime) -> Optional[_dt.datetime]:
    """When the video went up, from its age line; the age is rounded down, so this is the latest it can be."""
    for part in _find(entry.get("metadata"), "content"):
        match = _AGE_RE.search(part) if isinstance(part, str) else None
        if match:
            return now - _dt.timedelta(seconds=int(match.group(1)) * _UNIT_SECONDS[match.group(2)])
    return None


def parse_page(body: bytes, source: Source, now: _dt.datetime) -> List[feeds.Item]:
    """The dated videos listed on a channel page; `PageError` when none can be read."""
    text = body.decode("utf-8", errors="replace")
    marker = _DATA_RE.search(text)
    if not marker:
        raise PageError("no video data on the page")
    try:
        data, _ = json.JSONDecoder().raw_decode(text, marker.end())
    except ValueError as exc:
        raise PageError("video data is not readable") from exc
    items, listed = [], 0
    for entry in _find(data, "lockupViewModel"):
        if not isinstance(entry, dict) or entry.get("contentType") != "LOCKUP_CONTENT_TYPE_VIDEO":
            continue
        video_id = str(entry.get("contentId", ""))
        title = next((t.get("content", "") for t in _find(entry.get("metadata"), "title")
                      if isinstance(t, dict)), "")
        if not video_id or not title:
            continue
        listed += 1
        published = _published(entry, now)
        if published is None:  # live or upcoming: no age to hold against the lookback
            continue
        link = WATCH_URL.format(video_id=urllib.parse.quote(video_id, safe=""))
        items.append(feeds.Item(feeds.item_id(link), source.kind, source.name, feeds.clean_text(title),
                                link, "", published))
    if not items:
        raise PageError("no video dates readable" if listed else "no videos listed on the page")
    return items


def read_source(source: Source, since: _dt.datetime,
                fetcher: Optional[Callable[[str], bytes]] = None,
                now: Optional[_dt.datetime] = None) -> feeds.SourceResult:
    """`feeds.read_source`, then the channel page for a YouTube source whose feed could not be read."""
    result = feeds.read_source(source, since, fetcher)
    if result.status == feeds.STATUS_OK or source.kind != KIND_YOUTUBE:
        return result
    channel = urllib.parse.parse_qs(urllib.parse.urlsplit(source.url).query).get("channel_id", [""])[0]
    if not channel:
        return result
    page_url = CHANNEL_PAGE.format(channel_id=urllib.parse.quote(channel, safe=""))
    log.warning("⚠️ YouTube feed not read (%s); trying the channel page", result.reason)
    body, failure = feeds.fetch_or_reason(page_url, fetcher)
    if body is not None:
        try:
            items = parse_page(body, source, now or _dt.datetime.now(_dt.timezone.utc))
        except PageError as exc:
            failure = str(exc)
            # Size and consent marker tell a consent or error page from a changed layout.
            log.warning("ℹ️ unreadable channel page: %d bytes, consent marker %s", len(body), b"consent." in body)
        else:
            return feeds.SourceResult(source, feeds.STATUS_OK, f"from the channel page, feed {result.reason}",
                                      [i for i in items if i.published >= since])
    log.warning("❌ YouTube channel page not read either (%s)", failure)
    return feeds.SourceResult(source, feeds.STATUS_NOT_READ, f"{result.reason}; channel page: {failure}")
