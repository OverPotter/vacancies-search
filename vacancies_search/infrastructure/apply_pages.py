from __future__ import annotations

import json
import re
from dataclasses import replace
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from vacancies_search.domain.apply import ApplyOptions, application_provider, https_url
from vacancies_search.domain.mail import published_recipient
from vacancies_search.domain.models import Job
from vacancies_search.domain.telegram import published_telegram_url, telegram_contact_url
from .http import USER_AGENT
from .normalization import mailto_address


_PUBLIC_PATHS = {
    "www.python.org": r"/jobs/[0-9]+/?",
    "python.org": r"/jobs/[0-9]+/?",
    "hh.ru": r"/vacancy/[0-9]+/?",
    "api.hh.ru": r"/vacancies/[0-9]+/?",
    "career.habr.com": r"/vacancies/[0-9]+/?",
    "remoteok.com": r"/(?:remote-jobs/[^/]+|l/[0-9]+)/?",
    "www.arbeitnow.com": r"/jobs/companies/[^/]+/[^/]+(?:/apply)?/?",
    "arbeitnow.com": r"/jobs/companies/[^/]+/[^/]+(?:/apply)?/?",
    "weworkremotely.com": r"/remote-jobs/[^/]+(?:/apply)?/?",
    "himalayas.app": r"/companies/[^/]+/jobs/[^/]+/?",
    "jobicy.com": r"/jobs/[^/]+/?",
    "remotive.com": r"/remote(?:-jobs|/jobs)/[^/]+/[^/]+/?",
    "freelancehunt.com": r"/project/[^/]+/[0-9]+\.html",
    "freelance.ru": r"/task/view/[0-9]+/?",
    "www.guru.com": r"/jobs/[^/]+/[0-9]+/?",
}
_APPLY_LABEL = re.compile(
    r"^(?:apply(?:\s+(?:now|here|for\s+this\s+(?:job|position)|on\s+company\s+site))?"
    r"|откликнуться(?:\s+(?:на\s+вакансию|сюда|здесь|тут|в\s+telegram))?"
    r"|отправить\s+резюме|submit\s+(?:your\s+)?application)[\s!→↗.]*$",
    re.I,
)
_APPLICATION_HEADING = re.compile(
    r"^(?:how\s+to\s+apply|application\s+instructions|contact\s+info|как\s+откликнуться|контакты\s+для\s+отклика)\b",
    re.I,
)
_REDIRECTS = {301, 302, 303, 307, 308}
_MAX_PAGE_BYTES = 2_500_000


def supported_page(url: str) -> bool:
    if not https_url(url):
        return False
    parsed = urlsplit(url)
    return bool(application_provider(url) or re.fullmatch(_PUBLIC_PATHS.get(parsed.hostname, r"(?!)"), parsed.path))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def read_public_page(url: str) -> tuple[str, str, str]:
    opener = build_opener(NoRedirect())
    for _ in range(3):
        if not supported_page(url):
            return url, "", ""
        request = Request(url, headers={
            "User-Agent": USER_AGENT, "HH-User-Agent": USER_AGENT,
            "Accept": "text/html, application/json",
        })
        try:
            with opener.open(request, timeout=4) as response:
                mime = response.headers.get_content_type()
                if mime not in {"text/html", "application/json"}:
                    raise ValueError("Unexpected content type")
                charset = response.headers.get_content_charset() or "utf-8"
                raw = response.read(_MAX_PAGE_BYTES + 1)
                if len(raw) > _MAX_PAGE_BYTES:
                    raise ValueError("Public vacancy page too large")
                return url, mime, raw.decode(charset, errors="replace")
        except HTTPError as error:
            destination = error.headers.get("Location")
            if error.code not in _REDIRECTS or not destination:
                error.close()
                raise
            url = urljoin(url, destination)
            error.close()
    raise ValueError("Too many redirects")


class ApplyLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.text: list[str] = []
        self.links: list[tuple[str, str, str]] = []
        self._ignored = ""
        self._link = None
        self._heading_start = None
        self._contact_section = False
        self.guest_form = False

    def handle_starttag(self, tag, attrs):
        if self._ignored:
            return
        if tag in {"script", "style", "footer", "nav", "noscript"}:
            self._ignored = tag
        if tag in {"br", "p", "li", "h2", "h3"}:
            self.text.append("\n")
        if tag in {"h2", "h3", "h4"}:
            self._heading_start = len(self.text)
        attributes = dict(attrs)
        if attributes.get("id") == "guest-response":
            self.guest_form = True
        if tag == "a":
            self._link = (
                attributes.get("href") or "",
                attributes.get("aria-label") or attributes.get("title") or "",
                len(self.text),
            )

    def handle_data(self, data):
        if not self._ignored:
            self.text.append(re.sub(r"\s+", " ", data))

    def handle_endtag(self, tag):
        if self._ignored:
            if self._ignored == tag:
                self._ignored = ""
            return
        if tag == "a" and self._link:
            href, accessible_name, start = self._link
            label = " ".join("".join(self.text[start:]).split())
            self.links.append((href, label, accessible_name))
            address = mailto_address(href)
            if address and address.casefold() not in label.casefold():
                self.text.append(f" ({address})")
            if address and (_APPLY_LABEL.fullmatch(label) or _APPLY_LABEL.fullmatch(accessible_name)
                            or self._contact_section):
                self.text.append(f"\nApply: {address}\n")
            if href.startswith(("https://t.me/", "https://telegram.me/")) and (contact := telegram_contact_url(href)):
                self.text.append(f" ({contact})")
                if _APPLY_LABEL.fullmatch(label) or _APPLY_LABEL.fullmatch(accessible_name) or self._contact_section:
                    self.text.append(f"\nКонтакт: {contact}\n")
            self._link = None
        if tag in {"h2", "h3", "h4"} and self._heading_start is not None:
            heading = " ".join("".join(self.text[self._heading_start:]).split())
            self._contact_section = bool(_APPLICATION_HEADING.match(heading))
            self._heading_start = None
        if tag in {"p", "li", "h2", "h3"}:
            self.text.append("\n")


