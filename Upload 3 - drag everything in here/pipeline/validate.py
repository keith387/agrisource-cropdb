"""Data checks for the Crop Insurance Master Database.

Every issue is one record: level (error / warn / info), check, source, state, county, crop, year, message.
Errors block a release. Rows that fail basic structure checks are held out of the published data
during the build (the 'quarantine' list passed in) and listed here.
"""
import os, json, zlib, base64, collections, math, re

CROPN = {'0041': 'Corn', '0081': 'Soybeans', '0011': 'Wheat'}
STATES = {'17','18','19','20','21','26','27','29','31','38','39','46','55'}
# Rules written down once so they never have to be rediscovered.
KNOWN = [
    ('irrigation', 'Nebraska and Kansas: NASS county yields mix irrigated and dryland ground; compare them with the RMA yield for the same practice.'),
    ('wheat', 'Wheat: NASS reports winter, spring and durum separately from 2008; county totals are combined from the classes.'),
    ('withheld', 'NASS withholds ("(D)") county figures that would reveal individual farms; those years show as blank, not zero.'),
    ('iowa', 'Iowa 2013 onward comes from the Summary of Business report exports, not the yearly coverage-level files.'),
    ('revisions', 'RMA revises county yields between the May release and final; each release records the changes rather than overwriting silently.'),
]

