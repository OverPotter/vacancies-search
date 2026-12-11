from dataclasses import dataclass
import re
from typing import Optional

from .models import Job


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


def render_template(template: dict[str, str], job: Job) -> tuple[str, str]:
    values = {"vacancy": job.title, "company": job.company.strip() or "по подбору персонала"}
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