def direct_options(job: Job) -> ApplyOptions:
    advertised_url = https_url(job.apply_url)
    telegram_url = published_telegram_url(job.description)
    if advertised_url.startswith(("https://t.me/", "https://telegram.me/")):
        if contact := telegram_contact_url(advertised_url):
            telegram_url = contact
            advertised_url = ""
    email = published_recipient(job)
    if not email and job.apply_url.lower().startswith("mailto:"):
        email = published_recipient(replace(job, application_email=mailto_address(job.apply_url)))
    return ApplyOptions(email=email, site_url=advertised_url or https_url(job.url), telegram_url=telegram_url)


def inspect_html(job: Job, url: str, html: str) -> ApplyOptions:
    base = direct_options(job)
    page = ApplyLinks()
    page.feed(html)
    description = re.sub(r"[ \t]+", " ", "".join(page.text))
    parsed = urlsplit(url)
    if parsed.hostname in {"python.org", "www.python.org"}:
        description = re.sub(r"(?i)jobs@python\.org", "", description)
    page_options = direct_options(replace(job, description=description))
    apply_links = []
    for href, label, accessible_name in page.links:
        if not href or not (_APPLY_LABEL.fullmatch(label) or _APPLY_LABEL.fullmatch(accessible_name)):
            continue
        target = https_url(urljoin(url, href))
        if target and target != url:
            path = urlsplit(target)
            same_post = path.path.rstrip("/") == parsed.path.rstrip("/") or path.path.startswith(
                parsed.path.rstrip("/") + "/",
            )
            if same_post or path.hostname != parsed.hostname or (
                path.hostname == "remoteok.com" and re.fullmatch(r"/l/[0-9]+/?", path.path)
            ):
                apply_links.append(target)
    apply_links = list(dict.fromkeys(apply_links))
    telegram_links = [telegram_contact_url(link) for link in apply_links
                      if urlsplit(link).hostname in {"t.me", "telegram.me"}]
    apply_links = [link for link in apply_links if urlsplit(link).hostname not in {"t.me", "telegram.me"}]
    target = ""
    if parsed.hostname == "career.habr.com" and page.guest_form:
        target = urljoin(url, "#guest-response")
    hosted_forms = [link for link in apply_links if application_provider(link)]
    if not target and len(hosted_forms) == 1:
        target = hosted_forms[0]
    if not target and len(apply_links) == 1:
        target = apply_links[0]
    verified_contacts = set(filter(None, telegram_links))
    telegram_url = (next(iter(verified_contacts)) if len(verified_contacts) == 1 else
                    page_options.telegram_url or base.telegram_url)
    advertised = https_url(job.apply_url)
    if advertised == job.url or (advertised and urlsplit(advertised).hostname in {"t.me", "telegram.me"}):
        advertised = ""
    return ApplyOptions(
        email=base.email or page_options.email,
        site_url=advertised or target or base.site_url,
        telegram_url=telegram_url,
        status="checked",
    )


def inspect_page(job: Job) -> ApplyOptions:
    base = direct_options(job)
    if base.email:
        return replace(base, status="listed")
    if not supported_page(job.url):
        return base
    url = job.url
    host = urlsplit(url).hostname
    if host == "hh.ru":
        url = "https://api.hh.ru/vacancies/" + urlsplit(url).path.strip("/").split("/")[-1]
    try:
        try:
            location, mime, text = read_public_page(url)
        except HTTPError as error:
            if host != "hh.ru" or error.code not in {401, 403, 404}:
                raise
            error.close()
            location, mime, text = read_public_page(job.url)
        if mime == "application/json" and host == "hh.ru":
            data = json.loads(text)
            details = replace(job, description="", application_email=(data.get("contacts") or {}).get("email") or "",
                              apply_url=data.get("apply_alternate_url") or job.apply_url)
            result = inspect_html(details, job.url, str(data.get("description") or ""))
            return replace(result, email=direct_options(details).email or result.email,
                           telegram_url=base.telegram_url or result.telegram_url)
        if not mime:
            if urlsplit(location).hostname in {"hh.ru", "api.hh.ru"}:
                return replace(base, status="unavailable")
            return replace(base, site_url=https_url(location) or base.site_url, status="checked")
        result = inspect_html(job, location, text)
        target = result.site_url
        if (target == location or application_provider(target) or not supported_page(target)
                or urlsplit(target).hostname != urlsplit(location).hostname):
            return result
        try:
            target, mime, text = read_public_page(target)
            if mime == "text/html":
                return inspect_html(replace(job, apply_url="", application_email=result.email), target, text)
            if not mime:
                address = mailto_address(target)
                email = published_recipient(replace(job, application_email=address)) if address else ""
                return replace(result, email=result.email or email, site_url=https_url(target) or result.site_url)
        except (OSError, ValueError, LookupError):
            pass
        return result
    except (OSError, URLError, ValueError, LookupError):
        return replace(base, status="unavailable")
