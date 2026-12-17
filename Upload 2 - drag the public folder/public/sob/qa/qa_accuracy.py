# Cross-check: values shown on the Maps tab vs values computed directly from the raw data files.
# Usage: python3 qa_accuracy.py http://localhost:PORT/ BUILD_DIR
import asyncio,sys,json,re,statistics
from playwright.async_api import async_playwright
URL,BD=sys.argv[1],sys.argv[2]
import os,base64,gzip
def LD(n):
    f=BD+'/'+n
    if os.path.exists(f): return json.load(open(f))
    return json.loads(gzip.decompress(base64.b64decode(open(f+'.gz.txt').read().strip())))
Y=LD('yields.json')['rows'];E=LD('ecy.json');N=LD('nass.json')['rows']
EC=E['cols'];ei={c:i for i,c in enumerate(EC)}
def exp_yv(st,crop,yr):
    out={}
    for r in Y:
        if r[0]==yr and r[1]==st and r[5]==crop:
            k=st+r[3];p=r[8]
            if p=='Non-Irrigated' or k not in out: out[k]=(p,r[9]) if p=='Non-Irrigated' or k not in out else out[k]
    return {k:v[1] for k,v in out.items()}
def exp_ecy(st,crop,yr,col):
    out={}
    for r in E['rows']:
        if r[0]==yr and r[1]==st and r[3]==crop and r[ei[col]] is not None:
            k=st+r[2]
            if r[4]=='N' or k not in out: out[k]=r[ei[col]] if r[4]=='N' or k not in out else out[k]
    return out
def exp_ny(st,crop,yr):
    return {st+r[2]:r[6] for r in N if r[0]==yr and r[1]==st and r[3]==crop and r[2]!='000' and r[6] is not None}
num=lambda s:float(re.search(r'-?[\d,]*\.?\d+',s).group(0).replace(',',''))
CASES=[('19','0041',2024,'yv'),('17','0081',2024,'yv'),('31','0041',2023,'yv'),('19','0041',2026,'ey'),('20','0081',2025,'ey'),('19','0081',2025,'efy'),('19','0041',2024,'ny'),('39','0081',2024,'ny')]
async def main():
    res=[]
    async with async_playwright() as p:
        b=await p.chromium.launch();pg=await b.new_page(viewport={'width':1440,'height':950})
        await pg.route('**/*',lambda r:r.abort() if (('cdnjs' in r.request.url or 'supabase-js' in r.request.url or r.request.url.endswith('assets/js/auth.js')) or 'fonts.' in r.request.url) else r.continue_())
        await pg.goto(URL+'#map');await pg.wait_for_timeout(9000)
        await pg.evaluate("localStorage.removeItem('cim-mapdec')")
        for st,crop,yr,m in CASES:
            await pg.select_option('#mpSt',st);await pg.select_option('#mpCrop',crop);await pg.select_option('#mpMeas',m);await pg.wait_for_timeout(3000)
            await pg.select_option('#mpPrac','A') if await pg.is_enabled('#mpPrac') else None
            try: await pg.select_option('#mpYr',str(yr));await pg.wait_for_timeout(3000)
            except Exception as e: res.append((st,crop,yr,m,'YEAR MISSING',str(e)[:80]));continue
            shown=await pg.evaluate("Object.fromEntries([...document.querySelectorAll('#mpSvgEl path.c')].map(p=>{const t=(p.dataset.tip||'').replace(/<[^>]+>/g,'|').split('|').filter(Boolean);return[p.dataset.k,t[2]]}).filter(x=>x[1]&&x[1]!=='no data'))")
            exp={'yv':lambda:exp_yv(st,crop,yr),'ey':lambda:exp_ecy(st,crop,yr,'expYield'),'efy':lambda:exp_ecy(st,crop,yr,'finalYield'),'ny':lambda:exp_ny(st,crop,yr)}[m]()
            bad=[];
            for k,v in exp.items():
                if k not in shown: bad.append((k,'missing on map',v));continue
                if abs(num(shown[k])-v)>0.051: bad.append((k,shown[k],v))
            extra=[k for k in shown if k not in exp]
            res.append((st,crop,yr,m,f'expected {len(exp)} shown {len(shown)} mismatches {len(bad)} extra {len(extra)}',bad[:5],extra[:5]))
        await b.close()
    for r in res: print(r)
    json.dump(res,open('/tmp/qa_acc.json','w'),default=str)
    import sys as _s; _s.exit(0)
asyncio.run(main())
