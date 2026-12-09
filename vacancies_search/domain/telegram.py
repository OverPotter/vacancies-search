import re
from urllib.parse import urlsplit


TELEGRAM_CAPTION_LIMIT = 1024
_PUBLIC_HANDLE = r"[a-zA-Z][a-zA-Z0-9_]{4,31}"
_CONTACT_LINE = re.compile(
    r"(?<!\w)(?:отклик(?:нуться|айтесь|и|а)?|резюме|контакт(?:ы|\s+для\s+связи)?|"
    r"связаться|пишите|в\s+лс|в\s+личку|hr\s*:|рекрутер|apply|send your cv)(?!\w)", re.I,
)
_FOOTER_LINE = re.compile(
    r"размещени[еяю]|опубликовать|публикация вакансий|реклам[аыу]|канал\s+с\s+вакансиями|"
    r"подписывайтесь|вопросы\s+к\s+каналу|по\s+работе\s+канала|жалоб|отпис|"
    r"(?:пишите|обращайтесь)\s+в\s+поддержку", re.I,
)
_MENTION = re.compile(
    r"(?<![\w@])(?:@|https://(?:t\.me|telegram\.me)/)(" + _PUBLIC_HANDLE + r")(?![\w/]|\.[\w])",
    re.I,
)
_RESERVED = {"share", "joinchat", "addstickers", "addemoji", "proxy", "login", "socks", "iv"}


def telegram_username(value: str) -> str:
    value = value.strip()
    if value.startswith("@"):
        value = value[1:]
    elif "://" in value:
        try:
            url = urlsplit(value)
        except ValueError:
            return ""
        if url.scheme != "https" or url.netloc.lower() not in {"t.me", "telegram.me"}:
            return ""
        value = url.path.removeprefix("/").removesuffix("/")
    return value.casefold() if re.fullmatch(_PUBLIC_HANDLE, value) and value.casefold() not in _RESERVED else ""


def published_telegram_username(description: str) -> str:
    contacts = set()
    previous_was_heading = False
    for line in description.splitlines():
        if not line.strip():
            continue
        if _FOOTER_LINE.search(line):
            previous_was_heading = False
            continue
        marker = _CONTACT_LINE.search(line)
        if marker or previous_was_heading:
            contacts.update(filter(None, (telegram_username(match[1]) for match in _MENTION.finditer(line))))
        previous_was_heading = bool(marker and line.rstrip().endswith((":", "↓")))
    return next(iter(contacts)) if len(contacts) == 1 else ""


def valid_telegram_caption(text: str) -> bool:
    return bool(text.strip()) and len(text.encode("utf-16-le", errors="surrogatepass")) // 2 <= TELEGRAM_CAPTION_LIMIT
