#!/usr/bin/env python3
"""Crop Insurance Master Database - build pipeline.

  python3 cimdb.py bootstrap            build the source store from the original downloads (one time)
  python3 cimdb.py update --inbox DIR   file new RMA/NASS/Drought downloads, rebuild, check, test, release
  python3 cimdb.py build                rebuild every data file from the store, then check, test, release
  python3 cimdb.py check                re-run the data checks only
  python3 cimdb.py rollback             put the previous release's data files back

Paths: CIM_KIT (default: folder above this script) holds store/ and releases/;
CIM_OUT (default /home/claude/build) is the published folder (index.html + data files).
"""
import os, sys, re, json, gzip, glob, zipfile, zlib, base64, hashlib, shutil, csv, io, collections, time, datetime, subprocess, tarfile

KIT = os.environ.get('CIM_KIT') or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.environ.get('CIM_OUT', '/home/claude/build')
STORE = os.path.join(KIT, 'store'); REL = os.path.join(KIT, 'releases'); STATIC = os.path.join(KIT, 'static')
STATES = {'17','18','19','20','21','26','27','29','31','38','39','46','55'}
CROPS = {'0041':'Corn','0081':'Soybeans','0011':'Wheat'}
REMAP = {('19','156'):'155',('27','112'):'111',('27','120'):'119'}
TODAY = datetime.date.today()
ASOF = TODAY.strftime('%b %-d, %Y')
GZ = ['fsa.json','fsa_us.json','rma_us.json','geo_us.json','col/meta.json','yields.json','plans.json','agg.json','ecy.json','nass.json','geo.json','sea.json','dq.json','release.json','districts.json','iasum.json','arc_meta.json']   # also published as NAME.gz (the app fetches .gz first)
PUBLISH = ['fsa.json','fsa_us.json','rma_us.json','geo_us.json','yields.json','districts.json','plans.json','ecy.json','nass.json','col.txt','sea.json','dq.json','agg.json','release.json','sob/meta.json']
DATA_FILES = ['fsa.json','fsa_us.json','rma_us.json','geo_us.json','yields.json','districts.json','plans.json','ecy.json','nass.json','col.txt','sea.json','iasum.json','arc_meta.json','geo.json','news.json','dq.json','agg.json','release.json'] + ['sob/meta.json']

def pretty(iso):
    try: return datetime.date.fromisoformat(iso).strftime('%b %-d, %Y')
    except Exception: return ASOF
def log(*a): print('[cimdb]', *a, flush=True)
def jload(p, d=None):
    if not os.path.exists(p): return d
    op = gzip.open if p.endswith('.gz') else open
    with op(p, 'rt', encoding='utf-8') as f: return json.load(f)
def jsave(p, o, gz=None):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    op = gzip.open if (gz or p.endswith('.gz')) else open
    with op(p, 'wt', encoding='utf-8') as f: json.dump(o, f, separators=(',',':'))
def sha(p):
    h = hashlib.sha256()
    with open(p,'rb') as f:
        for b in iter(lambda: f.read(1<<20), b''): h.update(b)
    return h.hexdigest()

# ---------------------------------------------------------------- names
SPECIAL = {'Lac Qui Parle':'Lac qui Parle','Lake Of The Woods':'Lake of the Woods','Larue':'LaRue','St. Genevieve':'Ste. Genevieve',
 'Ste Genevieve':'Ste. Genevieve','Dewitt':'DeWitt','De Witt':'DeWitt','Lagrange':'LaGrange','Laporte':'LaPorte','Lasalle':'LaSalle','La Salle':'LaSalle',
 'Dekalb':'DeKalb','De Kalb':'DeKalb','Dupage':'DuPage','Du Page':'DuPage','Lamoure':'LaMoure','O Brien':"O'Brien",'Obrien':"O'Brien",'Lake Of The Woods ':'Lake of the Woods'}
def fixname(n):
    """One canonical spelling for every county name, whatever the source wrote."""
    if not n: return n
    n = re.sub(r'\s+', ' ', str(n).strip())
    if n.isupper() or n.islower(): n = n.title()
    n = re.sub(r"\bMc([a-z])", lambda m: 'Mc' + m.group(1).upper(), n)
    n = re.sub(r"\bSt\.? (?=[A-Z])", 'St. ', n)
    return SPECIAL.get(n, n)
NAMEFIX_LOG = collections.Counter()
def fx(n):
    m = fixname(n)
    if m != n and n: NAMEFIX_LOG[(n, m)] += 1
    return m

# ---------------------------------------------------------------- classify + ingest
def to_xlsx(path):
    """Old Excel (.xls) files are converted with LibreOffice so they can be read like .xlsx."""
    d = os.path.join(STORE, '_conv'); os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, hashlib.sha1(path.encode()).hexdigest()[:10] + '.xls'); shutil.copy2(path, tmp)
    subprocess.run(['soffice', '--headless', '--convert-to', 'xlsx', '--outdir', d, tmp], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)
    out = tmp[:-4] + '.xlsx'; return out if os.path.exists(out) else None
def classify(path):
    """Work out what a downloaded file is from its contents, not its name."""
    low = os.path.basename(path).lower()
    try:
        with open(path, 'rb') as f: head = f.read(8)
    except Exception: return None, None
    if head[:4] == b'\xd0\xcf\x11\xe0':
        x = to_xlsx(path); return classify_xlsx(x, path) if x else (None, None)
    if head[:2] == b'PK':
        try: z = zipfile.ZipFile(path); names = z.namelist()
        except Exception: return None, None
        if any(n.lower().endswith('.xml') or n.startswith('xl/') for n in names):
            return classify_xlsx(path)
        inner = ' '.join(names).lower()
        m = re.search(r'(sobcov|colsom)_(\d{4})', inner) or re.search(r'(sobcov|colsom)_(\d{4})', low)
        if m: return ('sob' if m.group(1) == 'sobcov' else 'col'), int(m.group(2))
        try:
            line = z.open(names[0]).readline().decode('latin-1'); x = line.split('|')
            if len(x) >= 28 and re.match(r'\d{4}$', x[0].strip()):
                return ('col' if len(x) >= 29 and re.match(r'\d\d$', x[13].strip() or '') else 'sob'), int(x[0])
        except Exception: pass
        return None, None
    try:
        with open(path, encoding='utf-8-sig', errors='replace') as f: h = f.readline()
    except Exception: return None, None
    if h.startswith('"Program","Year"'): return 'nass', None
    if h.startswith('MapDate,FIPS'): return 'drought', None
    return None, None
def classify_xlsx(path, orig=None):
    import openpyxl, warnings; warnings.filterwarnings('ignore')
    try:
        wb = openpyxl.load_workbook(path, read_only=True); ws = wb.worksheets[0]
        rows = [r for _, r in zip(range(3), ws.iter_rows(values_only=True))]
    except Exception: return None, None
    for w in wb.worksheets:
        top = ' '.join(str(x) for r in zip(range(12), w.iter_rows(values_only=True)) for x in r[1] if x is not None)
        if re.search(r'\b\d{4} ECY\b', top, re.I) and 'County' in top: return 'ecyuser', path
        if re.search(r'Expected .{0,30}County Yields', top, re.I) and re.search(r'\b(CORN|SOYBEANS)\b', top) and 'County' in top and re.search(r'(19|20)\d\d', os.path.basename(orig or path)): return 'ecyuser', path
        if re.search(r'County (Corn|Soybean|Bean|Wheat) Yield History', top, re.I) and 'County' in top: return 'refwb', path
        if re.search(r'County T Yields', top, re.I) and len(re.findall(r'\b\d{4} T Yield', top, re.I)) >= 3: return 'tytable', path
    flat = ' '.join(str(x) for r in rows for x in r if x is not None)
    if 'RMA County Yields Report' in flat: return 'yields', None
    if 'SCO and ECO Yields' in flat: return 'ecy', None
    if 'Reinsurance Year' in flat and 'Ins Plan Abbrv' in flat: return 'plans', None
    if 'Iowa' in os.path.basename(path) and 'production' in os.path.basename(path).lower(): return 'iasum', None
    return None, None

def manifest(): return jload(os.path.join(STORE, 'manifest.json'), {'files': {}, 'asOf': {}})
def save_manifest(m): jsave(os.path.join(STORE, 'manifest.json'), m)

