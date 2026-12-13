from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Iterable
from urllib.parse import urlencode, urljoin, urlsplit

from vacancies_search.domain.models import Job, SearchRequest
from vacancies_search.domain.policies import detect_work_mode
from .http import open_url
from .normalization import clean_text, parse_datetime


@dataclass(frozen=True)
class RssSource:
    name: str
    url: str
    remote: bool = False
    search_field: str = ""

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        url = self.url
        if self.search_field and request.keywords:
            separator = "&" if urlsplit(url).query else "?"
            url += separator + urlencode({self.search_field: " ".join(request.keywords)})
        with open_url(url) as response:
            root = ET.parse(response).getroot()
        if _tag(root) not in {"rss", "feed", "rdf"}:
            raise ValueError("ожидалась лента RSS или Atom")
        for item in root.iter():
            if _tag(item) not in {"item", "entry"}:
                continue
            fields = {_tag(child): "".join(child.itertext()) for child in item}
            links = [
                child.attrib.get("href", child.text or "").strip()
                for child in item
                if _tag(child) == "link" and child.attrib.get("rel", "alternate") == "alternate"
            ]
            link = next((value for value in links if value), "")
            title = clean_text(fields.get("title"))
            if not title or not link:
                continue
            company = clean_text(fields.get("author") or fields.get("creator"))
            if self.name == "wwr" and ": " in title:
                company, title = title.split(": ", 1)
            location = clean_text(fields.get("region") or fields.get("location"))
            description = clean_text(
                fields.get("description") or fields.get("summary") or fields.get("content"), keep_mailto=True,
            )
            if self.name == "habr" and title.startswith("Требуется «"):
                name, separator, place = title[len("Требуется «"):].rpartition("»")
                if separator:
                    title = name.strip()
                    if not location:
                        listed_place = re.search(r"»\.\s+([^.!?]+\([^)]+\))\.", description)
                        location = listed_place[1] if listed_place else place.strip(" ()")
            mode = detect_work_mode(f"{title} {location}", self.remote)
            tags = tuple(re.findall(r"#([\w+./-]+)", description)) if self.name == "habr" else ()
            employment = ""
            if self.name == "wwr":
                employment = clean_text(fields.get("type"))
                skills = clean_text(fields.get("skills")).replace(", and ", ", ")
                tags = tuple(skill for skill in skills.split(", ") if skill)
            yield Job(
                source=self.name,
                title=title,
                company=company,
                url=urljoin(self.url, link),
                description=description,
                location=location,
                work_mode=detect_work_mode(description) if mode == "unknown" else mode,
                employment=employment,
                published_at=parse_datetime(fields.get("pubdate") or fields.get("published") or fields.get("date")),
                updated_at=parse_datetime(fields.get("updated")),
                tags=tuple(tag.rstrip(".") for tag in tags),
            )


def _tag(element: ET.Element) -> str:
    return element.tag.rsplit("}", 1)[-1].lower()
