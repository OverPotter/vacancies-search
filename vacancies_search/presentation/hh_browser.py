from __future__ import annotations

import json
import re
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

from vacancies_search.domain.mail import DEFAULT_HH_BODY, render_template
from vacancies_search.domain.models import Job


SITES = ("hh.ru", "rabota.by")
PROFILE = Path.home() / ".vacancies-search" / "hh-browser"
APPLIED = re.compile(r"^(Вы откликнулись|Ваш отклик отправлен работодателю|Вы уже откликались на эту вакансию|Резюме доставлено|Отклик отправлен)$")
UNCONFIRMED = "HH не подтвердил отклик. Проверьте раздел «Отклики» на сайте перед повторным запуском."
NO_LETTER_FORM = "HH предложил быстрый отклик без письма или дополнительную анкету. Вакансия пропущена."
LETTER_INPUT = 'textarea[data-qa="vacancy-response-popup-form-letter-input"], [data-qa="vacancy-response-popup-form-letter-input"] textarea'
RESPONSE_ROUTE = re.compile(r"^https://(?:www\.)?(?:hh\.ru|rabota\.by)/applicant/vacancy_response(?:[/?]|$|_)")


class HhVerificationRequired(OSError):
    pass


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


def open_page(page, url, *, wait_until="domcontentloaded"):
    response = page.goto(url, wait_until=wait_until, timeout=30000)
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

    open_page(page, f"https://{site}/account/login?backurl=%2Fapplicant%2Fresumes", wait_until="commit")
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


def captcha_check(page):
    return page.locator('iframe[src*="captcha"], [data-qa*="captcha"]').filter(visible=True).or_(
        page.get_by_text(re.compile(r"^(Пройдите проверку|Подтвердите, что вы не робот|Я не робот)$", re.IGNORECASE)).filter(visible=True),
    ).first


def check_captcha(page, on_verification=None):
    challenge = captcha_check(page)
    if not challenge.is_visible():
        return False
    page.bring_to_front()
    if on_verification is None:
        raise HhVerificationRequired("HH запросил CAPTCHA. Пройдите её в открытом окне Chromium.")

    from playwright.sync_api import Error, TimeoutError

    on_verification(True)
    try:
        challenge.wait_for(state="hidden", timeout=300000)
    except TimeoutError as error:
        raise HhVerificationRequired("HH всё ещё показывает CAPTCHA. Завершите проверку в Chromium и запустите отклики снова.") from error
    except Error as error:
        raise HhVerificationRequired("Окно проверки HH стало недоступно. Откройте его заново из дашборда.") from error
    on_verification(False)
    return True


def wait_for_hh_control(page, control, on_verification, *, timeout):
    while True:
        control.or_(captcha_check(page)).first.wait_for(timeout=timeout)
        if not check_captcha(page, on_verification):
            return


