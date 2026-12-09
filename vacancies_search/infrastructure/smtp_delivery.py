import os
import smtplib
import ssl
from dataclasses import dataclass, field
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate
from typing import Optional

from vacancies_search.domain.mail import DeliveryError, QueuedMail, is_email_address


@dataclass(frozen=True)
class SmtpSettings:
    host: str
    port: int
    security: str
    username: str
    password: str = field(repr=False)
    sender: str
    fallback_tls_port: Optional[int] = None

    @classmethod
    def from_env(cls):
        host = os.getenv("VACANCIES_SMTP_HOST", "").strip()
        if not host:
            return None
        security = os.getenv("VACANCIES_SMTP_SECURITY", "starttls").lower()
        username = os.getenv("VACANCIES_SMTP_USER", "")
        password = os.getenv("VACANCIES_SMTP_PASSWORD", "")
        sender = (os.getenv("VACANCIES_SMTP_FROM") or username).strip()
        port = int(os.getenv("VACANCIES_SMTP_PORT", "") or (465 if security == "tls" else 587))
        fallback_port = os.getenv("VACANCIES_SMTP_FALLBACK_TLS_PORT", "").strip()
        fallback_tls_port = int(fallback_port) if fallback_port else None
        if security not in {"tls", "starttls"} or not 1 <= port <= 65535:
            raise ValueError("Проверьте порт SMTP и VACANCIES_SMTP_SECURITY (tls или starttls).")
        if fallback_tls_port is not None and not 1 <= fallback_tls_port <= 65535:
            raise ValueError("Проверьте резервный порт SMTP с TLS.")
        if not is_email_address(sender) or not username or not password:
            raise ValueError("Укажите адрес отправителя, SMTP-логин и пароль приложения.")
        return cls(host, port, security, username, password, sender, fallback_tls_port)

    def connect_starttls(self, context: ssl.SSLContext):
        timeout = 5 if self.fallback_tls_port else 15
        try:
            return smtplib.SMTP(self.host, self.port, timeout=timeout), True
        except smtplib.SMTPException:
            raise
        except OSError:
            if self.fallback_tls_port is None:
                raise
            return smtplib.SMTP_SSL(self.host, self.fallback_tls_port, context=context, timeout=15), False

    def send(self, mail: QueuedMail) -> None:
        message = EmailMessage()
        message["From"] = Address(display_name="Артур Тропарев", addr_spec=self.sender)
        message["To"] = mail.recipient
        message["Subject"] = mail.subject
        message["Date"] = formatdate()
        message["Message-ID"] = f"<{mail.id}@{self.sender.rsplit('@', 1)[1]}>"
        message.set_content(mail.body)
        if mail.resume:
            message.add_attachment(mail.resume.content, maintype="application", subtype="pdf", filename=mail.resume.name)

        context = ssl.create_default_context()
        smtp = None
        submitting = False
        try:
            if self.security == "tls":
                smtp = smtplib.SMTP_SSL(self.host, self.port, context=context, timeout=15)
            else:
                smtp, needs_starttls = self.connect_starttls(context)
                if needs_starttls:
                    if self.fallback_tls_port:
                        smtp.sock.settimeout(15)
                    smtp.starttls(context=context)
            smtp.login(self.username, self.password)
            submitting = True
            smtp.send_message(message, from_addr=self.sender, to_addrs=[mail.recipient])
        except smtplib.SMTPAuthenticationError as error:
            raise DeliveryError("failed", "SMTP отклонил логин или пароль.") from error
        except (smtplib.SMTPResponseException, smtplib.SMTPRecipientsRefused) as error:
            raise DeliveryError("failed", "SMTP отклонил отправку.") from error
        except OSError as error:
            if submitting:
                raise DeliveryError("uncertain", "Связь прервалась при отправке. Проверьте ящик отправителя.") from error
            raise DeliveryError("failed", "Не удалось подключиться к SMTP. Проверьте настройки.") from error
        finally:
            if smtp:
                smtp.close()
