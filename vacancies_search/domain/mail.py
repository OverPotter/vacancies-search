from dataclasses import dataclass
import re
from typing import Literal, Optional

from .models import Job


ApplicationLanguage = Literal["ru", "en"]

DEFAULT_SUBJECT = "Отклик на вакансию «{vacancy}»"
DEFAULT_BODY = """Здравствуйте, команда {company}!

Меня зовут Артур Тропарев. Хочу откликнуться на вакансию «{vacancy}».

Прикрепляю резюме с описанием моего опыта и проектов. Буду рад обсудить задачи вашей команды и рассказать, как могу помочь.

Спасибо, что рассмотрели мой отклик.

С уважением,
Артур Тропарев"""
DEFAULT_TELEGRAM_BODY = """Добрый день!

Пишу вам по поводу открытой вакансии «{vacancy}».

Прикрепляю резюме с описанием моего опыта и проектов. Буду рад обсудить задачи вашей команды и рассказать, как могу помочь.

Спасибо, что рассмотрели мой отклик.

С уважением,
Артур"""

EN_SUBJECT = "Application for {vacancy}"
EN_BODY = """Dear {company} team,

My name is Artur Troparev, and I would like to apply for the {vacancy} role.

I’ve attached my resume with details about my experience and projects. I’d be glad to discuss your team’s needs and how I could contribute.

Thank you for considering my application.

Best regards,
Artur Troparev"""
EN_TELEGRAM_BODY = """Hello!

I’m reaching out about the {vacancy} opening.

I’ve attached my resume with details about my experience and projects. I’d be glad to discuss your team’s needs and how I could contribute.

Thank you for considering my application.

Best regards,
Artur"""

DEFAULT_HH_BODY = """Здравствуйте!

Хочу откликнуться на вакансию «{vacancy}». Я Senior Python Developer. Разрабатываю и поддерживаю серверные сервисы на Python, проектирую API и интеграции, работаю с PostgreSQL и очередями. В проектах отвечал за фичи от технического проектирования до запуска и поддержки в production.

Буду рад обсудить задачи вашей команды и рассказать подробнее о подходящих проектах.

С уважением,
Артур Тропарев"""

_ADDRESS = r"[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+"
_CONTACT = re.compile(
    r"\bрезюме\b|\bдля отклика\b|\bотклик(?:айтесь|нуться|и)\b|\b(?:контакты?|почта)\s*:|"
    r"\b(?:apply|cv|résumé|resume)\b|\b(?:applications?|e-?mail(?:\s+contact)?)\s*:",
    re.IGNORECASE,
)
_UNRELATED = re.compile(r"privacy|accommodations?|support|unsubscribe|noreply|no-reply|"
                        r"конфиденциальност|поддержк|отпис", re.IGNORECASE)
_LANGUAGE_NOISE = re.compile(r"https?://\S+|\S+@\S+|(?<!\w)[#@]\w+", re.IGNORECASE)
_CYRILLIC = re.compile(r"[\u0400-\u052f]")
_NON_RUSSIAN = re.compile(r"[іїєґўјљњћџђѓќѕәіңғүұқөһ]", re.IGNORECASE)
_RUSSIAN_ROLE = re.compile(r"(?:разработчик|инженер|аналитик|архитектор|тестировщик|программист|администратор)\w*")
_FOREIGN_WORDS = {"вимоги", "досвід", "розробник", "прапануем", "распрацоўшчык", "търсим", "изисквания"}


def application_language(job: Job) -> ApplicationLanguage:
    description = re.findall(r"[^\W\d_]+", _LANGUAGE_NOISE.sub(" ", job.description).casefold())
    if len(description) >= 4 or any(_CYRILLIC.search(word) for word in description):
        words = description
    else:
        words = re.findall(r"[^\W\d_]+", _LANGUAGE_NOISE.sub(" ", job.title).casefold())
        if any(_RUSSIAN_ROLE.fullmatch(word) for word in words) and not any(_NON_RUSSIAN.search(word) for word in words):
            return "ru"
    cyrillic = [word for word in words if _CYRILLIC.search(word)]
    foreign = [word for word in cyrillic if word in _FOREIGN_WORDS or _NON_RUSSIAN.search(word)]
    if cyrillic and len(cyrillic) * 2 >= len(words) and len(foreign) * 4 < len(cyrillic):
        return "ru"
    return "en"


def default_template(channel: str, language: ApplicationLanguage) -> dict[str, str]:
    if language == "en":
        return {"subject": EN_SUBJECT, "body": EN_TELEGRAM_BODY if channel == "telegram" else EN_BODY}
    return {"subject": DEFAULT_SUBJECT, "body": DEFAULT_TELEGRAM_BODY if channel == "telegram" else DEFAULT_BODY}


def published_recipient(job: Job) -> str:
    explicit = job.application_email.strip()
    if is_email_address(explicit) and not _UNRELATED.search(explicit):
        return explicit
    contacts = {}
    for match in re.finditer(_ADDRESS, job.description):
        prefix = job.description[max(0, match.start() - 115):match.start()].rstrip()
        prefix = re.split(r"[!?;\n]|\.\s", prefix)[-1]
        address = match.group()
        if is_email_address(address) and _CONTACT.search(prefix) and not _UNRELATED.search(prefix + address):
            contacts.setdefault(address.casefold(), address)
    return next(iter(contacts.values())) if len(contacts) == 1 else ""


def render_template(template: dict[str, str], job: Job, language: ApplicationLanguage = "ru") -> tuple[str, str]:
    company = job.company.strip() or ("hiring" if language == "en" else "по подбору персонала")
    values = {"vacancy": job.title, "company": company}
    subject, body = (re.sub(r"\{(vacancy|company)\}", lambda match: values[match[1]], template[key])
                     for key in ("subject", "body"))
    return " ".join(subject.split()), body


@dataclass(frozen=True)
class Resume:
    name: str
    content: bytes


@dataclass(frozen=True)
class MailDraft:
    job: Job
    recipient: str
    subject: str
    body: str
    channel: str = ""
    resume_id: Optional[int] = None


def is_email_address(value: str) -> bool:
    return len(value) <= 254 and bool(re.fullmatch(_ADDRESS, value))


class DeliveryError(Exception):
    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class QueuedMail:
    id: str
    vacancy_key: str
    url: str
    title: str
    company: str
    source: str
    recipient: str
    subject: str
    body: str
    send_at: str
    status: str
    updated_at: str
    error: str
    resume: Optional[Resume] = None
    channel: str = "email"
    recipient_id: Optional[int] = None
