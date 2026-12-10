from dataclasses import dataclass
from typing import Literal


ApplicationChannel = Literal["email", "telegram", "site", "hh", "other"]


@dataclass(frozen=True)
class Application:
    id: int
    vacancy_key: str
    url: str
    title: str
    company: str
    source: str
    channel: ApplicationChannel
    recorded_at: str
    automatic: bool = False
