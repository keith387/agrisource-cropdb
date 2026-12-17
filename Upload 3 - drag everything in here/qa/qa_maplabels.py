# audit: every Maps-tab measure, check each county with a value has a label, label number matches the hover value, names match
import asyncio,sys,re,json
from playwright.async_api import async_playwright
JS=r"""(()=>{const svg=document.querySelector('#mpSvgEl');const out={n:0,lab:0,miss:[],bad:[],xmiss:0,names:[]};const L=new Map();svg.querySelectorAll('text.vl[data-lk]').forEach(t=>{const k=t.dataset.lk;if(!L.has(k))L.set(k,[]);L.get(k).push(t.textContent)});
 const nm=document.querySelector('#mpLbl').value;
 for(const p of svg.querySelectorAll('path.c')){const tip=p.dataset.tip||'';const dv=document.createElement('div');dv.innerHTML=tip.replace(/<\/(b|div|span)>/g,'</$1>|');const txt=dv.textContent.replace(/\|+/g,'|');const parts=txt.split('|').filter(Boolean);const name=parts[0];const val=parts[2];if(!val||val==='no data')continue;out.n++;const k=p.dataset.k;const ls=L.get(k);if(!ls){out.miss.push(name);continue}out.lab++;
  if(nm==='vn'){const exp=name.replace(/ County.*$/,'');if(ls[0]!==exp&&!ls[0].startsWith(exp.slice(0,4)))out.names.push(name+' -> '+ls[0])}
  const vl=nm==='vn'?ls[1]:ls[0];if(!vl)continue;const num=s=>{const m=String(s).replace(/^[A-Z][a-z0-9]* /,'').match(/([+\-−]?)\$?([\d,]*\.?\d+)\s*([KMB%])?/);if(!m)return null;let n=parseFloat(m[2].replace(/,/g,''));if(m[3]==='K')n*=1e3;if(m[3]==='M')n*=1e6;if(m[3]==='B')n*=1e9;return(m[1]==='-'||m[1]==='−')?-n:n};
  const a=num(vl),b=num(val);if(a==null||b==null){out.bad.push(name+': '+vl+' vs '+val);continue}const tol=Math.max(Math.abs(b)*0.06,1.01);if(Math.abs(a-b)>tol&&!(Math.abs(a-b*100)<tol*100))out.bad.push(name+': label '+vl+' vs hover '+val)}
 out.extraLines=svg._lblx?.length||0;out.note=svg.querySelector('.lbnote')?.textContent||'';return out})()"""
async def m(url,width):
  async with async_playwright() as p:
    b=await p.chromium.launch();pg=await b.new_page(viewport={'width':width,'height':950});errs=[];pg.on('pageerror',lambda e:errs.append(str(e)))
    await pg.route('**/*',lambda r:r.abort() if (('cdnjs' in r.request.url or 'supabase-js' in r.request.url or r.request.url.endswith('assets/js/auth.js')) or 'fonts.' in r.request.url) else r.continue_())
    await pg.goto(url+'#map');await pg.wait_for_timeout(9000)
    await pg.select_option('#mpSt','19');await pg.select_option('#mpCrop','0041');await pg.wait_for_timeout(2000)
    ms=await pg.evaluate("[...document.querySelectorAll('#mpMeas option')].map(o=>o.value)")
    tot=0
    for meas in ms:  # every map on the Maps tab
      try:
        await pg.select_option('#mpMeas',meas);await pg.wait_for_timeout(1800)
        for _ in range(20):
          if 'Loading' not in (await pg.inner_text('#mpH')): break
          await pg.wait_for_timeout(1000)
        r=await pg.evaluate(JS)
      except Exception as e:
        print(meas,'EXC',str(e)[:100]);continue
      flag='' if not r['miss'] and not r['bad'] and not r['names'] else ' <<<'
      print(f"{meas:6} n={r['n']:3} labeled={r['lab']:3} miss={r['miss'][:4]} bad={r['bad'][:2]}{flag}")
    # E/T preset, decimals 1, names+values
    await pg.select_option('#mpMeas','ey');await pg.wait_for_timeout(2000);await pg.click('#mpXey');await pg.wait_for_timeout(6000)
    for dec in ['','1','2']:
      await pg.select_option('#mpDec',dec);await pg.wait_for_timeout(3000)
      r=await pg.evaluate(JS);lou=await pg.evaluate("[...document.querySelectorAll('#mpSvgEl text[data-lk=\"19115\"]')].map(t=>t.textContent)")
      print('E/T dec',repr(dec),'n',r['n'],'lab',r['lab'],'miss',r['miss'][:6],'bad',r['bad'][:2],'Louisa',lou)
    await pg.select_option('#mpLbl','vn');await pg.wait_for_timeout(3000);r=await pg.evaluate(JS)
    print('E/T names','n',r['n'],'lab',r['lab'],'miss',r['miss'][:6],'names',r['names'][:4],'Louisa',await pg.evaluate("[...document.querySelectorAll('#mpSvgEl text[data-lk=\"19115\"]')].map(t=>t.textContent)"))
    await pg.select_option('#mpLbl','1');await pg.select_option('#mpDec','');await pg.click('#mpXclr');await pg.wait_for_timeout(2000)
    print('ERRS',errs[:3]);await b.close()
asyncio.run(m(sys.argv[1],int(sys.argv[2]) if len(sys.argv)>2 else 1440))
