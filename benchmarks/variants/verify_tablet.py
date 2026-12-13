"""Check the current working tree against the narrow tablet headline regression."""
from run import FILES, HERE, Thread, ThreadingHTTPServer, Handler
from playwright.sync_api import sync_playwright

for name in ['index.html','app.js','styles.css']:
    FILES['/'+name] = (HERE.parents[1]/'public'/name).read_bytes()
with ThreadingHTTPServer(('127.0.0.1',8794), Handler) as server, sync_playwright() as driver:
    Thread(target=server.serve_forever,daemon=True).start()
    browser = driver.chromium.launch(executable_path='/usr/bin/chromium')
    page = browser.new_page(locale='zh-CN')
    for width in [768,761,820,920,1024]:
        page.set_viewport_size({'width':width,'height':1024})
        page.goto('http://127.0.0.1:8794/')
        page.locator('.hot-copy h3').first.wait_for(timeout=4000)
        page.evaluate("document.fonts.ready")
        lines = page.locator('.hot-copy h3').evaluate_all("""hs=>hs.map(
            h=>Math.round(h.offsetHeight/parseFloat(getComputedStyle(h).lineHeight)))""")
        print(width,lines)
        if width==768:
            page.screenshot(path=HERE/'shots/current-768.jpg',quality=78)
        assert max(lines)<=3, '题目在平板宽度被挤成窄列'
    browser.close()
    server.shutdown()
