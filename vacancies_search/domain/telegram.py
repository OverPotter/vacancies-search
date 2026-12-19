import re
from urllib.parse import parse_qs, urlsplit


TELEGRAM_CAPTION_LIMIT = 1024
TELEGRAM_BOT_APPLICATION = "Откройте ссылку отклика в Telegram, нажмите Start и заполните анкету бота."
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
    r"(?<![\w@])(?:https://(?:t\.me|telegram\.me)/" + _PUBLIC_HANDLE + r"(?![\w/]|\s*\.[\w])"
    r"(?:\?[^\s<>()\[\]<>\"'«»]*)?|@" + _PUBLIC_HANDLE + r"(?![\w/]|\s*\.[\w]))",
    re.I,
)
_SENTENCE_BREAK = re.compile(r"(?<=[.!?;])\s+")
_OTHER_NETWORK = re.compile(r"\b(?:instagram|linkedin|facebook|twitter|tiktok|instagram\.com|x\.com)\b", re.I)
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


def telegram_contact_url(value: str) -> str:
    handle = telegram_username(value)
    if not handle:
        return ""
    params = parse_qs(urlsplit(value.strip()).query, keep_blank_values=True)
    start = params.get("start", [])
    if len(start) == 1 and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", start[0]):
        return f"https://t.me/{handle}?start={start[0]}"
    return f"https://t.me/{handle}"


def telegram_manual_contact(value: str) -> bool:
    url = telegram_contact_url(value)
    return bool(url and (urlsplit(url).query or telegram_username(url).endswith("bot")))


def published_telegram_url(description: str) -> str:
    contacts = {}
    previous_was_heading = False
    for raw in description.splitlines():
        for line in _SENTENCE_BREAK.split(raw):
            if not line.strip():
                continue
            if _FOOTER_LINE.search(line):
                previous_was_heading = False
                continue
            marker = _CONTACT_LINE.search(line)
            if not marker and re.search(r"(?i)telegram\s*:", line):
                marker = re.search(r"telegram\s*:", line)
            if re.search(r"(?i)telegram\s*:", line):
                for value in _MENTION.findall(line):
                    if url := telegram_contact_url(value):
                        contacts[telegram_username(url)] = url
                previous_was_heading = False
                continue
            if marker or previous_was_heading:
                for match in _MENTION.finditer(line):
                    value = match[0].rstrip(".,!;")
                    if value.startswith("@"):
                        prefix = line[max(0, match.start() - 96):match.start()]
                        if _OTHER_NETWORK.search(prefix) or not (
                                previous_was_heading or _CONTACT_LINE.search(prefix) or
                                re.search(r"(?i)telegram\s*:", line)):
                            continue
                    if url := telegram_contact_url(value):
                        handle = telegram_username(url)
                        if handle not in contacts or urlsplit(url).query:
                            contacts[handle] = url
            previous_was_heading = bool(marker and line.rstrip().endswith((":", "↓")))
    return next(iter(contacts.values())) if len(contacts) == 1 else ""


def published_telegram_username(description: str) -> str:
    return telegram_username(published_telegram_url(description))


def valid_telegram_caption(text: str) -> bool:
    return bool(text.strip()) and len(text.encode("utf-16-le", errors="surrogatepass")) // 2 <= TELEGRAM_CAPTION_LIMIT
