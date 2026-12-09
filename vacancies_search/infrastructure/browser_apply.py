from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from vacancies_search.domain.apply import application_provider


_FIELDS = {
    "greenhouse": {
        "first_name": "#first_name",
        "last_name": "#last_name",
        "email": "#email",
        "phone": "#phone",
        "letter": "#cover_letter-text",
    },
    "lever": {
        "full_name": "form input[name=name]",
        "email": "form input[name=email]",
        "phone": "form input[name=phone]",
        "letter": "form textarea[name=comments]",
    },
    "habr": {
        "phone": "#guest-response #contact_phone",
        "telegram": "#guest-response #telegram",
    },
}
_UPLOAD = {
    "greenhouse": "#resume[type=file]",
    "lever": "form input[type=file][name=resume]",
    "habr": "#guest-response #response_dropzone[type=file], input[type=file][name='response[resumeFile]']",
}
_REQUIRED_INPUTS = {
    "greenhouse": ("first_name", "last_name", "email"),
    "lever": ("full_name", "email"),
    "habr": (),
}
SUPPORTED = tuple(_FIELDS)


@dataclass(frozen=True)
class Candidate:
    first_name: str
    last_name: str
    email: str
    phone: str
    telegram: str
    letter: str
    resume: Path

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


def form_url(url: str, provider: str) -> str:
    parsed = urlsplit(url)
    if provider == "lever" and not parsed.path.rstrip("/").endswith("/apply"):
        return parsed._replace(path=parsed.path.rstrip("/") + "/apply").geturl()
    if provider == "habr":
        return parsed._replace(fragment="guest-response").geturl()
    return url


def fill_form(page, expected_url: str, provider: str, candidate: Candidate) -> list[str]:
    from playwright.sync_api import TimeoutError as BrowserTimeout

    fields = _FIELDS[provider]
    actual, expected = urlsplit(page.url), urlsplit(expected_url)
    if application_provider(page.url) != provider or actual.path.rstrip("/") != expected.path.rstrip("/"):
        raise ValueError("Форма перенаправила на другую вакансию. Проверьте адрес.")
    resume = page.locator(_UPLOAD[provider])
    try:
        resume.first.wait_for(state="attached", timeout=15000)
    except BrowserTimeout as error:
        raise ValueError("На странице нет доступного поля резюме. Проверьте форму в браузере.") from error
    if resume.count() != 1:
        raise ValueError("На странице несколько полей для резюме. Выберите нужное вручную.")

    def fill(name: str) -> bool:
        value = getattr(candidate, name)
        field = page.locator(fields[name])
        if value and field.count() == 1 and field.is_visible() and field.is_editable():
            field.fill(value, timeout=3000)
            return True
        return False

    filled = []
    for name in _REQUIRED_INPUTS[provider]:
        if not fill(name):
            raise ValueError("Ожидаемое поле формы недоступно. Проверьте страницу.")
        filled.append(name)
    if provider == "greenhouse" and candidate.letter and not page.locator(fields["letter"]).count():
        toggle = page.get_by_role("button", name="Enter manually", exact=True)
        for index in range(toggle.count()):
            button = toggle.nth(index)
            if button.is_visible() and button.get_attribute("aria-label") == "Enter manually Cover Letter":
                button.click(timeout=3000)
                break
    for name in fields.keys() - _REQUIRED_INPUTS[provider]:
        if fill(name):
            filled.append(name)
    if provider == "habr" and not ({"phone", "telegram"} & set(filled)):
        raise ValueError("В гостевой форме Хабра укажите телефон или Telegram.")
    resume.set_input_files(str(candidate.resume), timeout=5000)
    return [*filled, "resume"]


def submit_form(page, reviewed_url: str, provider: str) -> None:
    if page.url != reviewed_url:
        raise ValueError("Страница изменилась после заполнения. Проверьте вакансию.")
    form = page.locator(_UPLOAD[provider]).locator("xpath=ancestor::form[1]")
    if form.count() != 1 or not form.evaluate("element => element.reportValidity()"):
        raise ValueError("Заполните обязательные поля и проверьте форму в браузере.")
    captcha = form.locator(
        '[name="g-recaptcha-response"], [name="h-captcha-response"], [name="cf-turnstile-response"]',
    )
    if captcha.count() and not any(captcha.nth(i).input_value() for i in range(captcha.count())):
        raise ValueError("Площадка ожидает CAPTCHA. Пройдите её и нажмите отправку в браузере.")
    button = form.locator('button[type="submit"]:visible, input[type="submit"]:visible')
    if button.count() != 1 or not button.is_enabled():
        raise ValueError("Кнопка отправки недоступна. Проверьте форму в браузере.")
    button.click(timeout=5000)


def run_browser(url: str, provider: str, candidate: Candidate, submit: bool = False) -> int:
    try:
        from playwright.sync_api import Error as BrowserError, sync_playwright
    except ModuleNotFoundError:
        raise ValueError("Установите зависимости браузера: pip install '.[browser]'") from None
    target = form_url(url, provider)
    try:
        with sync_playwright() as runtime:
            browser = runtime.chromium.launch(headless=False)
            page = browser.new_page()
            page.goto(target, wait_until="domcontentloaded", timeout=20000)
            filled = fill_form(page, target, provider, candidate)
            print(f"Заполнено полей: {len(filled)}. Проверьте форму в браузере.")
            if submit:
                reviewed_url = page.url
                try:
                    confirmed = input("Для отправки этого отклика введите «отправить»: ").strip().casefold()
                except EOFError:
                    confirmed = ""
                if confirmed == "отправить":
                    try:
                        submit_form(page, reviewed_url, provider)
                        print("Кнопка отправки нажата. Проверьте подтверждение на сайте.")
                    except ValueError as error:
                        print(error)
                    except BrowserError:
                        print("Не удалось подтвердить действие. Проверьте статус на сайте.")
            else:
                print("Когда форма готова, нажмите отправку в браузере.")
            print("Закройте окно браузера, когда закончите.")
            if not page.is_closed():
                try:
                    page.wait_for_event("close", timeout=0)
                except BrowserError:
                    if browser.is_connected() and not page.is_closed():
                        raise
            if browser.is_connected():
                browser.close()
    except BrowserError as error:
        if "Executable doesn't exist" in str(error):
            raise ValueError("Установите Chromium: python -m playwright install chromium") from None
        raise ValueError("Браузер не смог открыть или заполнить форму.") from None
    return 0
