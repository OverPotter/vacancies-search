from datetime import datetime, timezone, tzinfo
from email.utils import parsedate_to_datetime
from html import unescape
import re
from typing import Optional


def clean_text(value: object) -> str:
    if isinstance(value, (tuple, list)):
        return ", ".join(clean_text(part) for part in value if part)
    if value is None:
        return ""
    text = re.sub(r"<[^>]+>", " ", unescape(str(value)))
    return " ".join(text.split())


def parse_datetime(value: object, default_zone: tzinfo = timezone.utc) -> Optional[datetime]:
    if value is None or value == "" or isinstance(value, bool):
        return None
    raw = str(value).strip()
    try:
        if isinstance(value, (int, float)) or raw.isdecimal():
            timestamp = float(raw)
            if timestamp > 10_000_000_000:
                timestamp /= 1000
            return datetime.fromtimestamp(timestamp, tz=timezone.utc)
        try:
            date = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            date = parsedate_to_datetime(raw)
        if date.tzinfo is None:
            date = date.replace(tzinfo=default_zone)
        return date.astimezone(timezone.utc)
    except (ValueError, TypeError, OSError, OverflowError):
        return None