def submit_application(page, url: str, *, letter: str = DEFAULT_HH_BODY, preloaded: bool = False,
                       on_verification=None) -> tuple[Job, bool]:
    site = vacancy_site(url)
    from playwright.sync_api import Error, TimeoutError

    if not preloaded:
        open_page(page, url, wait_until="commit")
    check_captcha(page, on_verification)
    if (urlsplit(page.url).hostname or "").removeprefix("www.") != site:
        raise ValueError("Сайт перенаправил на другой домен. Проверьте вакансию в браузере.")
    if urlsplit(page.url).path.startswith("/account/"):
        raise OSError(f"HH запросил авторизацию. Войдите на {site} через раздел откликов HH.")
    if urlsplit(page.url).path.rstrip("/") != urlsplit(url).path.rstrip("/"):
        raise ValueError("Сайт перенаправил на другую страницу. Проверьте вакансию в браузере.")

    applied = page.get_by_text(APPLIED).filter(visible=True).or_(
        page.locator('[data-qa="vacancy-response-success-standard-notification"]').filter(visible=True),
    ).first
    apply_button = page.locator('[data-qa="vacancy-response-link-top"]').filter(visible=True).first
    signed_out = page.locator('[data-qa~="mainmenu_loginButton"]').filter(visible=True)
    try:
        wait_for_hh_control(page, applied.or_(apply_button).or_(signed_out), on_verification, timeout=30000)
    except TimeoutError as error:
        raise ValueError("Кнопка отклика недоступна. Проверьте вакансию на сайте HH.") from error
    if signed_out.first.is_visible():
        raise OSError(f"HH запросил авторизацию. Войдите на {site} через раздел откликов HH.")

    title = page.locator('[data-qa="vacancy-title"]').first
    company = page.locator('[data-qa="vacancy-company-name"]').first
    job = Job(
        "hh", (" ".join(title.inner_text().split()) if title.count() else "")[:500]
        or f"Вакансия HH №{urlsplit(url).path.strip('/').split('/')[-1]}",
        (" ".join(company.inner_text().split()) if company.count() else "")[:500], url,
    )
    if applied.is_visible():
        print("На эту вакансию уже есть отклик.")
        return job, False

    _, body = render_template({"subject": "", "body": letter}, job)
    body = body.strip()
    if not body:
        raise ValueError("Добавьте сопроводительное письмо для отклика HH.")
    send_requested = False
    confirmed = False
    blocked = False

    def require_letter(route):
        nonlocal blocked
        if route.request.method not in {"POST", "PUT", "PATCH"}:
            route.fallback()
            return
        payload = route.request.post_data or ""
        if send_requested and any(text in payload for text in (
            body, body.replace("\n", "\r\n"), quote_plus(body), quote_plus(body.replace("\n", "\r\n")),
            json.dumps(body)[1:-1], json.dumps(body, ensure_ascii=False)[1:-1],
        )):
            route.fallback()
            return
        blocked = True
        route.abort()

    page.unroute(RESPONSE_ROUTE)
    page.route(RESPONSE_ROUTE, require_letter)
    try:
        apply_button.click(timeout=30000)
        confirm = page.locator('[data-qa="vacancy-response-submit-popup"]').filter(visible=True).first
        field = page.locator(LETTER_INPUT).filter(visible=True).first
        add_letter = page.locator('[data-qa="add-cover-letter"], [data-qa="vacancy-response-letter-toggle"]').filter(visible=True).first
        error_notice = page.locator('[data-qa="vacancy-response-error-notification"]').filter(visible=True).first
        wait_for_hh_control(page, field.or_(add_letter).or_(error_notice), on_verification, timeout=35000)
        if blocked or error_notice.is_visible():
            raise ValueError(NO_LETTER_FORM)
        if add_letter.is_visible() and not field.is_visible():
            add_letter.click()
        field.fill(body)
        if field.input_value() != body:
            raise ValueError("HH не принял полный текст сопроводительного письма.")
        check_captcha(page, on_verification)
        send_requested = True
        confirm.click()
        wait_for_hh_control(page, applied.or_(error_notice), on_verification, timeout=60000)
        if blocked:
            raise ValueError("HH не включил письмо в отклик. Отправка этой вакансии отменена.")
        if not applied.is_visible():
            raise OSError(UNCONFIRMED)
        confirmed = True
    except Error as error:
        verification_completed = check_captcha(page, on_verification)
        if blocked or not send_requested:
            raise ValueError(NO_LETTER_FORM) from error
        if not verification_completed:
            raise OSError(UNCONFIRMED) from error
        try:
            wait_for_hh_control(page, applied, on_verification, timeout=60000)
        except Error as confirmation_error:
            raise OSError(UNCONFIRMED) from confirmation_error
        if blocked:
            raise OSError(UNCONFIRMED) from error
        confirmed = True
    finally:
        send_requested = False
        if confirmed:
            page.unroute(RESPONSE_ROUTE, require_letter)
    print("Сайт подтвердил отклик.")
    return job, True
