import argparse
import fcntl
import json
import os
import plistlib
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from time import sleep
from urllib.request import Request, urlopen

from .cli import dashboard_url, record_hh_application
from .hh_browser import connect_account, dashboard_pages, submit_application, vacancy_site


ENV_PATH = Path(".env")
TOKEN_PREFIX = "HH_WORKER_TOKEN="
CACHE = Path(".cache")


def worker_token(lines):
    return next((line[len(TOKEN_PREFIX):].strip() for line in reversed(lines) if line.startswith(TOKEN_PREFIX)), "")


def ensure_worker_token():
    lines = ENV_PATH.read_text().splitlines() if ENV_PATH.exists() else []
    if worker_token(lines):
        return
    with ENV_PATH.open("a") as output:
        output.write(f"\n{TOKEN_PREFIX}{token_urlsafe(32)}\n")
    ENV_PATH.chmod(0o600)


def launch_agent(dashboard=None):
    project = Path.cwd()
    label = "vacancies-search.hh-worker." + sha256(os.fsencode(project)).hexdigest()[:12]
    domain = f"gui/{os.getuid()}"
    service = f"{domain}/{label}"
    loaded = subprocess.run(["launchctl", "print", service], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL).returncode == 0
    if dashboard is None:
        if loaded:
            subprocess.run(["launchctl", "bootout", service], check=True)
        return

    CACHE.mkdir(exist_ok=True)
    log = str(project / CACHE / "hh-worker.log")
    config = plistlib.dumps({
        "Label": label,
        "ProgramArguments": [sys.executable, "-m", "vacancies_search.presentation.hh_worker", "--dashboard", dashboard],
        "WorkingDirectory": str(project),
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": log,
        "StandardErrorPath": log,
    })
    plist = project / CACHE / (label + ".plist")
    if loaded and plist.exists() and plist.read_bytes() == config:
        return
    if loaded:
        subprocess.run(["launchctl", "bootout", service], check=True)
    plist.write_bytes(config)
    subprocess.run(["launchctl", "bootstrap", domain, str(plist)], check=True)


def process(task, dashboard, update, page_for):
    sent = 0
    processed = skipped = task.get("skipped", 0)
    try:
        if task["kind"] == "connect":
            site = task["site"]
            with page_for(site) as page:
                connect_account(page, site)
        else:
            sites = {}
            for url in task["urls"]:
                sites.setdefault(vacancy_site(url), []).append(url)
            for site, urls in sites.items():
                with page_for(site) as page:
                    for url in urls:
                        update("running", sent, skipped, processed)
                        try:
                            job, automatic = submit_application(page, url)
                        except ValueError:
                            skipped += 1
                        else:
                            sent += automatic
                            skipped += not automatic
                            record_hh_application(dashboard, job, automatic)
                        processed += 1
                        update("running", sent, skipped, processed)
        outcome = ("done", sent, skipped, processed)
    except (OSError, ValueError) as error:
        outcome = ("failed", sent, skipped, processed, str(error)[:500])
    update(*outcome)


def run(dashboard, token):
    endpoint = dashboard + "/api/hh/batch/worker/"

    def request(method, path, payload=None):
        body = json.dumps(payload).encode() if payload is not None else None
        req = Request(endpoint + path, method=method, data=body, headers={
            "Authorization": f"Bearer {token}", "Content-Type": "application/json",
        })
        with urlopen(req, timeout=10) as response:
            return json.load(response)

    with dashboard_pages() as page_for:
        while True:
            try:
                task = request("POST", "claim")
                if task:
                    def update(state, sent, skipped, processed, error=""):
                        request("PUT", task["id"], dict(
                            state=state, sent=sent, skipped=skipped, processed=processed, error=error,
                        ))

                    process(task, dashboard, update, page_for)
            except OSError as error:
                print(f"Связь с дашбордом HH: {error}", flush=True)
            sleep(2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dashboard")
    parser.add_argument("--launch-agent", choices=("start", "stop"))
    args = parser.parse_args()
    if args.launch_agent == "stop":
        launch_agent()
        raise SystemExit(0)
    if not args.dashboard:
        parser.error("--dashboard is required")
    dashboard = dashboard_url(args.dashboard)
    if args.launch_agent == "start":
        launch_agent(dashboard)
        raise SystemExit(0)
    token = worker_token(ENV_PATH.read_text().splitlines())
    if not token:
        raise SystemExit("Запустите дашборд через make up, чтобы настроить обработчик HH.")
    CACHE.mkdir(exist_ok=True)
    with (CACHE / "hh-worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit(0)
        run(dashboard, token)
