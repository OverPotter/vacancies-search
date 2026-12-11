from __future__ import annotations

import re
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from vacancies_search.domain.models import Job


SITES = ("hh.ru", "rabota.by")
PROFILE = Path.home() / ".vacancies-search" / "hh-browser"
APPLIED = re.compile(r"^(Вы откликнулись|Ваш отклик отправлен работодателю|Вы уже откликались на эту вакансию)$")
UNCONFIRMED = "HH не подтвердил отклик. Проверьте раздел «Отклики» на сайте перед повторным запуском."


@contextmanager
def browser_runtime():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise ValueError("Установите Playwright: python3 -m pip install '.[browser]'") from error
    with sync_playwright() as playwright:
        yield playwright


def launch_context(playwright, site, *, headless):
    from playwright.sync_api import Error

    profile = PROFILE / site
    if headless and not profile.is_dir():
        raise ValueError(f"Сначала войдите на {site} через раздел откликов HH.")
    PROFILE.mkdir(mode=0o700, parents=True, exist_ok=True)
    profile.mkdir(mode=0o700, exist_ok=True)
    try:
        return playwright.chromium.launch_persistent_context(profile, headless=headless)
    except Error as error:
        raise OSError("Не удалось запустить Chromium. Проверьте установку командой python3 -m playwright install chromium и закройте другие окна этого профиля.") from error


def context_page(context):
    page = context.pages[0] if context.pages else context.new_page()
    page.set_default_timeout(12000)
    return page


@contextmanager
def browser_errors():
    from playwright.sync_api import Error, TimeoutError

    try:
        yield
    except TimeoutError as error:
        raise OSError("Страница HH не ответила вовремя.") from error
    except Error as error:
        raise OSError("Ошибка при открытии или чтении страницы HH. Проверьте окно Chromium.") from error


@contextmanager
def browser_page(site, *, headless):
    with browser_runtime() as playwright, closing(launch_context(playwright, site, headless=headless)) as context:
        with browser_errors():
            yield context_page(context)


@contextmanager
def dashboard_pages():
    contexts = {}
    with browser_runtime() as playwright:
        @contextmanager
        def page_for(site):
            context = contexts.get(site)
            if context is None:
                context = launch_context(playwright, site, headless=False)
                contexts[site] = context
                context.on("close", lambda _: contexts.pop(site, None))
            with browser_errors():
                yield context_page(context)

        try:
            yield page_for
        finally:
            for context in tuple(contexts.values()):
                context.close()


def open_page(page, url):
    response = page.goto(url, wait_until="domcontentloaded")
    if response and response.status in (404, 410):
        raise ValueError(f"Вакансия недоступна (HTTP {response.status}).")
    if response and response.status >= 400:
        raise OSError(f"Сайт HH вернул HTTP {response.status}.")


def login(site):
    with browser_page(site, headless=False) as page:
        open_page(page, f"https://{site}/account/login?backurl=%2F")
        try:
            input("Войдите на сайт в открывшемся окне, затем нажмите Enter здесь. ")
        except EOFError as error:
            raise ValueError("Запустите вход в интерактивном терминале.") from error
        if urlsplit(page.url).path.startswith("/account/"):
            raise ValueError("Вход ещё не завершён. Повторите команду hh-login.")
    print("Профиль сохранён для следующих откликов.")


def connect_account(page, site: str) -> None:
    from playwright.sync_api import TimeoutError

    open_page(page, f"https://{site}/account/login?backurl=%2Fapplicant%2Fresumes")
    try:
        page.get_by_role("heading", name="Мои резюме", exact=True).wait_for(timeout=300000)
    except TimeoutError as error:
        raise OSError("Вход в HH не завершён. Откройте окно входа ещё раз.") from error


def vacancy_site(url: str) -> str:
    from_site = urlsplit(url)
    site = (from_site.hostname or "").removeprefix("www.")
    if (from_site.scheme != "https" or site not in SITES or from_site.netloc.lower() not in {site, f"www.{site}"}
            or not re.fullmatch(r"/vacancy/[0-9]+/?", from_site.path)):
        raise ValueError("Нужна HTTPS-ссылка на карточку вакансии hh.ru или rabota.by.")
    return site


def send_application(url: str) -> tuple[Job, bool]:
    site = vacancy_site(url)
    with browser_page(site, headless=True) as page:
        return submit_application(page, url)


def submit_application(page, url: str) -> tuple[Job, bool]:
    site = vacancy_site(url)
    from playwright.sync_api import Error, TimeoutError

    open_page(page, url)
    if (urlsplit(page.url).hostname or "").removeprefix("www.") != site:
        raise ValueError("Сайт перенаправил на другой домен. Проверьте вакансию в браузере.")
    if urlsplit(page.url).path.startswith("/account/"):
        raise OSError(f"HH запросил авторизацию. Войдите на {site} через раздел откликов HH.")
    if urlsplit(page.url).path.rstrip("/") != urlsplit(url).path.rstrip("/"):
        raise ValueError("Сайт перенаправил на другую страницу. Проверьте вакансию в браузере.")

    title = page.locator('[data-qa="vacancy-title"]').first
    company = page.locator('[data-qa="vacancy-company-name"]').first
    job = Job(
        "hh", (" ".join(title.inner_text().split()) if title.count() else "")[:500]
        or f"Вакансия HH №{urlsplit(url).path.strip('/').split('/')[-1]}",
        (" ".join(company.inner_text().split()) if company.count() else "")[:500], url,
    )
    applied = page.get_by_text(APPLIED).filter(visible=True)
    apply_button = page.locator('[data-qa="vacancy-response-link-top"]').filter(visible=True)
    signed_out = page.locator('[data-qa~="mainmenu_loginButton"]').filter(visible=True)
    if signed_out.first.is_visible():
        raise OSError(f"HH запросил авторизацию. Войдите на {site} через раздел откликов HH.")
    try:
        applied.or_(apply_button).first.wait_for()
    except TimeoutError as error:
        raise ValueError("Кнопка отклика недоступна. Проверьте вакансию на сайте HH.") from error
    if applied.first.is_visible():
        print("На эту вакансию уже есть отклик.")
        return job, False

    try:
        apply_button.click()
        dialog = page.get_by_role("dialog").filter(has_text="Резюме для отклика", visible=True)
        confirm = dialog.get_by_role("button", name="Откликнуться", exact=True).filter(visible=True)
        applied.or_(confirm).first.wait_for()
        if not applied.first.is_visible():
            confirm.click()
            applied.first.wait_for()
    except Error as error:
        raise OSError(UNCONFIRMED) from error
    print("Сайт подтвердил отклик.")
    return job, True
