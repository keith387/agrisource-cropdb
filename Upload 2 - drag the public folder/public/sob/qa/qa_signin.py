import asyncio, sys, json
from playwright.async_api import async_playwright
URL = sys.argv[1]
MOCK = open(__import__('os').path.join(__import__('os').path.dirname(__file__),'mock_supabase.js')).read()
CFG = "window.CIM_CONFIG={SUPABASE_URL:'https://testproj.supabase.co',SUPABASE_KEY:'sb_publishable_test',COMPANY:'AgriSource'};"

async def run():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        ctx = await b.new_context(viewport={'width': 1280, 'height': 900})
        errs = []
        async def route(r):
            u = r.request.url
            if 'supabase-js' in u: return await r.fulfill(body=MOCK, content_type='application/javascript')
            if u.endswith('assets/js/config.js'): return await r.fulfill(body=CFG, content_type='application/javascript')
            if 'fonts.' in u or 'cdnjs' in u: return await r.abort()
            await r.continue_()
        await ctx.route('**/*', route)
        pg = await ctx.new_page(); pg.on('pageerror', lambda e: errs.append(str(e)))
        step = lambda *a: print(*a, flush=True)

        # 1. not signed in -> app sends to login
        await pg.goto(URL + 'index.html#map'); await pg.wait_for_timeout(2500)
        step('1 no session ->', pg.url.split('/')[-1])
        await pg.screenshot(path='/tmp/site_login.png')
        # 2. request access
        await pg.click('#tUp'); await pg.fill('#upName', 'Pat Agent'); await pg.fill('#upEmail', 'pat@agrisourceonline.com'); await pg.fill('#upOffice', 'Ames'); await pg.fill('#upNote', 'New hire'); await pg.fill('#upPass', 'short')
        await pg.click('#upGo'); step('2a short password ->', await pg.inner_text('#msg'))
        await pg.fill('#upPass', 'correct-horse-9'); await pg.click('#upGo'); await pg.wait_for_timeout(600)
        step('2b after request ->', (await pg.inner_text('#vCheck'))[:90].replace('\n', ' '))
        # 3. sign in while pending
        await pg.click('[data-back]'); await pg.fill('#inEmail', 'pat@agrisourceonline.com'); await pg.fill('#inPass', 'wrong'); await pg.click('#inGo'); await pg.wait_for_timeout(400)
        step('3a wrong password ->', await pg.inner_text('#msg'))
        await pg.fill('#inPass', 'correct-horse-9'); await pg.click('#inGo'); await pg.wait_for_timeout(800)
        step('3b pending ->', (await pg.inner_text('#vPending'))[:80].replace('\n', ' '), '| visible', await pg.is_visible('#vPending'))
        await pg.screenshot(path='/tmp/site_pending.png')
        # 3c. pending user opens app directly -> bounced
        await pg.goto(URL + 'index.html'); await pg.wait_for_timeout(2000)
        step('3c pending opens app ->', pg.url.split('/')[-1])
        # 4. admin approves
        await pg.evaluate("__mock.addUser('boss@agrisourceonline.com','admin-pass-123','approved','admin','Office Admin')")
        await pg.click('[data-signout]'); await pg.fill('#inEmail', 'boss@agrisourceonline.com'); await pg.fill('#inPass', 'admin-pass-123'); await pg.click('#inGo'); await pg.wait_for_timeout(4000)
        step('4a admin signs in ->', pg.url.split('/')[-1], '| account bar:', await pg.evaluate("document.querySelector('.cim-acct')?.innerText.replace(/\\n/g,' | ')"))
        await pg.goto(URL + 'admin.html'); await pg.wait_for_timeout(1500)
        step('4b approvals rows:', (await pg.inner_text('#rows')).replace('\n', ' | ')[:200])
        await pg.screenshot(path='/tmp/site_admin.png', full_page=True)
        await pg.click('[data-act=approve]'); await pg.wait_for_timeout(800); step('4c', await pg.inner_text('#msg'))
        await pg.fill('#preEmail', 'Kim@AgriSourceOnline.com'); await pg.click('#fPre button'); await pg.wait_for_timeout(500); step('4d', await pg.inner_text('#msg'), '|', (await pg.inner_text('#preRows'))[:80])
        # 5. admin saves a shared map setup; agent sees it
        await pg.goto(URL + 'index.html#markets'); await pg.wait_for_timeout(9000)
        await pg.click('#mkPasteB'); await pg.fill('#mkPasteT', "Corn\tDec 2027\t470-0\t-4-0\t474-0\t474-2\t469-0\t11:16"); await pg.click('#mkPasteGo'); await pg.wait_for_timeout(1200)
        step('5a admin saved prices ->', await pg.inner_text('#mkPasteN'))
        step('5b stored docs:', await pg.evaluate("Object.keys(__mock.state().docs)"))
        await pg.click('.cim-acct button'); await pg.wait_for_timeout(1500); step('5c sign out ->', pg.url.split('/')[-1])
        # 6. approved agent signs in, sees shared prices
        await pg.fill('#inEmail', 'pat@agrisourceonline.com'); await pg.fill('#inPass', 'correct-horse-9'); await pg.click('#inGo'); await pg.wait_for_timeout(9000)
        step('6a agent ->', pg.url.split('/')[-1], '| bar:', await pg.evaluate("document.querySelector('.cim-acct')?.innerText.replace(/\\n/g,' | ')"))
        await pg.evaluate("location.hash='#markets'"); await pg.wait_for_timeout(2500)
        step('6a2 in-app gate overlay visible:', await pg.evaluate("!!document.querySelector('#gate') && !document.querySelector('#gate').hidden && document.querySelector('#gate').getClientRects().length>0"))
        step('6b agent sees price status:', await pg.inner_text('#mkSt'), '| table rows', await pg.evaluate("document.querySelectorAll('#mkTbl tbody tr').length"))
        step('6c agent opens admin.html:'); await pg.goto(URL + 'admin.html'); await pg.wait_for_timeout(1200); step('   ', await pg.is_visible('#pNo'), await pg.is_visible('#pPeople'))
        # 7. agent removed while signed in -> bounced on recheck
        await pg.goto(URL + 'index.html'); await pg.wait_for_timeout(6000)
        await pg.evaluate("__mock.setStatus('pat@agrisourceonline.com','denied')")
        await pg.evaluate("document.dispatchEvent(new Event('visibilitychange'))"); await pg.wait_for_timeout(2500)
        step('7 removed user ->', pg.url.split('/')[-1].split('&')[0], '|', await pg.inner_text('#msg'))
        # 8. pre-approved person signs up -> straight to waiting? no: approved
        await pg.goto(URL + 'login.html'); await pg.wait_for_timeout(800)
        await pg.click('#tUp'); await pg.fill('#upName', 'Kim'); await pg.fill('#upEmail', 'kim@agrisourceonline.com'); await pg.fill('#upPass', 'kims-password-1'); await pg.click('#upGo'); await pg.wait_for_timeout(500)
        await pg.click('[data-back]'); await pg.fill('#inEmail', 'kim@agrisourceonline.com'); await pg.fill('#inPass', 'kims-password-1'); await pg.click('#inGo'); await pg.wait_for_timeout(6000)
        step('8 pre-approved Kim ->', pg.url.split('/')[-1])
        print('ERRORS', errs[:5])
        await b.close()
asyncio.run(run())
