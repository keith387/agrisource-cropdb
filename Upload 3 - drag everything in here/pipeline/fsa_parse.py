"""Parse FSA 'Crop Acreage Data' workbooks (fsa.usda.gov, one per crop year) into county planted acres by intended use.
usage: python3 fsa_parse.py OUT.json FILE.xlsx [FILE.xlsx ...]   (FSA_ALL=1 python3 fsa_parse.py fsa_us.json ... for the other states)
Corn = field corn only (sweet corn, popcorn and ornamental corn left out, as NASS does). Older files call silage 'Forage'.
Output rows: [year, st, co, crop, grain, seed, silage, other, failed, prevented, irrigated_planted]  (acres; corn 0041, soybeans 0081, wheat 0011)
'planted' columns are planted acres (FSA counts failed separately; NASS planted = FSA planted + failed)."""
import sys, re, json, os, openpyxl, warnings, collections
from multiprocessing import Pool
warnings.filterwarnings('ignore')
STS13 = {'17','18','19','20','21','26','27','29','31','38','39','46','55'}
STS = None if os.environ.get('FSA_ALL') else STS13   # FSA_ALL=1: every state except the 13 (written to fsa_us.json)
CROPS = {'0041','0081','0011'}
def use_cat(u):
    u = str(u or '').strip().lower()
    if u in ('gr','grain') or u.startswith('grain'): return 0
    if u in ('sd','se','seed') or u.startswith('seed'): return 1
    if u in ('si','sl','fg','silage','forage') or u.startswith('silage') or u.startswith('forage'): return 2   # FSA called corn silage 'Forage' (FG) in older years
    return 3
def norm(h): return re.sub(r'[^a-z]', '', str(h or '').lower())
def parse(path):
    yr = int(re.search(r'(20\d\d)_fsa', os.path.basename(path)).group(1))
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    cands = [ws for ws in wb.worksheets if ws.title.lower() in ('county_data', 'sheet1', 'data')] or wb.worksheets
    acc = collections.defaultdict(lambda: [0.0]*7); uses = collections.Counter()
    for ws in cands:
        it = ws.iter_rows(values_only=True); H = None
        for _ in range(6):
            r = next(it, None)
            if r and 'statecode' in [norm(x) for x in r] and any(norm(x) in ('cropcode',) for x in r): H = [norm(x) for x in r]; break
        if not H: continue
        ix = lambda *ks: next((H.index(k) for k in ks if k in H), None)
        iS, iC, iCr, iU, iI = ix('statecode'), ix('countycode'), ix('cropcode'), ix('intendeduse'), ix('irrigationpractice'); iT = ix('croptypename', 'croptype')
        iP, iF, iPP = ix('plantedacres', 'plantedtotal'), ix('failedacres', 'failedtotal'), ix('preventedacres', 'preventedtotal')
        iPI = ix('plantedirrigated')
        for r in it:
            if not r or r[iS] is None: continue
            st = str(r[iS]).split('.')[0].zfill(2)
            if (STS is not None and st not in STS) or (STS is None and (st in STS13 or st in ('00','72','78','60','66','69'))): continue
            cr = str(r[iCr]).split('.')[0].zfill(4)
            if cr not in CROPS: continue
            if cr == '0041' and iT is not None and re.search(r'SWEET|SWT|POP|ORN', str(r[iT] or '').upper()): continue   # field corn only, as NASS (no sweet corn, popcorn, ornamental)
            co = str(r[iC]).split('.')[0].zfill(3); u = r[iU] if iU is not None else 'GR'; uses[(cr, str(u))] += 1
            f = lambda i: float(r[i]) if i is not None and isinstance(r[i], (int, float)) else 0.0
            a = acc[(st, co, cr)]; a[use_cat(u)] += f(iP); a[4] += f(iF); a[5] += f(iPP)
            if iI is not None and str(r[iI]).strip().upper().startswith('I'): a[6] += f(iP)
            elif iPI is not None: a[6] += f(iPI)
        break
    rows = [[yr, st, co, cr] + [round(v, 1) for v in a] for (st, co, cr), a in sorted(acc.items())]
    return yr, rows, {f'{k[0]}:{k[1]}': v for k, v in uses.items()}
if __name__ == '__main__':
    with Pool(min(8, len(sys.argv) - 2)) as p: res = p.map(parse, sys.argv[2:])
    rows = [r for _, rr, _ in sorted(res) for r in rr]
    newy = {y for y, _, _ in res}; uses = {y: u for y, _, u in res}
    if os.environ.get('FSA_MERGE') and os.path.exists(os.environ['FSA_MERGE']):   # keep years not in these files from the existing output
        old = json.load(open(os.environ['FSA_MERGE']))
        rows = [r for r in old['rows'] if r[0] not in newy] + rows; rows.sort(key=lambda r: (r[0], r[1], r[2], r[3]))
        for y, u in (old.get('uses') or {}).items():
            if int(y) not in newy: uses[y] = u
    years = sorted({r[0] for r in rows})
    json.dump({'rows': rows, 'years': years, 'uses': uses,
               'src': 'USDA FSA Crop Acreage Data (planted, failed and prevented acres reported to FSA), latest release of each crop year',
               'asOf': os.environ.get('FSA_ASOF', f'FSA files {years[0]}–{years[-1]}')}, open(sys.argv[1], 'w'), separators=(',', ':'))
    print({y: len(rr) for y, rr, _ in sorted(res)})
