"""Isolated Chromium probes for the Meridian user-task matrix. No external API calls."""
import argparse
import json
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def run(ref):
    def asset(name):
        path = f"public/{name}"
        if ref:
            return subprocess.check_output(["git", "show", f"{ref}:{path}"], cwd=ROOT)
        return (ROOT / path).read_bytes()

    assets = {"/" + name: (mime, asset(name)) for name, mime in [
        ("index.html", "text/html"), ("styles.css", "text/css"), ("app.js", "text/javascript")
    ]}

    def route_request(route):
        path = urlparse(route.request.url).path
        if path in assets:
            mime, body = assets[path]
            route.fulfill(body=body, content_type=mime + "; charset=utf-8")
        else:
            route.fulfill(status=204)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.route("**/*", route_request)
        page.add_init_script(path=HERE / "fixture.js")
        page.goto("http://meridian.test/index.html")
        page.wait_for_selector(".timeline-entry", timeout=5000)
        rows = page.evaluate((HERE / "tasks.js").read_text(encoding="utf8"))
        browser.close()
    if len(rows) != 50:
        raise ValueError(len(rows))
    print("|编号|用户|任务及期望|动作|应用内跳转|结果|观察值|")
    print("|---|---|---|---:|---:|---|---|")
    for i, (persona, task, actions, success, observed) in enumerate(rows, 1):
        detail = json.dumps(observed, ensure_ascii=False).replace("|", "／")
        print(f"|{i}|{persona}|{task}|{actions}|0|{'通过' if success else '复核'}|{detail}|")
    print(f"\n通过 {sum(bool(row[3]) for row in rows)}/50。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ref", help="Read public assets from this Git revision")
    run(parser.parse_args().ref)
