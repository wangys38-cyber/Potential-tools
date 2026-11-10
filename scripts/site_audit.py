# -*- coding: utf-8 -*-
"""全站 UI 审计：45 个页面逐页量「字号 / 横向溢出 / 宽出视口 / 按钮 / console error」。

用法（服务需已在跑）：
    .venv\\Scripts\\python.exe scripts\\site_audit.py --out shot_audit
    .venv\\Scripts\\python.exe scripts\\site_audit.py --out shot_audit --pages /dashboard,/notes
    .venv\\Scripts\\python.exe scripts\\site_audit.py --out shot_audit --no-shots

退出码：0 = 无退化；1 = 有 tiny(<12px) 或 overflowX>0 或页面加载失败。
产物：<out>/audit.json + <out>/<page>.png
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from app import app  # noqa: E402

PAGES = [
    "/dashboard", "/", "/project-assistant", "/excel-analysis", "/excel-weekly",
    "/cr-analysis", "/daily-standup", "/weekly-report", "/knowledge-base",
    "/agent", "/ai-agent", "/alerts", "/multi-monitor", "/mttf-dashboard",
    "/bug-trend", "/test-report", "/release-checklist", "/workspaces",
    "/settings", "/plugins", "/scheduler", "/my-activity", "/data-viz",
    "/log-analyzer", "/label-filter", "/merit", "/teams", "/notes",
    "/noteNB", "/translator", "/md2pdf", "/privacy", "/project-info",
    "/admin/users", "/admin/performance", "/knowledge-graph", "/data-sources",
    "/ai-reports", "/meeting-minutes", "/workflow-editor", "/ai-assistant",
    "/email-assistant", "/hld/", "/3d/network", "/3d/scatter",
]

MEASURE = """() => {
  const vis = el => {
    const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none' && parseFloat(cs.opacity) > 0;
  };
  const own = el => [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim().length > 1);
  let tinyCount = 0, tinySamples = [];
  document.querySelectorAll('body *').forEach(el => {
    if (!vis(el) || !own(el)) return;
    const fs = parseFloat(getComputedStyle(el).fontSize);
    if (fs < 12) { tinyCount++; if (tinySamples.length < 4) tinySamples.push({t: el.textContent.trim().slice(0, 18), fs: fs, tag: el.tagName.toLowerCase(), cls: (el.className || '').toString().slice(0, 30)}); }
  });
  let wide = [];
  document.querySelectorAll('body *').forEach(el => {
    if (!vis(el)) return;
    const r = el.getBoundingClientRect();
    if (r.right > window.innerWidth + 2) wide.push({tag: el.tagName.toLowerCase(), cls: (el.className || '').toString().slice(0, 28), right: Math.round(r.right), t: el.textContent.trim().slice(0, 16)});
  });
  const btns = [...document.querySelectorAll('button, a.btn, .btn, .action-btn')].filter(vis);
  const ghostish = btns.filter(b => getComputedStyle(b).backgroundColor === 'rgba(0, 0, 0, 0)').length;
  return {
    overflowX: Math.max(document.documentElement.scrollWidth - document.documentElement.clientWidth, 0),
    pageH: Math.round(document.body.scrollHeight),
    tiny: tinyCount, tinySamples,
    wide: wide.slice(0, 6), wideCount: wide.length,
    buttons: btns.length, transparentBtns: ghostish,
    h1: (document.querySelector('h1') || {}).textContent || '',
    emptyHint: /暂无|没有数据|空|尚未/.test(document.body.innerText.slice(0, 400))
  };
}"""


def make_session():
    with app.test_client() as c:
        with c.session_transaction() as s:
            s['user_id'] = 1
            s['user_name'] = 'Wang Yongshuo'
            s['last_activity'] = 0
        return c.get_cookie('session').value


def page_name(path):
    return ('root' if path == '/' else path.strip('/').replace('/', '_')) or 'root'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default='.audit', help='输出目录（JSON + 截图）')
    ap.add_argument('--base', default='http://127.0.0.1:5000', help='已运行的服务地址')
    ap.add_argument('--pages', default='', help='逗号分隔的路径，留空=全部 45 页')
    ap.add_argument('--no-shots', action='store_true', help='只测量，不落整页截图')
    ap.add_argument('--wait', type=int, default=900, help='每页等待毫秒')
    args = ap.parse_args()

    pages = [p.strip() for p in args.pages.split(',') if p.strip()] or PAGES
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print('缺 playwright：pip install playwright && playwright install chromium', file=sys.stderr)
        return 2

    cookie = make_session()
    result = {}
    with sync_playwright() as p:
        br = p.chromium.launch()
        ctx = br.new_context(viewport={"width": 1600, "height": 1000}, device_scale_factor=1)
        ctx.add_cookies([{"name": "session", "value": cookie, "domain": "127.0.0.1", "path": "/"}])
        for path in pages:
            name = page_name(path)
            pg = ctx.new_page()
            errs = []
            pg.on("console", lambda m: errs.append(m.text[:80]) if m.type == "error" else None)
            try:
                pg.goto(args.base + path, timeout=25000)
                pg.wait_for_timeout(args.wait)
                d = pg.evaluate(MEASURE)
                d["consoleErrors"] = errs[:3]
                d["title"] = pg.evaluate("() => document.title")
                result[path] = d
                if not args.no_shots:
                    pg.screenshot(path=os.path.join(out, name + ".png"))
            except Exception as e:
                result[path] = {"error": str(e)[:120]}
            finally:
                pg.close()
            print('..', path, flush=True)
        br.close()

    with open(os.path.join(out, 'audit.json'), 'w', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=1)

    failed = [p for p, d in result.items() if 'error' in d]
    tiny = {p: d['tiny'] for p, d in result.items() if d.get('tiny')}
    overflow = {p: d['overflowX'] for p, d in result.items() if d.get('overflowX')}
    wide = {p: d['wideCount'] for p, d in result.items() if d.get('wideCount')}

    print('\n页面 %d ｜ 失败 %d ｜ 小字号 %d 页 ｜ 横向溢出 %d 页 ｜ 宽出视口 %d 页'
          % (len(result), len(failed), len(tiny), len(overflow), len(wide)))
    if tiny:
        print('小字号:', tiny)
    if overflow:
        print('横向溢出:', overflow)
    if wide:
        print('宽出视口:', wide)
    if failed:
        print('加载失败:', failed)
    return 1 if (failed or tiny or overflow) else 0


if __name__ == '__main__':
    sys.exit(main())