def ingest(paths, quiet=False):
    """File each download in the store. Returns {type: [years or names]} for what was new."""
    m = manifest(); new = collections.defaultdict(list); skipped = []
    for p in paths:
        if os.path.isdir(p) or os.path.getsize(p) < 50: continue
        kind, yr = classify(p)
        if not kind: skipped.append(os.path.basename(p)); continue
        h = sha(p)
        if h in m['files']: continue
        if kind == 'refwb':
            rec = refwb_parse(yr, os.path.basename(p)); dest = os.path.join(STORE, 'refwb', f'{h[:12]}.json'); jsave(dest, rec)
            m['files'][h] = {'type': kind, 'name': os.path.basename(p), 'year': None, 'added': TODAY.isoformat(), 'stored': os.path.relpath(dest, STORE)}
            m['asOf'][kind] = TODAY.isoformat(); new[kind].append(os.path.basename(p))
            if not quiet: log('filed', kind, os.path.basename(p), {k: len(v) for k, v in rec['sheets'].items()})
            continue
        if kind == 'tytable':
            for rec in tytable_parse(yr, os.path.basename(p)):
                dest = os.path.join(STORE, 'ecyuser', f"{h[:12]}_{rec['crop']}.json"); jsave(dest, rec)
            m['files'][h] = {'type': kind, 'name': os.path.basename(p), 'year': None, 'added': TODAY.isoformat(), 'stored': 'ecyuser/' + h[:12] + '_*.json'}
            m['asOf'][kind] = TODAY.isoformat(); new[kind].append(os.path.basename(p))
            if not quiet: log('filed', kind, os.path.basename(p))
            continue
        if kind == 'ecyuser':
            rec = ecyuser_parse(yr, os.path.basename(p)); dest = os.path.join(STORE, 'ecyuser', f'{h[:12]}.json'); jsave(dest, rec); yr = None
            m['files'][h] = {'type': kind, 'name': os.path.basename(p), 'year': None, 'added': TODAY.isoformat(), 'stored': os.path.relpath(dest, STORE)}
            m['asOf'][kind] = TODAY.isoformat(); new[kind].append(os.path.basename(p))
            if not quiet: log('filed', kind, os.path.basename(p), {k: len(v) for k, v in rec['ecy'].items()})
            continue
        if kind == 'sob': sob_cache_year(p, yr); dest = None
        elif kind == 'col': col_cache_year(p, yr); dest = None
        elif kind == 'ecy': ecy_merge(p); dest = None
        else:
            sub = os.path.join(STORE, kind); os.makedirs(sub, exist_ok=True)
            base = f"{int(time.time()*1000)}_{h[:10]}_{re.sub(r'[^\w.-]','_',os.path.basename(p))[-60:]}"
            if kind in ('nass', 'drought'):
                dest = os.path.join(sub, base + '.gz')
                with open(p, 'rb') as fi, gzip.open(dest, 'wb') as fo: shutil.copyfileobj(fi, fo)
            else:
                dest = os.path.join(sub, base); shutil.copy2(p, dest)
        m['files'][h] = {'type': kind, 'name': os.path.basename(p), 'year': yr, 'added': TODAY.isoformat(), 'stored': dest and os.path.relpath(dest, STORE)}
        m['asOf'][kind] = TODAY.isoformat()
        new[kind].append(yr or os.path.basename(p))
        if not quiet: log('filed', kind, yr or '', os.path.basename(p))
    save_manifest(m)
    if skipped and not quiet: log('not recognized (left alone):', ', '.join(skipped[:20]))
    return dict(new), skipped

# ---------------------------------------------------------------- Summary of Business (coverage-level files)
def n_(v):
    v = v.strip().strip('\x00')
    try: return int(round(float(v)))
    except Exception: return 0
def sob_cache_year(path, yr):
    z = zipfile.ZipFile(path); out = collections.defaultdict(list); names = {}
    for name in z.namelist():
        for l in z.read(name).decode('latin-1').splitlines():
            x = l.split('|')
            if len(x) < 28: continue
            st = x[1].strip().zfill(2); cr = x[5].strip().zfill(4)
            if st not in STATES or cr not in CROPS: continue
            ry = int(x[0].strip().strip('\x00') or 0)
            if not ry: continue
            co = x[3].strip().zfill(3); co = REMAP.get((st, co), co); names[st+co] = x[4].strip()
            out[st].append([ry, co, cr, x[8].strip(), 1 if x[9].strip().upper()[:1] == 'C' else 0, round(float(x[11] or 0)*100),
                            n_(x[13]), n_(x[14]), n_(x[18]), n_(x[20]), n_(x[21]), n_(x[22]), n_(x[26]), n_(x[12]), n_(x[19])])
    jsave(os.path.join(STORE, 'sob', f'{yr}.json.gz'), {'year': yr, 'rows': out, 'names': names})
