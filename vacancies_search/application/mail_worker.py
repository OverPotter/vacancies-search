from datetime import datetime, timezone
from typing import Callable, Optional, Protocol

from vacancies_search.domain.mail import DeliveryError, QueuedMail


class MailQueue(Protocol):
    def claim(self, now: datetime) -> Optional[QueuedMail]: ...
    def finish(self, mail: QueuedMail, status: str, error: str = "") -> None: ...


def deliver_next(store: MailQueue, deliver: Callable[[QueuedMail], None], now: Optional[datetime] = None) -> bool:
    mail = store.claim(now or datetime.now(timezone.utc))
    if mail is None:
        return False
    try:
        deliver(mail)
    except DeliveryError as error:
        store.finish(mail, error.status, str(error))
    except Exception:
        store.finish(mail, "uncertain", "Не удалось подтвердить отправку. Проверьте историю отправителя.")
    else:
        store.finish(mail, "sent")
    return True
