from datetime import datetime, timezone, tzinfo
from email.utils import parsedate_to_datetime
from html import unescape
import re
from typing import Optional
from urllib.parse import unquote


_MAIL_LINK = re.compile(r"""<a\b[^>]*\bhref\s*=\s*(["'])(mailto:[^"']+)\1[^>]*>(.*?)</a\s*>""", re.I | re.S)
HTML_VOID_ELEMENTS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
}


def format_budget(currency: str, amount: object) -> str:
    if not re.fullmatch(r"[A-Z]{3}", currency) or type(amount) not in {int, float} or not 0 < amount < 10**12:
        return ""
    number = f"{amount:,.2f}".rstrip("0").rstrip(".").replace(",", "\u202f")
    return f"{number} {currency}"


def mailto_address(href: str) -> str:
    return unquote(href[7:].partition("?")[0]) if href.lower().startswith("mailto:") else ""


def _preserve_address(match: re.Match) -> str:
    address = mailto_address(match[2])
    label = match[3]
    return label if address.casefold() in label.casefold() else f"{label} ({address})"


def clean_text(value: object, *, keep_mailto: bool = False) -> str:
    if isinstance(value, (tuple, list)):
        return ", ".join(clean_text(part, keep_mailto=keep_mailto) for part in value if part)
    if value is None:
        return ""
    text = unescape(str(value))
    if keep_mailto:
        text = _MAIL_LINK.sub(_preserve_address, text)
    text = re.sub(r"<[^>]+>", " ", text)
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
