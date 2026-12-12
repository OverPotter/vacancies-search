import csv
import json
from dataclasses import asdict, fields
from io import StringIO

from vacancies_search.domain.models import Job, SearchResult


def render_json(result: SearchResult) -> str:
    payload = asdict(result)
    del payload["aliases"]
    payload["jobs"] = [asdict(job) for job in result.jobs]
    return json.dumps(payload, ensure_ascii=False, default=lambda value: value.isoformat(), indent=2) + "\n"


def render_csv(result: SearchResult) -> str:
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=[field.name for field in fields(Job)])
    writer.writeheader()
    for job in result.jobs:
        row = asdict(job)
        row["tags"] = ", ".join(job.tags)
        row["work_modes"] = ", ".join(job.work_modes)
        writer.writerow(row)
    return output.getvalue()


def render_text(result: SearchResult) -> str:
    return "\n".join(f"{job.title} — {job.company} [{job.source}]\n{job.url}" for job in result.jobs) + "\n"
