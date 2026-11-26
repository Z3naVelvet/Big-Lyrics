import os
import random
import re
import time
import unicodedata

import requests


LRCLIB_URL = "https://lrclib.net/api"
CONTACT = os.environ.get("BIG_LYRICS_CONTACT", "").strip()
USER_AGENT = "BIG LYRICS/3.0" + (" ({})".format(CONTACT) if CONTACT else "")
LRC_TIMESTAMP_RE = re.compile(
    r"\[(\d{1,3}):(\d{2}(?:\.\d{1,3})?)\]"
)
_retry_after_until = 0.0
_last_request_at = 0.0


class LyricsRateLimitError(requests.RequestException):
    def __init__(self, retry_after):
        self.retry_after = retry_after
        super().__init__(
            "LRCLIB rate limit reached. Retry in about {} seconds.".format(
                int(retry_after)
            )
        )


def _normalize(value):
    if not isinstance(value, str):
        return ""
    value = unicodedata.normalize("NFKD", value or "")
    value = "".join(char for char in value if not unicodedata.combining(char))
    return "".join(char.casefold() for char in value if char.isalnum())


def _metadata_matches(candidate, info):
    if not isinstance(candidate, dict):
        return False
    if _normalize(candidate.get("trackName")) != _normalize(info.get("name")):
        return False
    if _normalize(candidate.get("artistName")) != _normalize(info.get("artist")):
        return False
    try:
        duration_delta = abs(
            float(candidate["duration"]) - float(info.get("duration", 0))
        )
    except (KeyError, TypeError, ValueError):
        return False
    return duration_delta <= 2


def _lyrics_from(candidate):
    if not isinstance(candidate, dict):
        return None
    synced = candidate.get("syncedLyrics")
    plain = candidate.get("plainLyrics")
    return {
        "kind": "synced" if isinstance(synced, str) and synced.strip() else "plain",
        "synced": synced if isinstance(synced, str) else None,
        "plain": plain if isinstance(plain, str) and plain.strip() else None,
    }


def _request_json(get, url, params):
    global _last_request_at, _retry_after_until

    remaining = _retry_after_until - time.monotonic()
    if remaining > 0:
        raise LyricsRateLimitError(remaining)

    wait = _last_request_at + random.uniform(0.2, 0.5) - time.monotonic()
    if wait > 0:
        time.sleep(wait)

    response = get(
        url,
        params=params,
        headers={"User-Agent": USER_AGENT},
        timeout=15,
    )
    _last_request_at = time.monotonic()
    if response.status_code == 404:
        return None
    if response.status_code in (429, 503):
        try:
            retry_after = max(1.0, float(response.headers.get("Retry-After")))
        except (TypeError, ValueError):
            retry_after = 5.0
        retry_after += random.uniform(0, retry_after * 0.3)
        _retry_after_until = max(
            _retry_after_until, time.monotonic() + retry_after
        )
        raise LyricsRateLimitError(retry_after)
    response.raise_for_status()
    try:
        return response.json()
    except (ValueError, AttributeError):
        return None


def lookup_lyrics(info, get=requests.get):
    params = {
        "track_name": info.get("name", ""),
        "artist_name": info.get("artist", ""),
        "album_name": info.get("album", ""),
        "duration": round(float(info.get("duration", 0))),
    }
    candidate = _request_json(get, LRCLIB_URL + "/get", params)
    if _metadata_matches(candidate, info):
        result = _lyrics_from(candidate)
        if result and (result["synced"] or result["plain"]):
            return result

    search_results = _request_json(
        get,
        LRCLIB_URL + "/search",
        {"q": "{} {}".format(info.get("artist", ""), info.get("name", ""))},
    )
    if not isinstance(search_results, list):
        return None

    matches = [
        item for item in search_results if _metadata_matches(item, info)
    ]
    matches.sort(
        key=lambda item: (
            0
            if _normalize(item.get("albumName")) == _normalize(info.get("album"))
            else 1,
            abs(float(item["duration"]) - float(info.get("duration", 0))),
        )
    )
    for item in matches:
        result = _lyrics_from(item)
        if result and (result["synced"] or result["plain"]):
            return result
    return None


def parse_lrc(text):
    entries = []
    for line in text.splitlines():
        timestamps = list(LRC_TIMESTAMP_RE.finditer(line))
        if not timestamps:
            continue
        lyric = LRC_TIMESTAMP_RE.sub("", line).strip()
        if not lyric:
            continue
        for match in timestamps:
            minutes = int(match.group(1))
            seconds = float(match.group(2))
            entries.append((minutes * 60 + seconds, lyric))
    return sorted(entries, key=lambda entry: entry[0])


def read_lrc_file(path):
    with open(path, "r", encoding="utf-8-sig") as file:
        return parse_lrc(file.read())
