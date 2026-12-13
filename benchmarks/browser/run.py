"""Run from repo root. No live network or real user profile."""
import argparse
import json
import shutil
from pathlib import Path
from playwright.sync_api import sync_playwright

here = Path(__file__).parent
cli = argparse.ArgumentParser()
cli.add_argument('--public', type=Path, default=Path('public'))
cli.add_argument('--out', type=Path, required=True)
cli.add_argument('--count', type=int, default=10000)
args = cli.parse_args()
args.out.mkdir(parents=True, exist_ok=True)
errors = []
result = dict(count=args.count, seed=7351, errors=errors, widths={})
with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=shutil.which('chromium'))
    page = browser.new_page(viewport=dict(width=390,height=844))
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('console', lambda m: errors.append(m.text) if m.type == 'error' else None)
    def serve(route):
        path = route.request.url.split('?')[0].removeprefix('https://meridian.test/')
        file = (args.public / (path or 'index.html')).resolve()
        if file.is_relative_to(args.public.resolve()) and file.is_file():
            route.fulfill(path=file)
        else:
            route.fulfill(status=204)
    page.route('**/*', serve)
    page.add_init_script(path=here/'fixture.js')
    page.goto('https://meridian.test/')
    try:
        page.wait_for_selector('#eventList h3', timeout=3000)
        for w,h in [(375,812),(390,844),(768,1024),(1440,900),(1920,1080)]:
            page.set_viewport_size(dict(width=w,height=h))
            page.wait_for_timeout(300)
            result['widths'][w] = page.evaluate('document.documentElement.scrollWidth')
            if w in (390,1440):
                page.screenshot(path=args.out/f'{w}.png')
        result['random'] = page.evaluate((here/'run.js').read_text(), dict(seed=result['seed'], count=args.count))
        expected = result['random']['saved'][:]
        if not expected:
            key = page.evaluate("""() => {
                const el = document.querySelector('#eventList [data-favorite-key]');
                el.click();
                return el.dataset.favoriteKey;
            }""")
            expected.append(key)
        page.reload()
        page.wait_for_selector('#eventList h3')
        result['reload'] = sorted(page.evaluate('state.favorites.map(x=>x.favorite_key)')) == sorted(expected)
        page.evaluate("""() => {
          window.race=true;
          document.querySelector("[data-mode=all]").click();
          document.querySelector('#clearFiltersBtn').click();
          document.querySelectorAll('.nav-item')[1].click();
          document.querySelectorAll('.nav-item')[0].click();
        }""")
        page.wait_for_timeout(200)
        result['race'] = page.locator('#eventList h3').count()==4
        page.evaluate("window.fault=true;document.querySelector('[data-mode=selected]').click()")
        page.wait_for_timeout(100)
        result['failure_cleared'] = page.locator('#eventList h3').count()==0
        page.screenshot(path=args.out/'offline.png')
        page.evaluate("window.fault=false;document.querySelector('[data-mode=all]').click()")
        page.wait_for_timeout(100)
        result['recovered'] = page.locator('#eventList h3').count()==4
    except Exception as exc:
        errors.append(str(exc))
        page.screenshot(path=args.out/'failure.png')
        (args.out/'trace.json').write_text(json.dumps(page.evaluate('window.trace||[]')))
    finally:
        (args.out/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
        print(result)
        browser.close()
    if errors or any(v is False for v in result.values()) or any(w<v for w,v in result['widths'].items()):
        raise SystemExit(1)
