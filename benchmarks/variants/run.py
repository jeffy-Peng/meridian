"""Run with python benchmarks/variants/run.py [--serve]. No remote calls."""
import json
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlparse, parse_qs

HERE = Path(__file__).resolve().parent
BASE = '48cac8ee3a1c609ab3d86d666697eb06e76381b6'
COMPANIES = [('tencent', '腾讯'), ('openai', 'OpenAI'), ('alibaba', '阿里巴巴')]
SAMPLES = [
    (0, 68, "开发平台", "小程序开发工具更新调试界面", "加入离线日志导出，已有项目无需迁移。"),
    (1, 97, "模型部署", "企业模型首次支持客户自管密钥", "首批面向企业账户开放，个人订阅不受影响。"),
    (2, 84, "云定价", "云端推理按用量计费，取消最低消费", "存量客户下月可切换，首批支持两种规格。"),
    (0, 91, "云定价", "媒体称云服务拟缩减免费额度", "仍未获得官方确认，生效日期未知。"),
    (2, 73, "开发平台", "开发者控制台开放调用轨迹下载", "管理员可按项目导出最近一周的记录。"),
    (1, 78, "开发平台", "批量任务新增失败重试选项", "默认关闭，需在提交任务时启用。"),
    (0, 87, "模型部署", "端侧模型部署工具开放公测", "当前仅支持安卓设备，尚无正式发布计划。"),
    (2, 63, "模型部署", "推理服务新增区域状态页", "可按区域查看端点延迟与故障记录。"),
    (1, 81, "云定价", "批量推理折扣扩展至长文本任务", "仅限非实时任务，实时请求价格不变。"),
]
ITEMS = [dict(id=i, company_id=COMPANIES[c][0], company_name=COMPANIES[c][1], story=story,
              importance_score=score, title=title, summary=summary, is_selected=int(score>=80),
              url=f'http://127.0.0.1:8793/story/{i}', published_at=f'2026-12-13T{18-i}:00:00+08:00',
              decision_state='important_unverified' if i==3 else '', event_label=story)
         for i,(c,score,story,title,summary) in enumerate(SAMPLES)]
OVERVIEW = dict(companies=[dict(id=k, name=n, region='global' if k=='openai' else 'china')
                           for k,n in COMPANIES],filters=dict(event_types=[],source_policy=[]))
FILES = {}
for name in ['index.html','app.js','styles.css']+[f'company-logos/{key}.svg' for key,_ in COMPANIES]:
    FILES['/'+name] = subprocess.check_output(['git','show',BASE+':public/'+name],cwd=HERE.parents[1])
for name, extra in [('app.js','variants.js'), ('styles.css','variants.css')]:
    FILES['/'+name] += b'\n' + (HERE/extra).read_bytes()

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        args = dict(parse_qs(parsed.query))
        if path == '/api/events':
            rows = [item for item in ITEMS if 'company' not in args or
                    item['company_id'] in args['company'][0].split(',')]
            if args.get('mode') == ['selected']:
                rows = [item for item in rows if item['is_selected']]
            if args.get('sort') == ['hot']:
                rows.sort(key=lambda i:-i['importance_score'])
            body = json.dumps(dict(items=rows,pagination=dict(total=len(rows),page=1,
                                    page_size=20,total_pages=1))).encode()
        elif path == '/api/overview':
            body = json.dumps(OVERVIEW).encode()
        elif path.startswith('/story/') and path[7:] in map(str,range(len(ITEMS))):
            body = ('模拟原文 · '+ITEMS[int(path[7:])]['summary']).encode()
        elif path=='/' or path in FILES:
            body = FILES['/index.html' if path=='/' else path]
        else:
            self.send_error(404)
            return
        self.send_response(200)
        mime = {'.css':'text/css','.js':'text/javascript','.svg':'image/svg+xml'}.get(
            Path(path).suffix,'application/json' if path.startswith('/api/') else 'text/html')
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self' 'unsafe-inline'")
        self.end_headers()
        self.wfile.write(body)


def run():
    from playwright.sync_api import sync_playwright
    results = []
    shots = HERE/'shots'
    shots.mkdir(exist_ok=True)
    with sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path='/usr/bin/chromium')
        for w,h in [(375,812),(390,844),(768,1024),(1440,900),(1920,1080)]:
            for v in 'OABCDE':
                page = browser.new_page(viewport={'width':w,'height':h}, locale='zh-CN')
                page.set_default_timeout(3000)
                errors = []
                page.on('pageerror',lambda err:errors.append(str(err)))
                page.goto(f'http://127.0.0.1:8793/?v={v}')
                page.wait_for_function('document.querySelectorAll("#eventList h3 a").length===9')
                page.evaluate('document.fonts.ready')
                page.screenshot(path=shots/f'{v}-{w}.jpg',quality=78)
                stats = page.evaluate("""() => {
                    const titles = [...document.querySelectorAll('h3 a[data-event-read-key]')];
                    const visible = titles.filter(a=>{
                      const b=a.getBoundingClientRect();
                      return b.height>0 && b.top>=0 && b.bottom<=innerHeight && b.left>=0 && b.right<=innerWidth;
                    });
                    return {titles:new Set(visible.map(a=>a.href)).size,
                            lead:visible.some(a=>a.href.endsWith('/story/1')),
                            overflow:document.documentElement.scrollWidth-innerWidth,
                            height:document.documentElement.scrollHeight};
                }""")
                lead = page.locator('#eventList a[href$="/story/1"]')
                with page.expect_popup() as popup:
                    lead.click()
                assert '模拟原文' in popup.value.locator('body').inner_text()
                popup.value.close()
                star = page.locator('#eventList [data-favorite-key]').first
                star.click()
                assert star.get_attribute('aria-pressed')=='true'
                clicks = 1
                if page.locator('body.sidebar-collapsed').count():
                    page.locator('#sidebarToggle').click()
                    clicks += 1
                page.locator('#companyNav button').filter(has_text='腾讯').click()
                page.wait_for_function('document.querySelectorAll("#eventList h3 a").length===3')
                assert set(page.locator('#eventList h3 a').all_text_contents())=={
                    i['title'] for i in ITEMS if i['company_id']=='tencent'}
                assert not errors, errors
                results.append(dict(variant=v,width=w,height_px=h,company_clicks=clicks,**stats))
                page.close()
                print(v,w,stats,flush=True)
        browser.close()
    (HERE/'results.json').write_text(json.dumps(results,indent=2)+'\n')

if __name__=='__main__':
    with ThreadingHTTPServer(('127.0.0.1',8793), Handler) as server:
        if '--serve' in sys.argv:
            server.serve_forever()
        else:
            Thread(target=server.serve_forever,daemon=True).start()
            try:
                run()
            finally:
                server.shutdown()