def run(OUT, Q, namefix, STORE=None):
    J = lambda f: json.load(open(os.path.join(OUT, f)))
    I = []
    def add(level, check, msg, src='', st='', co='', crop='', yr=None, v=None):
        I.append({'lv': level, 'ck': check, 'src': src, 'st': st, 'co': co, 'crop': crop, 'yr': yr, 'msg': msg, **({'v': v} if v is not None else {})})
    y = J('yields.json'); xw = J('districts.json'); n = J('nass.json')
    names = {r[1]+r[3]: r[4] for r in y['rows']}
    nm = lambda st, co: names.get(st+co) or n['names'].get(st+co) or co
    # 1. structure: rows held out during the build
    for q in Q:
        if q.get('check'): add('warn', 'your-files', q['why'][0].upper() + q['why'][1:], q.get('src', ''), q.get('st', ''), q.get('co', ''), q.get('crop', ''), q.get('yr')); continue
        add('warn', 'held-out', f"Held out of the data: {q.get('why')}.", q.get('src', ''), q.get('st', ''), q.get('co', ''), q.get('crop', ''), q.get('yr'))
    # duplicates left in the published yields (should be none after the build)
    keys = collections.Counter((r[0], r[1], r[3], r[5], r[7]) for r in y['rows'])
    d = sum(c-1 for c in keys.values() if c > 1)
    if d: add('error', 'duplicates', f'{d} duplicate county-yield rows.', 'yields')
    # 2. names
    for (a, b), c in sorted(namefix.items()):
        add('info', 'names', f'County name standardized: "{a}" → "{b}".', 'all')
    # 3. crosswalk: every county with data maps to a crop district
    for k in sorted({r[1]+r[3] for r in y['rows']}):
        if k not in xw['map']: add('warn', 'crosswalk', f'{nm(k[:2], k[2:])} has RMA yields but no crop district.', 'districts', k[:2], k[2:])
    # 4. outliers: yields far off the county's own trend
    by = collections.defaultdict(dict); OUTL = []; ncty = collections.Counter()
    for r in y['rows']: by[(r[1], r[3], r[5], r[8])][r[0]] = r[9]
    for (st, co, cr, pr), m in by.items():
        ys = sorted(m)
        if len(ys) < 10: continue
        xs = [t for t in ys if t >= 1995]; vs = [m[t] for t in xs]
        if len(xs) < 8: continue
        mx = sum(xs)/len(xs); mv = sum(vs)/len(vs); sxx = sum((x-mx)**2 for x in xs) or 1
        b = sum((x-mx)*(v-mv) for x, v in zip(xs, vs))/sxx; a = mv - b*mx
        res = [(t, m[t]/(a+b*t) - 1) for t in xs if a+b*t > 0]
        sd = math.sqrt(sum(e*e for _, e in res)/len(res)) or 1
        ncty[(st, cr)] += 1
        for t, e in res:
            if t >= 2010 and abs(e) > 0.30 and abs(e)/sd > 2.5:
                OUTL.append((st, co, cr, pr, t, e, m[t], a+b*t))
    cl = collections.Counter((o[0], o[2], o[4], o[5] < 0) for o in OUTL)
    for (st, cr, t, low), c in sorted(cl.items()):
        if c >= max(5, ncty[(st, cr)]*0.15):
            add('info', 'outlier', f'{c} counties had {CROPN[cr].lower()} yields more than 30% {"below" if low else "above"} trend in {t}: a statewide {"disaster" if low else "record"} year, not a data error.', 'yields', st, '', cr, t)
    for st, co, cr, pr, t, e, v, tr in OUTL:
        if cl[(st, cr, t, e < 0)] >= max(5, ncty[(st, cr)]*0.15): continue
        add('warn', 'outlier', f'{nm(st, co)} {CROPN.get(cr, cr)} ({pr}) {t}: yield {v:.1f} is {e*100:+.0f}% from its trend ({tr:.1f}), unlike most of the state. Check for a local disaster or a data error.', 'yields', st, co, cr, t, round(e, 3))
    # Summary of Business totals by county/year (precomputed file if present)
    agg = J('agg.json') if os.path.exists(os.path.join(OUT, 'agg.json')) else None
    nx = {(r[0], r[1], r[2], r[3]): r for r in n['rows']}
    if agg:
        C = agg['cols']; iq, ipr, iin, ilb = C.index('qt'), C.index('pr'), C.index('in'), C.index('lb')
        col = json.loads(zlib.decompress(base64.b64decode(open(os.path.join(OUT, 'col.txt')).read())))
        colI = collections.Counter(); ACR = []
        for r in col['rows']: colI[(r[0], r[1], r[2], r[3])] += r[5]
        for st, cos in agg['d'].items():
            for kc, rows in cos.items():
                co, cr = kc.split('|')
                if co == '000': continue
                for row in rows:
                    yr = row[0]; v = row[1:]; qt, pr, ind, lb = v[iq], v[ipr], v[iin], v[ilb]
                    nr = nx.get((yr, st, co, cr))
                    if nr and nr[4] and qt > nr[4]*1.10 and qt > 2000 and yr >= 2000: ACR.append((st, co, cr, yr, qt, nr[4]))
                    if pr > 0 and ind/pr > 3 and ind > 250000 and yr >= 2001 and colI.get((yr, st, co, cr), 0) < ind*0.2 and yr in set(range(2001, 2027)) - set(col.get('missing', [])):
                        add('warn', 'loss-match', f'{nm(st, co)} {CROPN[cr]} {yr}: loss ratio {ind/pr:.1f} but cause-of-loss files show only ${colI.get((yr, st, co, cr), 0):,.0f} of ${ind:,.0f} indemnity.', 'sob+col', st, co, cr, yr)
                    if pr > 1000 and qt == 0 and lb > 0:
                        add('warn', 'no-acres', f'{nm(st, co)} {CROPN[cr]} {yr}: ${pr:,.0f} premium with no base-policy acres reported.', 'sob', st, co, cr, yr)
    if agg:
        ca = collections.Counter((a[0], a[2], a[3]) for a in ACR)
        for (st, cr, yr), c in sorted(ca.items()):
            if c >= 5: add('info', 'acres', f'{c} counties where RMA insured {CROPN[cr].lower()} acres exceed NASS planted acres in {yr}: usually prevented planting, which is insured but never planted.', 'sob+nass', st, '', cr, yr)
        ww = collections.Counter(a[0] for a in ACR if a[2] == '0011')
        for st, c in sorted(ww.items()):
            add('info', 'acres', f'{c} county-years where RMA insured wheat acres exceed NASS planted wheat: NASS county wheat is often incomplete by class (winter, spring, durum), so wheat acres are compared loosely.', 'sob+nass', st, '', '0011')
        for st, co, cr, yr, qt, pl in ACR:
            if cr == '0011' or qt <= pl*1.25 or (ca[(st, cr, yr)] >= 5 and qt <= pl*1.5): continue
            add('warn', 'acres', f'{nm(st, co)} {CROPN[cr]} {yr}: RMA insured acres ({qt:,.0f}) exceed NASS planted acres ({pl:,.0f}) by {qt/pl*100-100:.0f}%.', 'sob+nass', st, co, cr, yr)
    # 5. cross-source: RMA vs NASS yields more than 15% apart (recent years)
    gap = collections.Counter(); ex = {}
    for r in y['rows']:
        if r[0] < 2016 or r[8] != 'Non-Irrigated': continue
        nr = nx.get((r[0], r[1], r[3], r[5]))
        if nr and nr[6]:
            g = r[9]/nr[6]-1
            if abs(g) > 0.15:
                gap[(r[1], r[5])] += 1; k = (r[1], r[5])
                if k not in ex or abs(g) > abs(ex[k][1]): ex[k] = (r, g)
    for (st, cr), c in sorted(gap.items(), key=lambda x: -x[1]):
        r, g = ex[(st, cr)]; trap = st in ('31', '20')
        add('info' if trap else 'warn', 'rma-vs-nass', f'{c} {CROPN[cr].lower()} county-years since 2016 where RMA non-irrigated and NASS yields differ by more than 15% (largest: {nm(st, r[3])} {r[0]}, {g*100:+.0f}%).' + (' Expected here: NASS mixes irrigated ground.' if trap else ''), 'yields+nass', st, '', cr)
    # NASS withheld years (info, one per state/crop)
    miss = collections.Counter()
    for (st, co, cr, pr), m in by.items():
        if pr != 'Non-Irrigated': continue
        for t in range(2015, 2026):
            if t in m and not (nx.get((t, st, co, cr)) or [None]*7)[6]: miss[(st, cr)] += 1
    for (st, cr), c in sorted(miss.items()):
        if c >= 10: add('info', 'withheld', f'{c} county-years 2015–2025 with an RMA yield but no NASS yield (withheld or not published).', 'nass', st, '', cr)
    # your own reference workbooks: compare every value with NASS and RMA
    if STORE:
        import glob, gzip
        nx_y = {(r[1], r[2], r[3], r[0]): r[6] for r in n['rows'] if r[6] is not None}
        rm_y = {}
        for r in y['rows']:
            if r[8] == 'Non-Irrigated' or (r[1], r[3], r[5], r[0]) not in rm_y: rm_y[(r[1], r[3], r[5], r[0])] = r[9]
        import statistics
        RW = collections.OrderedDict()
        for f in sorted(glob.glob(os.path.join(STORE, 'refwb', '*.json'))):
            u = json.load(open(f)); st = u['st']
            for sheet, sh in u['sheets'].items():
                cr = sh['crop']; byy = collections.defaultdict(list)
                for co, yr, v, lab in sh['vals']: byy[(yr, lab)].append((co, v, nx_y.get((st, co, cr, yr)), rm_y.get((st, co, cr, yr))))
                tot = mN = mR = 0
                for (yr, lab), L in sorted(byy.items(), key=lambda x: (x[0][0], x[0][1])):
                    nN = sum(1 for _, v, a, b in L if a is not None and abs(a - v) < 0.051); nR = sum(1 for _, v, a, b in L if b is not None and abs(b - v) < 0.051)
                    dN = [abs(v - a) for _, v, a, b in L if a is not None]; dR = [abs(v - b) for _, v, a, b in L if b is not None]
                    src = 'NASS' if 'NASS' in lab and 'RMA' not in lab else 'RMA' if 'RMA' in lab and 'NASS' not in lab and nR + 3 >= nN else ('NASS' if (statistics.median(dN) if dN else 1e9) <= (statistics.median(dR) if dR else 1e9) else 'RMA')
                    if 'Agent' in lab: continue   # 'Agent adv' columns hold only a handful of values from another tool; not checked cell by cell
                    tot += len(L); mN += nN; mR += nR
                    d = [(co, v, a if src == 'NASS' else b, a, b) for co, v, a, b in L if (a if src == 'NASS' else b) is not None]
                    off = [(co, v, ref, a, b) for co, v, ref, a, b in d if abs(v - ref) >= 0.051 and not (a is not None and abs(a - v) < 0.051) and not (b is not None and abs(b - v) < 0.051)]
                    if not d: continue
                    med = statistics.median(v - ref for _, v, ref, _, _ in d)
                    if len(off) >= max(10, len(d) * 0.3):
                        add('info', 'your-files', f'{u["name"]} · {sheet}: {yr} {src} values differ from today\'s {src} for {len(off)} of {len(d)} counties by a typical {med:+.1f} bu. That pattern is an earlier {src} release that was later revised, not a typing error.', 'refwb', st, '', cr, yr)
                    tol = 3 if cr == '0041' else 1.5
                    for co, v, ref, a, b in off:
                        if abs(v - ref - (med if len(off) >= max(10, len(d) * 0.3) else 0)) > tol:
                            other = 'NASS' if src == 'RMA' else 'RMA'; ov = a if other == 'NASS' else b
                            hint = ' Looks like a typo (one digit off).' if abs(abs(v - ref) - round(abs(v - ref) / 10) * 10) < 0.051 and round(abs(v - ref)) in (10, 20, 30, 40, 50, 60, 70, 80, 90, 100) else (f' Equals {other} ({ov}), so the wrong source was used for this cell.' if ov is not None and abs(ov - v) < 0.051 else '')
                            RW.setdefault((u['name'], st, co, cr, yr, v), [sheet, src, ref, hint])[0:1] = [RW.get((u['name'], st, co, cr, yr, v), [sheet])[0] if (u['name'], st, co, cr, yr, v) in RW and RW[(u['name'], st, co, cr, yr, v)][0] != sheet and False else RW.get((u['name'], st, co, cr, yr, v), [sheet])[0]]
                            if sheet not in RW[(u['name'], st, co, cr, yr, v)][0]: RW[(u['name'], st, co, cr, yr, v)][0] += ' and ' + sheet
                add('info', 'your-files', f'{u["name"]} · {sheet}: {tot} county-year values checked; {mN} match NASS exactly and {mR} match RMA exactly.', 'refwb', st, '', cr)
        if STORE:
            for (fn, st, co, cr, yr, v), (sheets, src, ref, hint) in RW.items():
                add('warn', 'your-files', f'{fn} · {sheets}: {nm(st, co)} {yr} is {v}, but {src} has {ref} ({v - ref:+.1f} bu).{hint}', 'refwb', st, co, cr, yr)
    for k, t in KNOWN: add('info', 'rule', t, k)
    counts = collections.Counter(i['lv'] for i in I); byck = collections.Counter(i['ck'] for i in I)
    out = {'built': __import__('datetime').datetime.now().isoformat(timespec='minutes'), 'counts': dict(counts), 'byCheck': dict(byck), 'issues': I}
    json.dump(out, open(os.path.join(OUT, 'dq.json'), 'w'), separators=(',', ':'))
    return out
