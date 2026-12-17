# Full QA sweep of the Crop Insurance Master Database.
# Usage: python3 qa_sweep.py http://localhost:8765/ out.json
# Checks every tab at desktop and phone width: script errors, broken text, unlabeled controls,
# sideways overflow, empty tables, dead links; then exercises every dropdown on each tab.
import asyncio, sys, json, re
from playwright.async_api import async_playwright

URL = sys.argv[1]
OUT = sys.argv[2] if len(sys.argv) > 2 else 'qa_report.json'
QUICK = '--quick' in sys.argv

SCAN = r"""(()=>{
 const vis=e=>{if(!e||!e.getClientRects().length)return false;const cs=getComputedStyle(e);return cs.visibility!=='hidden'&&cs.display!=='none'};
 const sec=[...document.querySelectorAll('section.band')].find(s=>!s.hidden);if(!sec)return{err:'no visible section'};
 const R={id:sec.id,bad:[],brit:[],unl:[],empty:[],links:[],over:[],words:[]};
 const txt=sec.innerText;
 const badRe=/(^|[^A-Za-z])(undefined|NaN|Infinity|\[object [A-Za-z]+\]|null)(?![A-Za-z])/g;let m;
 for(const line of txt.split('\n')){badRe.lastIndex=0;if((m=badRe.exec(line))&&!/null hypothesis/i.test(line))R.bad.push(line.trim().slice(0,160))}
 const brit=/\b(colour|colours|coloured|favourite|organis|analys(e|ed|ing)\b|behaviour|centre|licence|optimis|summaris|prioritis|recognis|minimis|maximis|catalogue|cheque|programme|grey)\w*/gi;
 for(const line of txt.split('\n')){const b=line.match(brit);if(b)R.brit.push(b.join(',')+' :: '+line.trim().slice(0,120))}
 const W=new Set();for(const w of txt.match(/[A-Za-z][A-Za-z'’]{2,}/g)||[])W.add(w.replace(/[’']s$/,''));R.words=[...W];
 for(const e of sec.querySelectorAll('button,select,input:not([type=hidden]),textarea,[role=button]')){if(!vis(e))continue;
  const name=(e.getAttribute('aria-label')||e.title||e.innerText||e.textContent||e.value&&e.type==='button'&&e.value||'').trim();let lab=name;
  if(!lab&&e.id){const l=document.querySelector(`label[for="${e.id}"]`);if(l)lab=l.innerText.trim()}
  if(!lab){const l=e.closest('label');if(l)lab=(l.innerText||l.textContent).trim()}
  if(!lab&&e.placeholder)lab=e.placeholder;
  if(!lab)R.unl.push(e.outerHTML.slice(0,140))}
 for(const t of sec.querySelectorAll('table')){if(!vis(t))continue;const rows=[...(t.tBodies[0]?.rows||[])].filter(r=>r.style.display!=='none');if(!rows.length&&t.tHead)R.empty.push((t.id||t.className||'table')+' :: '+(t.closest('div,section')?.querySelector('h2,h3')?.innerText||'').slice(0,80))}
 const ids=new Set([...document.querySelectorAll('[id]')].map(e=>e.id));
 for(const a of sec.querySelectorAll('a[href^="#"]')){const h=a.getAttribute('href').split('?')[0];if(h==='#'||h.length<2)continue;if(!ids.has(h.slice(1))&&!window.__VIEWS?.includes(h))R.links.push(h+' :: '+a.innerText.trim().slice(0,60))}
 const W0=document.documentElement.clientWidth;if(document.documentElement.scrollWidth>W0+2)R.over.push('page scrolls sideways: '+document.documentElement.scrollWidth+' > '+W0);
 for(const e of sec.querySelectorAll('*')){if(!vis(e))continue;const r=e.getBoundingClientRect();if(r.width>0&&r.right>W0+4&&!e.closest('.scroll,.tblwrap,[style*="overflow"],svg,.mapbox,.chartwrap,table,pre')){const cs=getComputedStyle(e.parentElement);if(/auto|scroll|hidden/.test(cs.overflowX))continue;R.over.push(e.tagName.toLowerCase()+(e.id?'#'+e.id:'')+'.'+String(e.className).split(' ')[0]+' right='+Math.round(r.right));if(R.over.length>8)break}}
 return R})()"""