def build_sob(CN, Q):
    data = collections.defaultdict(list); odd = collections.Counter(); XWK = set(jload(os.path.join(OUT,'districts.json'))['map'])
    for f in sorted(glob.glob(os.path.join(STORE, 'sob', '*.json.gz'))):
        c = jload(f)
        for st, rows in c['rows'].items():
            for r in rows:
                ry, co = r[0], r[1]
                if st == '19' and ry >= 2013: continue      # Iowa 2013+ comes from the Summary of Business report exports (plans.json)
                if st+co not in XWK: odd[st+co] += 1
                if co in ('000', '999', '888'):
                    Q.append({'src':'sob','why':'not a county code','st':st,'co':co,'yr':ry}); continue
                cname = CN.get((st, co)) or fx(c['names'].get(st+co, co).title())
                data[st].append([ry, co, cname, *r[2:]])
    meta = {}; os.makedirs(os.path.join(OUT, 'sob'), exist_ok=True)
    for st, rows in data.items():
        cos = sorted({(r[1], r[2]) for r in rows}); ci = {c[0]: i for i, c in enumerate(cos)}
        pl = sorted({r[4] for r in rows}); pi = {p: i for i, p in enumerate(pl)}; crs = ['0041','0081','0011']
        comp = [[r[0], ci[r[1]], crs.index(r[3]), pi[r[4]], r[5], r[6]] + r[7:] for r in rows]
        b = base64.b64encode(zlib.compress(json.dumps({'st':st,'cos':[c[0] for c in cos],'cn':[c[1] for c in cos],'pl':pl,'rows':comp}, separators=(',',':')).encode(), 9)).decode()
        open(os.path.join(OUT, 'sob', f'sob_{st}.txt'), 'w').write(b)
        ys = [r[0] for r in rows]; meta[st] = {'rows': len(rows), 'y0': min(ys), 'y1': max(ys), 'kb': len(b)//1024}
    json.dump(meta, open(os.path.join(OUT, 'sob', 'meta.json'), 'w'))
    return {'rows': sum(m['rows'] for m in meta.values()), 'years': sorted({int(os.path.basename(f)[:4]) for f in glob.glob(os.path.join(STORE,'sob','*.json.gz'))}), 'unmapped_counties': len(odd)}

# ---------------------------------------------------------------- cause of loss
def col_norm(c):
    c = re.sub(r'\s+', ' ', c.strip().strip('"').strip('`'))
    if not c: return 'Not reported'
    if c.isupper(): c = c[:1] + c[1:].lower()
    l = c.lower()
    if 'crops only' in l or l.startswith('grp/grip'): return 'County-based plans (SCO/ECO/area)'
    if l.startswith('other (snow'): return 'Other (snow, lightning, etc.)'
    if l.startswith('failure of irrigation equipment'): return 'Failure of irrigation equipment'
    if l.startswith('failure of irrigation supply'): return 'Failure of irrigation supply'
    if l.startswith('mycotoxin'): return 'Mycotoxin'
    if l.startswith('hurricane'): return 'Hurricane/tropical storm'
    return c
def col_cache_year(path, yr):
    zf = zipfile.ZipFile(path); agg = collections.defaultdict(lambda: [0.0, 0.0]); mon = collections.defaultdict(float)
    for line in zf.open(zf.namelist()[0]).read().decode('latin1').splitlines():
        f = line.split('|')
        if len(f) < 29 or f[1] not in STATES or f[5] not in CROPS: continue
        try: ind = float(f[28] or 0); da = float(f[27] or 0); mo = int(f[13] or 0)
        except Exception: continue
        if ind <= 0 and da <= 0: continue
        co = REMAP.get((f[1], f[3]), f[3])
        a = agg[(int(f[0]), f[1], co, f[5], col_norm(f[12]))]; a[0] += ind; a[1] += da; mon[(int(f[0]), f[1], co, f[5], mo)] += ind
    jsave(os.path.join(STORE, 'col', f'{yr}.json.gz'), {'rows': [[*k, v[0], v[1]] for k, v in agg.items()], 'mon': [[*k, v] for k, v in mon.items()]})
def build_col():
    causes = {}; rows = []; mrows = []; yrs = []
    for f in sorted(glob.glob(os.path.join(STORE, 'col', '*.json.gz'))):
        c = jload(f); yrs.append(int(os.path.basename(f)[:4]))
        for yr, st, co, cr, cn, ind, da in sorted(c['rows']):
            ci = causes.setdefault(cn, len(causes))
            if ind >= 1 or da >= 0.5: rows.append([yr, st, co, cr, ci, round(ind), round(da, 1)])
        for yr, st, co, cr, mo, ind in sorted(c['mon']):
            if ind >= 1 and 1 <= mo <= 12: mrows.append([yr, st, co, cr, mo, round(ind)])
    rows.sort(); mrows.sort()
    missing = [y for y in range(min(yrs), max(yrs)+1) if y not in yrs] if yrs else []
    o = {'rows': rows, 'mon': mrows, 'causes': list(causes), 'asOf': pretty(manifest()['asOf'].get('col')), 'missing': missing}
    open(os.path.join(OUT, 'col.txt'), 'w').write(base64.b64encode(zlib.compress(json.dumps(o, separators=(',',':')).encode(), 9)).decode())
    # one file per state so the page only downloads the state being viewed
    os.makedirs(os.path.join(OUT, 'col'), exist_ok=True); sts = sorted({r[1] for r in rows} | {r[1] for r in mrows})
    for st in sts:
        so = dict(o, rows=[r for r in rows if r[1] == st], mon=[r for r in mrows if r[1] == st])
        open(os.path.join(OUT, 'col', f'col_{st}.txt'), 'w').write(base64.b64encode(zlib.compress(json.dumps(so, separators=(',',':')).encode(), 9)).decode())
    json.dump({'sts': sts}, open(os.path.join(OUT, 'col', 'meta.json'), 'w'))
    return {'rows': len(rows), 'years': yrs, 'missing': missing}

# ---------------------------------------------------------------- county yields + districts
def build_yields(Q):
    import openpyxl, warnings; warnings.filterwarnings('ignore')
    xw = {}; dn = {}
    for line in open(os.path.join(STATIC, 'xw_raw.txt')):
        for it in line.strip().split('|'):
            if not it: continue
            st, d, co, name = it[:2], it[3:5], it[6:9], it[10:]
            if co == '999': dn[st+d] = re.sub(r'^D\d\d ', '', name)
            else: xw[st+co] = (d, name)
    best = {}; files = []; m = manifest()
    stored = sorted(glob.glob(os.path.join(STORE, 'yields', '*')))
    for f in stored:
        n = 0
        for r in list(openpyxl.load_workbook(f, read_only=True, data_only=True).worksheets[0].iter_rows(values_only=True))[2:]:
            if not r or not r[0] or r[10] is None: continue
            try: yr = int(r[9]); v = float(r[10])
            except Exception: Q.append({'src':'yields','why':'unreadable year or yield','row':[str(x) for x in r[:11]]}); continue
            st, co, cr = str(r[2]).zfill(2), str(r[5]).zfill(3), str(r[0]).zfill(4)
            co = REMAP.get((st, co), co)
            lim = {'0041': 350, '0081': 110, '0011': 160}.get(cr, 400)
            if st not in STATES or not (1950 <= yr <= TODAY.year + 1) or not (0 < v <= lim):
                Q.append({'src':'yields','why':f'out of range (yield {v}, year {yr})','st':st,'co':co,'crop':cr,'yr':yr}); continue
            best[(yr, st, co, cr, str(r[7]))] = [yr, st, r[4], co, fx(str(r[6]).strip()), cr, r[1], str(r[7]), r[8], v]; n += 1
        files.append([re.sub(r'^\d+_[0-9a-f]+_', '', os.path.basename(f)).split('-', 1)[-1], n])
    rows = sorted(best.values())
    json.dump({'source':'RMA County Yields Report','files':files,'rows':rows}, open(os.path.join(OUT,'yields.json'),'w'), separators=(',',':'))
    json.dump({'source':'USDA NASS county_list.txt (Agricultural Statistics Districts)','map':{k:v[0] for k,v in xw.items()},'names':dn}, open(os.path.join(OUT,'districts.json'),'w'), separators=(',',':'))
    return rows, {(r[1], r[3]): r[4] for r in rows}

# ---------------------------------------------------------------- Iowa Summary of Business report exports
def build_plans(yrows, CN):
    import openpyxl, warnings; warnings.filterwarnings('ignore')
    names = {}; crops = {}
    for r in yrows: names[(r[2], re.sub(r'[^a-z]', '', r[4].lower()))] = (r[1], r[3]); crops[r[6]] = r[5]
    ALIAS = {('IA','eastpottawattamie'):('IA','pottawattamie')}
    slices = {}; miss = collections.Counter(); files = []; skipped_yrs = collections.Counter()
    for f in sorted(glob.glob(os.path.join(STORE, 'plans', '*'))):
        rows = list(openpyxl.load_workbook(f, read_only=True, data_only=True).worksheets[0].iter_rows(values_only=True))
        h = [str(x).strip() for x in rows[0]]; ix = {k: i for i, k in enumerate(h)}; got = collections.defaultdict(list)
        for r in rows[1:]:
            if not r or not r[0]: continue
            g = lambda k: r[ix[k]] if k in ix else None
            if not (g('State Abbrv') == 'IA' and int(g('Reinsurance Year')) >= 2013): skipped_yrs[(g('State Abbrv'), int(g('Reinsurance Year')))] += 1; continue   # earlier years come from the coverage-level files
            key = (g('State Abbrv'), re.sub(r'[^a-z]', '', str(g('County Name')).lower())); key = ALIAS.get(key, key)
            if key not in names: miss[key] += 1; continue
            st, co = names[key]; num = lambda k: float(g(k) or 0); cr = crops.get(g('Commodity Name'), g('Commodity Name'))
            got[(int(g('Reinsurance Year')), st, cr)].append([int(g('Reinsurance Year')), st, g('State Abbrv'), co, CN[(st, co)], cr, g('Commodity Name'), g('Ins Plan Abbrv'), g('Ins Plan Abbrv'),
                'CAT' if g('Delivery Type Code') == 'RCAT' else 'Buy-up', round(num('Cov. Level Percent'), 2), num('Policies Earning Prem'), num('Policies Indemnified'), num('Quantity'),
                num('Liabilities ($)'), num('Total Prem ($)'), num('Subsidy ($)'), num('Indemnity ($)'), num('Policies Sold'), g('Quantity Type'), '', '', '', num('Companion/Endorsed Acres')])
        for k, v in got.items(): slices[k] = v           # a newer export replaces the same year/state/crop
        files.append([re.sub(r'^\d+_[0-9a-f]+_', '', os.path.basename(f)).split('-', 1)[-1], sum(len(v) for v in got.values())])
    out = [r for k in sorted(slices) for r in slices[k]]
    json.dump({'source':'RMA Summary of Business report','files':files,'rows':out}, open(os.path.join(OUT,'plans.json'),'w'), separators=(',',':'))
    return {'rows': len(out), 'skipped_overlap': {f'{a} {b}': n for (a, b), n in sorted(skipped_yrs.items())}, 'unmatched_counties': dict((f'{a} {b}', n) for (a, b), n in miss.items())}

# ---------------------------------------------------------------- expected county yields / T-yields from the user's own workbooks
ST_ABBR = {'IL':'17','IN':'18','IA':'19','KS':'20','KY':'21','MI':'26','MN':'27','MO':'29','NE':'31','ND':'38','OH':'39','SD':'46','WI':'55'}
ST_NAME = {'ILLINOIS':'IL','INDIANA':'IN','IOWA':'IA','KANSAS':'KS','KENTUCKY':'KY','MICHIGAN':'MI','MINNESOTA':'MN','MISSOURI':'MO','NEBRASKA':'NE','NORTH DAKOTA':'ND','OHIO':'OH','SOUTH DAKOTA':'SD','WISCONSIN':'WI'}
def ecyuser_parse(xlsx, name):
    """A sheet with a 'County' column and columns like '2027 ECY' / '2026 T YIELD'."""
    import openpyxl, warnings; warnings.filterwarnings('ignore')
    wb = openpyxl.load_workbook(xlsx, data_only=True); nmu = re.sub(r'[_\-.]+', ' ', name).upper(); up = (nmu + ' ' + ' '.join(wb.sheetnames)).upper()
    crop = '0081' if re.search(r'SOY|BEAN', nmu) else '0011' if 'WHEAT' in nmu else '0041' if 'CORN' in nmu or not re.search(r'SOY|BEAN', up) else '0081'
    ab = next((a for n, a in ST_NAME.items() if n in nmu), None) or next((a for a in ST_ABBR if re.search(r'\b' + a + r'\b', nmu)), None) or next((a for n, a in ST_NAME.items() if n in up), 'IA'); st = ST_ABBR[ab]
    yrows = jload(os.path.join(OUT, 'yields.json'))['rows']; key = lambda x: re.sub(r'[^a-z]', '', str(x).lower())
    nm = {key(r[4]): r[3] for r in yrows if r[1] == st}; nm.update({key(v): k[2:] for k, v in (jload(os.path.join(OUT, 'ecy.json'), {}) or {}).get('names', {}).items() if k[:2] == st and key(v) not in nm}); nm.update({'pottawattamieeast': '155', 'eastpottawattamie': '155', 'pottawattamiewest': '155', 'westpottawattamie': '155'})
    up2 = nmu
    prac = 'I' if re.search(r'\bIRR\b', up2) and not re.search(r'NON[ -]?IRR', up2) else 'N'
    out = {'st': st, 'crop': crop, 'prac': prac, 'name': name, 'ecy': {}, 'ty': {}, 'unmatched': []}
    fy = re.search(r'(20\d\d)', name)
    single = None
    for ws in wb.worksheets:   # Nebraska-style map workbook: one value column under a CORN / SOYBEANS heading, year in the file name
        rows = list(ws.iter_rows(values_only=True))
        for i, r in enumerate(rows[:12]):
            cells = [str(x).strip() if x is not None else '' for x in r]
            if 'County' in cells and any(c in ('CORN', 'SOYBEANS') for c in cells) and not any(re.match(r'^\d{4}\s+(ECY|T YIELD)$', c, re.I) for c in cells):
                ci = cells.index('County'); hc = cells[ci+1] if ci + 1 < len(cells) else ''
                if hc in ('CORN', 'SOYBEANS'): out['crop'] = '0041' if hc == 'CORN' else '0081'
                sub = [str(x).strip().upper() if x is not None else '' for x in (rows[i+1] if i + 1 < len(rows) else [])]
                if 'IRR' in sub[ci+1:ci+2] and not re.search(r'NON', ' '.join(sub[ci+1:ci+2])): out['prac'] = 'I'
                single = (ws, i, ci); break
        if single: break
    if single and fy:
        ws, i, ci = single; rows = list(ws.iter_rows(values_only=True))
        for r2 in rows[i+1:]:
            if not r2 or r2[ci] in (None, '') or not isinstance(r2[ci+1] if ci + 1 < len(r2) else None, (int, float)): continue
            co = nm.get(key(r2[ci]))
            if not co: out['unmatched'].append(str(r2[ci])); continue
            v = float(r2[ci+1])
            if 0 < v < 400: out['ecy'].setdefault(fy.group(1), {})[co] = v
        return out
    for ws in wb.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        for i, r in enumerate(rows[:15]):
            cells = [str(x).strip() if x is not None else '' for x in r]
            if 'County' not in cells: continue
            ci = cells.index('County'); cols = {}
            for j, h in enumerate(cells):
                mm = re.match(r'^(\d{4})\s+(ECY|T YIELD)$', h, re.I)
                if mm: cols[j] = (int(mm.group(1)), 'ecy' if mm.group(2).upper() == 'ECY' else 'ty')
            for r2 in rows[i+1:]:
                if not r2 or r2[ci] in (None, ''): continue
                co = nm.get(key(r2[ci]))
                if not co: out['unmatched'].append(str(r2[ci])); continue
                for j, (yr, kind) in cols.items():
                    v = r2[j] if j < len(r2) else None
                    if isinstance(v, (int, float)) and 0 < v < 400: out[kind].setdefault(str(yr), {})[co] = float(v)
            break
    return out

def tytable_parse(xlsx, name):
    """A historical county T-yield table: a County column, crop headings (Corn / Soybeans) over '2008 T Yield' ... columns.
    Returns one ecyuser-style record per crop (T-yields only)."""
    import openpyxl, warnings; warnings.filterwarnings('ignore')
    wb = openpyxl.load_workbook(xlsx, data_only=True); nmu = re.sub(r'[_\-.]+', ' ', name).upper()
    ab = next((a for n, a in ST_NAME.items() if n in nmu), None) or next((a for a in ST_ABBR if re.search(r'\b' + a + r'\b', nmu)), None) or 'IA'; st = ST_ABBR[ab]
    yrows = jload(os.path.join(OUT, 'yields.json'))['rows']; key = lambda x: re.sub(r'[^a-z]', '', str(x).lower())
    nm = {key(r[4]): r[3] for r in yrows if r[1] == st}; nm.update({'pottawattamieeast': '155', 'eastpottawattamie': '155', 'pottawattamiewest': '155', 'westpottawattamie': '155'})
    recs = {}
    for ws in wb.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        for i, r in enumerate(rows[:15]):
            cells = [str(x).strip() if x is not None else '' for x in r]
            if 'County' not in cells: continue
            ci = cells.index('County'); hdr = [str(x).strip() if x is not None else '' for x in (rows[i+1] if i + 1 < len(rows) else [])]
            crop = None; cols = {}
            for j in range(len(hdr)):
                g = cells[j].upper() if j < len(cells) else ''
                if g.startswith('CORN'): crop = '0041'
                elif g.startswith('SOY') or g.startswith('BEAN'): crop = '0081'
                elif g.startswith('WHEAT'): crop = '0011'
                mm = re.match(r'^(\d{4})\s+T\s*YIELD$', hdr[j], re.I)
                if mm and crop: cols[j] = (crop, mm.group(1))
            for r2 in rows[i+2:]:
                if not r2 or r2[ci] in (None, ''): continue
                co = nm.get(key(r2[ci]))
                if not co: recs.setdefault('_un', []).append(str(r2[ci])); continue
                for j, (cr, yr) in cols.items():
                    v = r2[j] if j < len(r2) else None
                    if isinstance(v, (int, float)) and 0 < v < 400:
                        rec = recs.setdefault(cr, {'st': st, 'crop': cr, 'prac': 'N', 'name': name, 'ecy': {}, 'ty': {}, 'unmatched': []}); rec['ty'].setdefault(yr, {})[co] = float(v)
            break
    un = recs.pop('_un', [])
    for rec in recs.values(): rec['unmatched'] = sorted(set(un))
    return list(recs.values())

def refwb_parse(xlsx, name):
    """Your own county-by-year yield grids (sheets with a 'County' column and year columns). Kept for checking, not published."""
    import openpyxl, warnings; warnings.filterwarnings('ignore')
    wb = openpyxl.load_workbook(xlsx, data_only=True); up = name.upper()
    up = re.sub(r'[_\-.]+', ' ', up)
    ab = next((a for n, a in ST_NAME.items() if n in up), None) or next((a for a in ST_ABBR if re.search(r'\b' + a + r'\b', up)), 'IA'); st = ST_ABBR[ab]
    yrows = jload(os.path.join(OUT, 'yields.json'))['rows']; key = lambda x: re.sub(r'[^a-z]', '', str(x).lower())
    nm = {key(r[4]): r[3] for r in yrows if r[1] == st}; nm.update({'obrien': '141'} if st == '19' else {})
    out = {'st': st, 'name': name, 'sheets': {}}
    for ws in wb.worksheets:
        t = ws.title.upper(); crop = '0081' if re.search(r'BEAN|SOY', t) else '0011' if 'WHEAT' in t else '0041'
        rows = list(ws.iter_rows(values_only=True))
        hi = next((i for i, r in enumerate(rows[:15]) if r and str(r[0] or '').strip() == 'County'), None)
        if hi is None: continue
        H = rows[hi]; S = rows[hi-1] if hi else ()
        cols = []
        for j, h in enumerate(H):
            mm = re.match(r'^\s*(\d{4,5})\s*(NASS|RMA)?\s*$', str(h or ''))
            if isinstance(h, int) and 1950 < h < 2100: cols.append((j, h, str(S[j]).strip() if j < len(S) and S[j] else ''))
            elif mm and mm.group(2): g = mm.group(1); yv = int(g) if len(g) == 4 else int(g[:2] + g[-2:]); cols.append((j, yv, mm.group(2) + ((' ' + str(S[j]).strip()) if j < len(S) and S[j] else '')))
        if not cols: continue
        vals = []
        for r in rows[hi+1:]:
            if not r or not r[0]: continue
            co = nm.get(key(r[0]))
            if not co: continue
            for j, yv, lab in cols:
                v = r[j] if j < len(r) else None
                if isinstance(v, (int, float)): vals.append([co, yv, float(v), lab])
        if vals: out['sheets'][ws.title.strip()] = {'crop': crop, 'vals': vals}
    return out

# ---------------------------------------------------------------- SCO/ECO expected county yields
def ecy_parse(path, out):
    import openpyxl, warnings; warnings.filterwarnings('ignore')
    num = lambda v: (lambda: float(v))() if v not in (None, '') and re.match(r'^-?[\d.]+$', str(v)) else None
    ind = lambda a: ''.join('P' if v == 'P' else ('-' if v == '-' else '.') for v in a)
    def mg(a, b): return b if not a else ''.join(y if x == '.' else x for x, y in zip(a, b))
    rows = openpyxl.load_workbook(path, read_only=True).worksheets[0].iter_rows(values_only=True); next(rows); next(rows); seen = set()
    for r in rows:
        if not r or not r[0]: continue
        if r[27] and str(r[27]) != '997': continue
        k = '|'.join(map(str, (int(r[0]), r[4], r[7], r[1], r[12], r[14], r[26])))
        if k not in seen: out.pop(k, None); seen.add(k)     # a newer file replaces the record, then fills it
        rec = out.get(k)
        if not rec: rec = dict(e=num(r[31]), f=num(r[32]), pp=num(r[33]), er=num(r[34]), hp=num(r[35]), fr=num(r[36]), cn=r[8], sco=None, eco=None); out[k] = rec
        else:
            for a, i in (('e',31),('f',32),('pp',33),('er',34),('hp',35),('fr',36)):
                if rec[a] is None: rec[a] = num(r[i])
        rec['sco'] = mg(rec['sco'], ind(r[37:40])); rec['eco'] = mg(rec['eco'], ind(r[40:43]))
def ecy_merge(path):
    p = os.path.join(STORE, 'ecy', 'raw.json.gz'); raw = jload(p, {}); ecy_parse(path, raw); jsave(p, raw)
def build_ecy(Q):
    d = jload(os.path.join(STORE, 'ecy', 'raw.json.gz'), {}); best = {}
    def rank(crop, ty, pr):
        if crop == '0041':
            if ty != 'Grain': return None
            return (0, 'I' if pr == 'Irrigated' else 'N') if pr in ('Irrigated', 'Non-Irrigated') else None
        tyr = {'Commodity': 0, 'No Type Specified': 1}.get(ty)
        if tyr is None: return None
        m = {'Irrigated':(0,'I'),'Non-Irrigated':(0,'N'),'Nfac (Irrigated)':(1,'I'),'Nfac (Non-Irrigated)':(1,'N')}.get(pr)
        return (tyr*10 + m[0], m[1]) if m else None
    for k, v in d.items():
        yr, st, co, crop, ty, pr, cp = k.split('|'); r = rank(crop, ty, pr)
        if not r or v['e'] is None: continue
        if not (0 < v['e'] < 400): Q.append({'src':'ecy','why':f"expected yield {v['e']} out of range",'st':st,'co':co,'crop':crop,'yr':int(yr)}); continue
        kk = (int(yr), st, co, crop, r[1])
        if kk not in best or r[0] < best[kk][0]: best[kk] = (r[0], v, cp)
    rows = []; names = {}
    for (yr, st, co, crop, p), (rk, v, cp) in sorted(best.items()):
        names[st+co] = fx(v['cn'])
        rows.append([yr, st, co, crop, p, v['e'], v['f'], v['pp'], v['er'], v['hp'], v['fr'], v['sco'] or '', v['eco'] or '', 1 if rk % 10 == 1 else 0])
    have = {(r[0], r[1], r[2], r[3], r[4]) for r in rows}; rk = {(r[0], r[1], r[2], r[3], r[4]): r for r in rows}; ty = {}; added = 0; mism = []
    UF = [jload(f) for f in sorted(glob.glob(os.path.join(STORE, 'ecyuser', '*.json')))]
    UV = {}
    for u in UF:
        for yr, m in u['ecy'].items():
            for co, v in m.items(): UV[(int(yr), u['st'], co, u['crop'], u.get('prac', 'N'))] = (v, u['name'])
    everN = {(k[1], k[2], k[3]) for k in rk if k[4] == 'N'}
    for (yr, st, co, cr, p), (v, nmf) in sorted(UV.items()):
        k = (yr, st, co, cr, p)
        if k in have:
            if abs(rk[k][5] - v) > 0.05: mism.append((k, rk[k][5], v, nmf))
            continue
        other = UV.get((yr, st, co, cr, 'N' if p == 'I' else 'I'))
        if other and abs(other[0] - v) < 0.05:   # same number given for both practices
            pI, pN = rk.get((yr - 1, st, co, cr, 'I')), rk.get((yr - 1, st, co, cr, 'N'))
            if p == 'I' and pI and pN and pI[5] > pN[5] * 1.10 and abs(v - pN[5]) < abs(v - pI[5]):
                Q.append({'src': 'ecyuser', 'why': f'irrigated {yr} value {v} in {nmf} equals the non-irrigated value; RMA {yr-1} had irrigated {pI[5]} vs non-irrigated {pN[5]}, so this looks like the dryland number in the irrigated column and was left out', 'st': st, 'co': co, 'crop': cr, 'yr': yr}); continue
            if p == 'N' and (st, co, cr) not in everN:
                Q.append({'src': 'ecyuser', 'why': f'non-irrigated {yr} value {v} in {nmf} repeats the irrigated value, and RMA has never published a non-irrigated expected yield here (irrigated-only county), so it was left out', 'st': st, 'co': co, 'crop': cr, 'yr': yr}); continue
        prev = rk.get((yr - 1, st, co, cr, p))
        if prev and abs(v / prev[5] - 1) > 0.10:
            note = ' RMA used one number for both practices last year; your file separates them.' if rk.get((yr - 1, st, co, cr, 'I' if p == 'N' else 'N')) and abs(rk[(yr - 1, st, co, cr, 'I' if p == 'N' else 'N')][5] - prev[5]) < 0.05 else ''
            Q.append({'src': 'ecyuser', 'check': 1, 'why': f'{"irrigated" if p == "I" else "non-irrigated"} {yr} expected yield {v} in {nmf} moves {(v / prev[5] - 1) * 100:+.0f}% from RMA\'s {yr-1} {prev[5]}; kept.' + note, 'st': st, 'co': co, 'crop': cr, 'yr': yr})
        rows.append([yr, st, co, cr, p, v, None, None, None, None, None, '', '', 0, 'u']); have.add(k); rk[k] = rows[-1]; added += 1
    for u in UF:
        st, cr = u['st'], u['crop']
        for yr, m in u.get('ty', {}).items():
            frac = sum(1 for v in m.values() if abs(v - round(v)) > 1e-6) / max(1, len(m))
            if frac > 0.5:   # RMA T-yields are whole bushels; a column of decimals is some other series
                Q.append({'src': 'ecyuser', 'why': f'the {yr} "T Yield" column in {u["name"]} holds decimals ({len(m)} counties, e.g. {next(iter(m.values()))}); RMA T-yields are whole bushels and FSA\'s {yr} T-yields differ, so this column was left out as a T-yield', 'st': st, 'crop': cr, 'yr': int(yr)}); continue
            for co, v in m.items(): ty.setdefault(st + co + '|' + cr, {})[yr] = v
    # compare with the T-yields FSA uses for ARC-CO (farmdoc file: stored as 80% of the T-yield)
    A2R = {1: '0041', 2: '0081', 3: '0011'}; fsa = {}
    for f in glob.glob(os.path.join(OUT, 'arc', 'arc_*.json')):
        for r in jload(f)['rows']:
            if r['c'] in A2R and r['t'] in (2, 3): fsa.setdefault(r['k'] + '|' + A2R[r['c']], r['ty'])
    cmp = collections.Counter(); offs = collections.defaultdict(list)
    # a column pasted one row off: from some county down, each value equals FSA's value for the next county alphabetically
    for (st0, cr0) in {(k[:2], k.split('|')[1]) for k in ty}:
        cos = sorted([k for k in ty if k[:2] == st0 and k.endswith('|' + cr0)], key=lambda k: names.get(k[:5], k))
        for yr in sorted({y for k in cos for y in ty[k]}):
            seq = [(k, ty[k].get(yr), (fsa.get(k) or {}).get(str(yr))) for k in cos]
            hits = [i for i in range(len(seq) - 1) if seq[i][1] is not None and seq[i][2] is not None and seq[i+1][2] is not None and abs(seq[i][1] - seq[i][2] / 0.8) >= 0.6 and abs(seq[i][1] - seq[i+1][2] / 0.8) < 0.6]
            if len(hits) >= 5:
                first = names.get(seq[hits[0]][0][:5], seq[hits[0]][0])
                for i in hits: ty[seq[i][0]].pop(yr, None)
                Q.append({'src': 'ecyuser', 'why': f'{yr} {"corn" if cr0 == "0041" else "soybean"} T-yields in your table look pasted one row off from {first} County down: {len(hits)} counties show the value of the county below them in FSA\'s list. Those {len(hits)} values were left out', 'st': st0, 'crop': cr0, 'yr': int(yr)})
    for k, m in ty.items():
        f = fsa.get(k)
        if not f: continue
        for yr, v in m.items():
            fv = f.get(str(yr))
            if fv is None: continue
            d = v - fv / 0.8; cmp['n'] += 1
            if abs(d) < 0.6: cmp['same'] += 1
            elif abs(d) <= 2: cmp['near'] += 1; offs[(k[:2], k.split('|')[1], int(yr))].append(round(d, 1))
            else: cmp['far'] += 1; offs[(k[:2], k.split('|')[1], int(yr))].append(round(d, 1))
    if cmp['n']:
        Q.append({'src': 'ecyuser', 'check': 1, 'why': f"your T-yields vs FSA's ARC-CO T-yields: {cmp['same']} of {cmp['n']} county-years identical, {cmp['near']} within 2 bu, {cmp['far']} further apart. ARC-CO uses FSA's, which reproduce FSA's published benchmark yields exactly; yours are shown alongside", 'st': '19'})
        for (st, cr, yr), L in sorted(offs.items()):
            if len(L) >= 10: Q.append({'src': 'ecyuser', 'check': 1, 'why': f'{yr} {"corn" if cr == "0041" else "soybean"} T-yields: {len(L)} counties differ from FSA by {min(L):+g} to {max(L):+g} bu', 'st': st, 'crop': cr, 'yr': yr})
        for x in u['unmatched']: Q.append({'src': 'ecyuser', 'why': f'county name "{x}" in {u["name"]} not recognized', 'st': st})
    mg = collections.defaultdict(list)
    for (yr, st, co, cr, p), a, b, nmf in mism: mg[(nmf, yr, st, cr)].append((co, a, b))
    for (nmf, yr, st, cr), L in mg.items():
        if len(L) <= 3:
            for co, a, b in L:
                oth = [y2 for (y2, s2, c2, r2, p2), row in rk.items() if s2 == st and c2 == co and r2 == cr and p2 == 'N' and y2 != yr and abs(row[5] - b) < 0.05]
                why = f'equals RMA\'s {oth[0]} value, so it looks carried over from that year' if oth else ('within rounding or a small RMA revision' if abs(a - b) <= 0.35 else 'no RMA year matches it')
                Q.append({'src': 'ecyuser', 'check': 1, 'why': f'your file {nmf} has {b} for {yr} but RMA has {a} ({why}); RMA kept', 'st': st, 'co': co, 'crop': cr, 'yr': yr})
        else:
            co, a, b = L[0]; Q.append({'src': 'ecyuser', 'why': f'{len(L)} counties in your file {nmf} list a {yr} expected yield that differs from RMA\'s (e.g. county {co}: {b} vs RMA {a}); none match RMA, so the column is probably a different series. RMA\'s figures were kept', 'st': st, 'crop': cr, 'yr': yr})
    rows.sort(key=lambda r: (r[0], r[1], r[2], r[3], r[4]))
    asof = manifest()['asOf'].get('ecy', TODAY.isoformat())
    json.dump({'cols':['yr','st','co','crop','prac','expYield','finalYield','projPrice','expRev','harvPrice','finalRev','scoInd','ecoInd','nfac','src'],'names':names,'rows':rows,'asOf':asof,'ty':{k: sorted([int(y), v] for y, v in m.items()) for k, m in ty.items()},'userRows':added}, open(os.path.join(OUT,'ecy.json'),'w'), separators=(',',':'))
    return {'rows': len(rows), 'years': sorted({r[0] for r in rows}), 'fromYourFiles': added, 'tYields': sum(len(m) for m in ty.values())}

# ---------------------------------------------------------------- NASS Quick Stats
def open_csv(p): return io.TextIOWrapper(gzip.open(p, 'rb'), encoding='utf-8-sig') if p.endswith('.gz') else open(p, encoding='utf-8-sig')
def build_nass():
    CROP = {'CORN':'0041','SOYBEANS':'0081','WHEAT':'0011'}
    data = {}; names = {}; irr = {}; cls = {}
    def num(v):
        v = v.strip().replace(',', '')
        try: return float(v)
        except Exception: return None
    withheld = 0
    for f in sorted(glob.glob(os.path.join(STORE, 'nass', '*.gz'))):
        for r in csv.DictReader(open_csv(f)):
            if r.get('Program') != 'SURVEY': continue
            lvl = r['Geo Level']; st = r['State ANSI'].zfill(2)
            if lvl == 'COUNTY':
                if not r['County ANSI']: continue
                co = r['County ANSI'].zfill(3); co = REMAP.get((st, co), co); names[st+co] = fx(r['County'].title())
            elif lvl == 'STATE': co = '000'
            else: continue
            if r['Period'] != 'YEAR': continue
            c = CROP.get(r['Commodity']); it = r['Data Item']
            if not c: continue
            k = (int(r['Year']), st, co, c); d = data.setdefault(k, [None, None, None]); v = num(r['Value']); c0 = r['Commodity']
            if v is None and '(D)' in r['Value']: withheld += 1
            if it == c0+' - ACRES PLANTED': d[0] = v
            elif it in (c0+' - ACRES HARVESTED', c0+', GRAIN - ACRES HARVESTED'): d[1] = v
            elif it in (c0+' - YIELD, MEASURED IN BU / ACRE', c0+', GRAIN - YIELD, MEASURED IN BU / ACRE'): d[2] = v
            elif c == '0011' and (it.startswith('WHEAT, WINTER - ') or it.startswith('WHEAT, SPRING, (EXCL DURUM) - ') or it.startswith('WHEAT, SPRING, DURUM - ')):
                cl = it.split(' - ')[0]; x = cls.setdefault((int(r['Year']), st, co), {}).setdefault(cl, [None, None, None])
                if it.endswith('ACRES PLANTED'): x[0] = v
                elif it.endswith('ACRES HARVESTED'): x[1] = v
                elif 'YIELD' in it: x[2] = v
            elif 'IRRIGATED' in it and ('YIELD' in it or 'ACRES HARVESTED' in it):
                kk = (int(r['Year']), st, co, c); x = irr.setdefault(kk, [None]*4); ni = 'NON-IRRIGATED' in it; y = 'YIELD' in it
                x[(1 if ni else 0) + (0 if y else 2)] = v
    for (yr, st, co), cs in cls.items():   # wheat: combine winter, spring and durum classes (NASS reports them separately from 2008)
        d = data.setdefault((yr, st, co, '0011'), [None, None, None])
        if d[2] is not None: continue
        pl = sum(x[0] or 0 for x in cs.values()); hv = sum(x[1] or 0 for x in cs.values() if x[2] is not None); pr = sum((x[1] or 0)*x[2] for x in cs.values() if x[2] is not None)
        d[0] = d[0] or (pl or None); d[1] = d[1] or (hv or None); d[2] = round(pr/hv, 1) if hv else None
    rows = [[k[0], k[1], k[2], k[3], *v] for k, v in sorted(data.items()) if any(x is not None for x in v)]
    lastC = max([r[0] for r in rows if r[2] != '000' and r[6] is not None] or [0]); lastS = max([r[0] for r in rows if r[2] == '000' and r[6] is not None] or [0])
    json.dump({'rows':rows,'irr':[[*k, *v] for k, v in sorted(irr.items())],'names':names,'asOf':manifest()['asOf'].get('nass', TODAY.isoformat()),'lastCounty':lastC,'lastState':lastS}, open(os.path.join(OUT,'nass.json'),'w'), separators=(',',':'))
    return {'rows': len(rows), 'lastCounty': lastC, 'lastState': lastS, 'withheld': withheld}

# ---------------------------------------------------------------- drought + crop condition
def build_sea():
    dm = {}
    for f in sorted(glob.glob(os.path.join(STORE, 'drought', '*.gz'))):
        for r in csv.DictReader(open_csv(f)):
            fp = r['FIPS'].zfill(5)
            if fp[:2] not in STATES: continue
            dm[(fp, r['ValidStart'])] = [float(r[k]) for k in ('D0','D1','D2','D3','D4')]
    dates = sorted({d for _, d in dm}); di = {d: i for i, d in enumerate(dates)}
    rows = [[fp, di[d], *[round(x, 1) for x in v]] for (fp, d), v in sorted(dm.items())]
    cond = {}; CR = {'CORN':'0041','SOYBEANS':'0081'}
    for f in sorted(glob.glob(os.path.join(STORE, 'nass', '*.gz'))):
        rd = csv.DictReader(open_csv(f))
        if 'Week Ending' not in (rd.fieldnames or []): continue
        for r in rd:
            if 'CONDITION' not in r['Data Item'] or r['Geo Level'] != 'STATE' or r['Commodity'] not in CR: continue
            try: v = float(r['Value'])
            except Exception: continue
            cond.setdefault((int(r['Year']), r['Week Ending'], r['State ANSI'].zfill(2), CR[r['Commodity']]), {})[r['Data Item'].split('PCT ')[-1]] = v
    crows = [[*k, v.get('EXCELLENT',0), v.get('GOOD',0), v.get('FAIR',0), v.get('POOR',0), v.get('VERY POOR',0)] for k, v in sorted(cond.items())]
    json.dump({'cond':crows,'dm':{'dates':dates,'rows':rows}}, open(os.path.join(OUT,'sea.json'),'w'), separators=(',',':'))
    return {'droughtWeeks': len(dates), 'lastDrought': dates[-1] if dates else None, 'conditionRows': len(crows)}

# ---------------------------------------------------------------- browser steps: precompute + tests
def serve():
    p = subprocess.Popen([sys.executable, '-m', 'http.server', '8765'], cwd=OUT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); time.sleep(1); return p
def gz_all():
    """Write NAME.gz next to each data file (and arc/arc_SS.json) so the page loads 5-10x fewer bytes; the app falls back to the plain file."""
    import gzip
    for f in GZ + [os.path.relpath(p, OUT) for p in glob.glob(os.path.join(OUT, 'arc', 'arc_*.json'))]:
        src = os.path.join(OUT, f)
        if not os.path.exists(src): continue
        dst = src + '.gz.txt'   # gzip, then base64 so it is served as text
        if os.path.exists(dst) and os.path.getmtime(dst) >= os.path.getmtime(src): continue
        open(dst, 'w').write(base64.b64encode(gzip.compress(open(src, 'rb').read(), compresslevel=9, mtime=0)).decode())
def browser_steps(do_agg=True, do_test=True):
    gz_all()
    """Precompute county totals using the app's own logic, then load every tab and fail on any page error."""
    from playwright.sync_api import sync_playwright
    srv = serve(); res = {'errors': [], 'views': {}}
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch(); pg = b.new_page(viewport={'width': 1280, 'height': 1000}); errs = []
            pg.on('pageerror', lambda e: errs.append(str(e)))
            pg.route('**/*', lambda r: r.abort() if ('cdnjs' in r.request.url or 'fonts.' in r.request.url) else r.continue_())
            pg.goto('http://localhost:8765/#profile'); pg.wait_for_function('window.__cim', timeout=60000); pg.wait_for_timeout(3000)
            if do_agg:
                agg = pg.evaluate('(async()=>JSON.stringify(await window.__cim.buildAgg()))()')
                open(os.path.join(OUT, 'agg.json'), 'w').write(agg); res['aggKB'] = len(agg)//1024
                pg.reload(); pg.wait_for_function('window.__cim', timeout=60000); pg.wait_for_timeout(2000)
            if do_test:
                views = ['#profile?st=19&co=169&crop=0041','#coverage','#clients','#meeting','#arc','#irrigation','#builder','#top','#mix','#production','#expected','#nass','#loss','#season','#map','#query','#news','#sources','#health','#help','#profile?st=17&co=113&crop=0081']
                for v in views:
                    n0 = len(errs); pg.evaluate(f"location.hash={json.dumps(v)}"); pg.wait_for_timeout(4500)
                    txt = pg.evaluate("(document.querySelector('section.band:not([hidden])')||document.body).innerText.length")
                    res['views'][v] = {'chars': txt, 'errors': errs[n0:]}
                    if txt < 200: errs.append(f'{v}: page looks empty ({txt} characters)')
                res['errors'] = errs
            b.close()
    finally: srv.kill()
    return res

# ---------------------------------------------------------------- release, change report, rollback
def snapshot_stats():
    y = jload(os.path.join(OUT, 'yields.json')); n = jload(os.path.join(OUT, 'nass.json')); e = jload(os.path.join(OUT, 'ecy.json'))
    ymap = {f'{r[0]}|{r[1]}{r[3]}|{r[5]}|{r[7]}': r[9] for r in y['rows']}
    sobm = jload(os.path.join(OUT, 'sob', 'meta.json'))
    col = json.loads(zlib.decompress(base64.b64decode(open(os.path.join(OUT, 'col.txt')).read())))
    colY = collections.Counter(); [colY.update({r[0]: r[5]}) for r in col['rows']]
    ec = collections.Counter(f'{r[0]}|{r[1]}|{r[3]}|{r[4]}' for r in e['rows'])
    return {'ecyCount': dict(ec), 'yields': ymap, 'nassLast': [n['lastCounty'], n['lastState']], 'ecyYears': sorted({r[0] for r in e['rows']}), 'sob': sobm, 'colByYear': {str(k): v for k, v in colY.items()}}
def changes(prev, cur, names):
    out = []
    if not prev: return ['First release from the pipeline: no earlier release to compare with.']
    py, cy = prev['yields'], cur['yields']
    newk = [k for k in cy if k not in py]; rev = [(k, py[k], cy[k]) for k in cy if k in py and abs(cy[k]-py[k]) >= 0.05]
    if newk:
        yrs = collections.Counter(k.split('|')[0] for k in newk); out.append('New RMA county yields: ' + ', '.join(f'{n} for {y}' for y, n in sorted(yrs.items())) + '.')
    if rev:
        rev.sort(key=lambda x: -abs(x[2]-x[1]))
        out.append(f'{len(rev)} RMA county yields were revised. Largest: ' + '; '.join(f"{names.get(k.split('|')[1], k.split('|')[1])} {k.split('|')[0]} {CROPS.get(k.split('|')[2], '')} {a:.1f} → {b:.1f}" for k, a, b in rev[:5]) + '.')
    if cur['nassLast'] != prev['nassLast']: out.append(f"NASS now runs through {cur['nassLast'][0]} (county) and {cur['nassLast'][1]} (state).")
    ne = [y for y in cur['ecyYears'] if y not in prev['ecyYears']]
    if ne: out.append('New expected county yield years: ' + ', '.join(map(str, ne)) + '.')
    pc, cc = prev.get('ecyCount', {}), cur.get('ecyCount', {})
    grow = [(k, cc[k] - pc.get(k, 0)) for k in cc if cc[k] > pc.get(k, 0)]
    if grow and pc:
        sn = {v: k for k, v in ST_ABBR.items()}
        out.append('Expected county yields added: ' + '; '.join(f"{n} {sn.get(k.split('|')[1], k.split('|')[1])} {k.split('|')[0]} {CROPS[k.split('|')[2]].lower()} {'irrigated' if k.split('|')[3] == 'I' else 'non-irrigated'}" for k, n in sorted(grow)) + '.')
    for st, m in cur['sob'].items():
        p = prev['sob'].get(st)
        if p and (m['rows'] != p['rows'] or m['y1'] != p['y1']): out.append(f"Summary of Business, state {st}: {p['rows']:,} → {m['rows']:,} rows (through {m['y1']}).")
    for y, v in sorted(cur['colByYear'].items()):
        pv = prev['colByYear'].get(y)
        if pv is None: out.append(f'Cause of loss {y} added: ${v/1e6:,.1f}M of indemnity.')
        elif abs(v - pv) > max(1e5, pv*0.005): out.append(f'Cause of loss {y}: indemnity ${pv/1e6:,.1f}M → ${v/1e6:,.1f}M.')
    return out or ['No data changes since the last release.']
def release(summary, checks, browser):
    os.makedirs(REL, exist_ok=True); stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    prevs = sorted(d for d in os.listdir(REL) if os.path.isdir(os.path.join(REL, d)))
    prev = jload(os.path.join(REL, prevs[-1], 'stats.json.gz')) if prevs else None
    cur = snapshot_stats(); y = jload(os.path.join(OUT, 'yields.json')); names = {r[1]+r[3]: f'{r[4]} {r[2]}' for r in y['rows']}
    gz_all()
    pub = [f for f in PUBLISH + [g + '.gz.txt' for g in GZ] + [os.path.relpath(p, OUT) for p in sorted(glob.glob(os.path.join(OUT, 'sob', 'sob_*.txt')) + glob.glob(os.path.join(OUT, 'arc', 'arc_*.json')) + glob.glob(os.path.join(OUT, 'arc', 'arc_*.json.gz.txt')) + glob.glob(os.path.join(OUT, 'col', '*')))] if os.path.exists(os.path.join(OUT, f))]
    cur['shas'] = {f: sha(os.path.join(OUT, f)) for f in pub}
    changed = [f for f in pub if not prev or prev.get('shas', {}).get(f) != cur['shas'][f]]
    ch = changes(prev, cur, names)
    rel = {'publish': changed, 'stamp': stamp, 'built': datetime.datetime.now().isoformat(timespec='minutes'), 'asOf': manifest()['asOf'], 'summary': summary, 'changes': ch,
           'checks': {k: v for k, v in checks['counts'].items()}, 'tests': {'views': len(browser.get('views', {})), 'errors': browser.get('errors', [])}, 'nameFixes': len(NAMEFIX_LOG)}
    json.dump(rel, open(os.path.join(OUT, 'release.json'), 'w'), indent=1); gz_all()
    d = os.path.join(REL, stamp); os.makedirs(d)
    jsave(os.path.join(d, 'stats.json.gz'), cur); json.dump(rel, open(os.path.join(d, 'release.json'), 'w'), indent=1)
    with tarfile.open(os.path.join(d, 'data.tar.gz'), 'w:gz') as t:            # data files, so this release can be put back
        for f in DATA_FILES + [os.path.relpath(p, OUT) for p in glob.glob(os.path.join(OUT, 'sob', 'sob_*.txt')) + glob.glob(os.path.join(OUT, 'arc', 'arc_*.json'))] + ['index.html']:
            if os.path.exists(os.path.join(OUT, f)): t.add(os.path.join(OUT, f), arcname=f)
    for old in prevs[:-2]: shutil.rmtree(os.path.join(REL, old), ignore_errors=True)   # keep the last 3 releases
    open(os.path.join(d, 'CHANGES.md'), 'w').write(f'# Release {stamp}\n\n' + '\n'.join('- ' + c for c in ch) + '\n')
    return rel
def rollback():
    prevs = sorted(d for d in os.listdir(REL) if os.path.isdir(os.path.join(REL, d)))
    if len(prevs) < 2: log('no earlier release to go back to'); return
    with tarfile.open(os.path.join(REL, prevs[-2], 'data.tar.gz')) as t: t.extractall(OUT)
    shutil.rmtree(os.path.join(REL, prevs[-1])); log('restored release', prevs[-2])

# ---------------------------------------------------------------- main build
def build_all(skip_browser=False):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import validate
    t = time.time(); Q = []; summary = {}
    os.makedirs(OUT, exist_ok=True)
    if not os.path.exists(os.path.join(OUT, 'index.html')): shutil.copy2(os.path.join(KIT, 'app', 'index.html'), os.path.join(OUT, 'index.html'))
    for f in ['iasum.json', 'arc_meta.json', 'geo.json', 'news.json']:          # static or separately maintained files
        if os.path.exists(os.path.join(STATIC, f)) and not os.path.exists(os.path.join(OUT, f)): shutil.copy2(os.path.join(STATIC, f), os.path.join(OUT, f))
    if os.path.isdir(os.path.join(STATIC, 'arc')) and not os.path.isdir(os.path.join(OUT, 'arc')): shutil.copytree(os.path.join(STATIC, 'arc'), os.path.join(OUT, 'arc'))
    yrows, CN = build_yields(Q); summary['yields'] = {'rows': len(yrows), 'counties': len(CN)}; log('yields', summary['yields'])
    summary['plans'] = build_plans(yrows, CN); log('plans', summary['plans']['rows'])
    summary['sob'] = build_sob(CN, Q); log('sob', summary['sob']['rows'])
    summary['col'] = build_col(); log('col', summary['col']['rows'])
    summary['ecy'] = build_ecy(Q); log('ecy', summary['ecy']['rows'])
    summary['nass'] = build_nass(); log('nass', summary['nass'])
    summary['sea'] = build_sea(); log('sea', summary['sea'])
    browser = {'errors': []}
    if not skip_browser:
        browser = browser_steps(do_agg=True, do_test=False); log('precomputed county totals', browser.get('aggKB'), 'KB')
    checks = validate.run(OUT, Q, NAMEFIX_LOG, STORE); log('checks', checks['counts'])
    if not skip_browser:
        browser = browser_steps(do_agg=False, do_test=True); log('tests', len(browser['views']), 'views,', len(browser['errors']), 'errors')
    rel = release(summary, checks, browser)
    ok = not browser['errors'] and checks['counts'].get('error', 0) == 0
    log(('READY TO PUBLISH' if ok else 'NOT READY: see errors above'), f'({time.time()-t:.0f}s)')
    log('files to publish:', ', '.join(rel['publish']) or 'none')
    for c in rel['changes']: log('  change:', c)
    return ok, rel

def bootstrap():
    """One time: file every original download in the store."""
    os.makedirs(STATIC, exist_ok=True)
    for f in ['xw_raw.txt', 'iasum.json', 'arc_meta.json', 'geo.json', 'news.json']:
        if os.path.exists(os.path.join(OUT, f)): shutil.copy2(os.path.join(OUT, f), os.path.join(STATIC, f))
    srcs = sorted(glob.glob('/home/claude/sob/zips/*.zip')) + sorted(glob.glob('/home/claude/col/zips/*.zip')) + sorted(glob.glob('/mnt/user-data/uploads/Downloads/colsom_*.zip'))
    srcs += sorted(glob.glob('/mnt/user-data/uploads/*.xlsx'), key=os.path.getmtime)
    srcs += sorted(glob.glob('/mnt/user-data/uploads/Downloads/*.csv')) + sorted(glob.glob('/mnt/user-data/uploads/Downloads/.Q6L2*')) + sorted(glob.glob('/home/claude/nass/in/*.csv'))
    new, skipped = ingest(srcs, quiet=True); log('filed', {k: len(v) for k, v in new.items()}, 'skipped', len(skipped))
    m = manifest(); m['asOf'].update({'sob': '2026-11-09', 'plans': '2026-11-23', 'yields': '2026-11-23', 'ecy': '2026-11-23', 'col': '2026-11-23', 'nass': '2026-11-23', 'drought': '2026-11-24'}); save_manifest(m)

if __name__ == '__main__':
    a = sys.argv[1:] or ['build']
    if a[0] == 'bootstrap': bootstrap()
    elif a[0] == 'update':
        inbox = a[a.index('--inbox')+1] if '--inbox' in a else os.path.join(KIT, 'inbox')
        files = [p for p in glob.glob(os.path.join(inbox, '**', '*'), recursive=True) + glob.glob(os.path.join(inbox, '**', '.*'), recursive=True) if os.path.isfile(p)]
        new, skipped = ingest(files); log('new files', {k: len(v) for k, v in new.items()})
        if not new and '--force' not in a: log('nothing new: no rebuild needed'); sys.exit(0)
        ok, _ = build_all('--no-browser' in a); sys.exit(0 if ok else 1)
    elif a[0] == 'build': ok, _ = build_all('--no-browser' in a); sys.exit(0 if ok else 1)
    elif a[0] == 'check':
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import validate; print(json.dumps(validate.run(OUT, [], NAMEFIX_LOG, STORE)['counts']))
    elif a[0] == 'rollback': rollback()
    elif a[0] == 'arcprices':
        # python3 cimdb.py arcprices "Corn=4.60,Soybeans=12.10,Wheat=6.20,Grain Sorghum=4.45,Barley=5.60,Oats=3.35" "USDA WASDE, Dec 9, 2026"
        vals = dict((k.strip(), float(v)) for k, v in (x.split('=') for x in a[1].split(','))); label = a[2] if len(a) > 2 else 'USDA WASDE'
        for d in (OUT, STATIC):
            f = os.path.join(d, 'arc_meta.json')
            if not os.path.exists(f): continue
            m = json.load(open(f))
            for k, v in vals.items():
                if k not in m['prices']: log('unknown crop', k); continue
                old = m['prices'][k]['proj']; m['prices'][k]['proj'] = v; m['prices'][k]['ps'] = label
                if d == OUT: log(f'{k}: {old} -> {v}')
            json.dump(m, open(f, 'w'), separators=(',', ':'))
        log('publish arc_meta.json')
    else: print(__doc__)
