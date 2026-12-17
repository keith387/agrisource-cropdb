# Clicks every safe visible button on every tab and records script errors.
# Skips anything that deletes, downloads, prints, imports, signs in, shares or sends.
import asyncio, sys, json, re
from playwright.async_api import async_playwright
URL = sys.argv[1]
SKIP = re.compile(r'delete|remove|clear|reset|download|print|pdf|export|import|sign|back up|backup|restore|copy|send|email|share|install|log ?out|forget|wipe|✕|×|close|packet|pptx|xlsx|csv|png|svg|save', re.I)
async def run():
    errs, clicked = [], 0
    async with async_playwright() as p:
        b = await p.chromium.launch()
        ctx = await b.new_context(viewport={'width': 1440, 'height': 950}, accept_downloads=True)
        pg = await ctx.new_page(); cur = {'v': '', 'b': ''}
        pg.on('pageerror', lambda e: errs.append(f"{cur['v']} [{cur['b']}] {str(e)[:220]}"))
        pg.on('dialog', lambda d: asyncio.ensure_future(d.dismiss()))
        await pg.route('**/*', lambda r: r.abort() if (('cdnjs' in r.request.url or 'supabase-js' in r.request.url or r.request.url.endswith('assets/js/auth.js')) or 'fonts.' in r.request.url) else r.continue_())
        await pg.goto(URL + '#home'); await pg.wait_for_timeout(9000)
        views = await pg.evaluate("""(()=>{const s=document.documentElement.innerHTML;return [...new Set([...s.matchAll(/\\['(#[a-z]+)','[a-z0-9]+','v[A-Za-z]+'/g)].map(x=>x[1]))]})()""")
        for v in views:
            cur['v'] = v
            await pg.evaluate(f"location.hash='{v}'"); await pg.wait_for_timeout(4000)
            n = await pg.evaluate("""(()=>{const sec=[...document.querySelectorAll('section.band')].find(s=>!s.hidden);const B=[...sec.querySelectorAll('button')].filter(b=>b.getClientRects().length&&!b.disabled);B.forEach((b,i)=>b.dataset.qa=i);return B.length})()""")
            for i in range(min(n, 60)):
                el = await pg.query_selector(f'[data-qa="{i}"]')
                if not el: continue
                t = (await el.evaluate("e=>(e.innerText||e.getAttribute('aria-label')||e.title||'').trim()"))[:40]
                if SKIP.search(t) or not await el.is_visible(): continue
                cur['b'] = t
                try:
                    await el.click(timeout=2500); clicked += 1; await pg.wait_for_timeout(500)
                except Exception:
                    pass
                await pg.keyboard.press('Escape')
                if (await pg.evaluate('location.hash')).split('?')[0] != v:
                    await pg.evaluate(f"location.hash='{v}'"); await pg.wait_for_timeout(2500)
                    await pg.evaluate("""(()=>{const sec=[...document.querySelectorAll('section.band')].find(s=>!s.hidden);[...sec.querySelectorAll('button')].filter(b=>b.getClientRects().length&&!b.disabled).forEach((b,i)=>b.dataset.qa=i)})()""")
        await b.close()
    print('clicked', clicked, 'errors', len(errs))
    for e in errs: print('ERR', e)
asyncio.run(run())