VIEWS_JS = "[...document.querySelectorAll('nav a[href^=\"#\"]')].map(a=>a.getAttribute('href'))"

async def run():
    rep = {'views': {}, 'errors': [], 'console': [], 'select_errors': []}
    async with async_playwright() as p:
        b = await p.chromium.launch()
        for W, H, tag in ([(1440, 950, 'desktop'), (390, 844, 'phone')] if not QUICK else [(1440, 950, 'desktop')]):
            ctx = await b.new_context(viewport={'width': W, 'height': H}, accept_downloads=True)
            pg = await ctx.new_page()
            cur = {'v': ''}
            pg.on('pageerror', lambda e: rep['errors'].append(f"[{tag} {cur['v']}] {e}"))
            pg.on('console', lambda m: rep['console'].append(f"[{tag} {cur['v']}] {m.text[:200]}") if m.type == 'error' and 'Failed to load resource' not in m.text else None)
            await pg.route('**/*', lambda r: r.abort() if (('cdnjs' in r.request.url or 'supabase-js' in r.request.url or r.request.url.endswith('assets/js/auth.js')) or 'fonts.' in r.request.url) else r.continue_())
            await pg.goto(URL + '#home'); await pg.wait_for_timeout(9000)
            views = await pg.evaluate("""(()=>{const s=document.documentElement.innerHTML;const m=[...s.matchAll(/\\['(#[a-z]+)','[a-z0-9]+','v[A-Za-z]+'/g)].map(x=>x[1]);return [...new Set(m)]})()""")
            await pg.evaluate(f"window.__VIEWS={json.dumps(views)}")
            for v in views:
                cur['v'] = v
                await pg.evaluate(f"location.hash='{v}'"); await pg.wait_for_timeout(4500)
                await pg.evaluate(f"window.__VIEWS={json.dumps(views)}")
                try:
                    r = await pg.evaluate(SCAN)
                except Exception as e:
                    r = {'err': str(e)[:200]}
                rep['views'].setdefault(v, {})[tag] = r
                print(tag, v, 'ok' if 'err' not in r else 'ERR', flush=True)
                # exercise dropdowns (desktop only)
                if tag == 'desktop' and not QUICK:
                    sels = await pg.evaluate("""(()=>{const sec=[...document.querySelectorAll('section.band')].find(s=>!s.hidden);return [...sec.querySelectorAll('select')].filter(s=>s.getClientRects().length&&!s.disabled&&s.id).slice(0,14).map(s=>[s.id,[...s.options].map(o=>o.value).filter((x,i,a)=>i<4||i===a.length-1)])})()""")
                    for sid, opts in sels:
                        n0 = len(rep['errors'])
                        try:
                            orig = await pg.eval_on_selector('#' + sid, 'e=>e.value')
                            for o in opts:
                                if await pg.query_selector('#' + sid) is None: break
                                have = await pg.evaluate(f"(()=>{{const s=document.getElementById('{sid}');return !!s&&[...s.options].some(x=>x.value==={json.dumps(o)})&&s.getClientRects().length>0}})()")
                                if not have: continue
                                await pg.select_option('#' + sid, o, timeout=15000); await pg.wait_for_timeout(700)
                            if await pg.evaluate(f"(()=>{{const s=document.getElementById('{sid}');return !!s&&[...s.options].some(x=>x.value==={json.dumps(orig)})}})()"):
                                await pg.select_option('#' + sid, orig, timeout=15000); await pg.wait_for_timeout(700)
                        except Exception as e:
                            rep['select_errors'].append(f"{v} #{sid}: {str(e)[:120]}")
                        if len(rep['errors']) > n0:
                            rep['select_errors'].append(f"{v} #{sid} caused: {rep['errors'][-1][:200]}")
            await ctx.close()
        await b.close()
    json.dump(rep, open(OUT, 'w'), indent=1)
    # summary
    nbad = sum(len(x.get('bad', [])) for v in rep['views'].values() for x in v.values())
    print('views', len(rep['views']), 'script errors', len(rep['errors']), 'console errors', len(rep['console']), 'bad text', nbad, 'select problems', len(rep['select_errors']))

asyncio.run(run())
