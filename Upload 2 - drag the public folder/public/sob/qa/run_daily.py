# Daily bug check for the Crop Insurance Master Database.
# Builds the data from the kit, serves the app, runs every check, compares with the last run,
# and writes qa/reports/YYYY-MM-DD.md (+ .json). Never publishes anything.
#
#   python3 qa/run_daily.py [--skip-build] [--quick]
#
import subprocess, sys, os, json, time, datetime, shutil, re, glob

KIT = os.environ.get('CIM_KIT', '/home/claude/cimkit')
OUT = os.environ.get('CIM_OUT', '/home/claude/qa_out')
PORT = int(os.environ.get('QA_PORT', '8777'))
URL = f'http://localhost:{PORT}/'
QA = os.path.join(KIT, 'qa')
REP = os.path.join(QA, 'reports')
os.makedirs(REP, exist_ok=True)
today = datetime.date.today().isoformat()
quick = '--quick' in sys.argv

def sh(cmd, timeout=3600, env=None):
    t = time.time()
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout, env={**os.environ, **(env or {})})
    return r.returncode, (r.stdout + r.stderr)[-6000:], round(time.time() - t)

R = {'date': today, 'steps': {}}

# 1. data build (unless the caller already has data in OUT)
if '--skip-build' not in sys.argv:
    code, out, secs = sh(f'python3 {KIT}/pipeline/cimdb.py build --no-browser', env={'CIM_KIT': KIT, 'CIM_OUT': OUT})
    R['steps']['build'] = {'ok': code == 0, 'secs': secs, 'tail': out[-1500:]}
    shutil.copy(os.path.join(KIT, 'app', 'index.html'), os.path.join(OUT, 'index.html'))
    # files built by separate one-off steps (FSA acres, US-wide RMA/FSA comparison, US county outlines, precomputed totals)
    pre = os.path.join(KIT, 'static', 'prebuilt')
    for f in os.listdir(pre) if os.path.isdir(pre) else []:
        if not os.path.exists(os.path.join(OUT, f)): shutil.copy(os.path.join(pre, f), os.path.join(OUT, f))

# 2. serve
srv = subprocess.Popen([sys.executable, '-m', 'http.server', str(PORT)], cwd=OUT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(1.5)
try:
    # 3. full sweep: every tab at desktop + phone width, every dropdown
    code, out, secs = sh(f'python3 {QA}/qa_sweep.py {URL} /tmp/qa_sweep.json' + (' --quick' if quick else ''), timeout=4800)
    R['steps']['sweep'] = {'ok': code == 0, 'secs': secs, 'summary': out.strip().splitlines()[-1] if out.strip() else ''}
    # 4. numbers on maps vs raw data files
    code, out, secs = sh(f'python3 {QA}/qa_accuracy.py {URL} {OUT}', timeout=1200)
    R['steps']['accuracy'] = {'ok': code == 0, 'secs': secs, 'lines': [l for l in out.splitlines() if l.startswith('(')]}
    # 5. every Maps-tab map: each county with data has a label that matches its hover value
    code, out, secs = sh(f'python3 {QA}/qa_maplabels.py {URL} 1280', timeout=1800)
    R['steps']['maplabels'] = {'ok': code == 0, 'secs': secs, 'lines': [l for l in out.splitlines() if '<<<' in l or l.startswith('E/T') or l.startswith('ERRS')]}
finally:
    srv.kill()

# 6. data freshness (as-of dates inside the data files)
fresh = []
def asof(f, key='asOf'):
    try: return json.load(open(os.path.join(OUT, f))).get(key)
    except Exception: return None
for f in ['ecy.json', 'nass.json', 'sea.json', 'arc_meta.json', 'release.json']:
    a = asof(f) or asof(f, 'asof') or asof(f, 'built')
    if isinstance(a, dict): a = ', '.join(f'{k} {v}' for k, v in list(a.items())[:6])
    fresh.append((f, a))
R['freshness'] = fresh

# 7. collect problems
sw = json.load(open('/tmp/qa_sweep.json')) if os.path.exists('/tmp/qa_sweep.json') else {}
P = []
for e in sw.get('errors', []): P.append(('Script error', e))
for e in sw.get('console', []): P.append(('Console error', e))
for e in sw.get('select_errors', []): P.append(('Dropdown problem', e))
for v, d in sw.get('views', {}).items():
    for tag, r in d.items():
        if 'err' in r: P.append(('Tab did not load', f'{v} {tag}: {r["err"]}'))
        for x in r.get('bad', []): P.append(('Broken text', f'{v} {tag}: {x}'))
        for x in r.get('brit', []): P.append(('Spelling (UK)', f'{v}: {x}'))
        for x in r.get('unl', []): P.append(('Unlabeled control', f'{v} {tag}: {x}'))
        for x in r.get('empty', []): P.append(('Empty table', f'{v} {tag}: {x}'))
        for x in r.get('links', []): P.append(('Dead link', f'{v}: {x}'))
        for x in r.get('over', []): P.append(('Layout overflow', f'{v} {tag}: {x}'))
for l in R['steps'].get('accuracy', {}).get('lines', []):
    if 'mismatches 0 extra 0' not in l: P.append(('Number mismatch', l))
for l in R['steps'].get('maplabels', {}).get('lines', []):
    if '<<<' in l or ('miss [' in l and 'miss []' not in l): P.append(('Map label problem', l))
if R['steps'].get('build') and not R['steps']['build']['ok']: P.append(('Data build failed', R['steps']['build']['tail'][-400:]))
# de-duplicate (same message at both widths)
seen, PP = set(), []
for k, m in P:
    key = (k, re.sub(r'\b(desktop|phone)\b', '', m))
    if key in seen: continue
    seen.add(key); PP.append((k, m))
R['problems'] = PP

# 8. compare with the previous report
prev = sorted(glob.glob(os.path.join(REP, '*.json')))
prev = [p for p in prev if not p.endswith(today + '.json')]
old = set()
if prev:
    try: old = {(a, b) for a, b in json.load(open(prev[-1])).get('problems', [])}
    except Exception: pass
new = [p for p in PP if tuple(p) not in old]
fixed = [p for p in old if p not in {tuple(x) for x in PP}]
R['new'] = new; R['fixed'] = fixed
json.dump(R, open(os.path.join(REP, today + '.json'), 'w'), indent=1)

# 9. readable report
L = [f'# Daily check, {today}', '']
L.append(f'**{len(PP)} open issue(s)**, {len(new)} new since the last run, {len(fixed)} fixed since the last run.')
L.append('')
for k, v in R['steps'].items():
    L.append(f'- {k}: {"OK" if v["ok"] else "FAILED"} ({v["secs"]} s){" · " + v.get("summary","") if v.get("summary") else ""}')
L.append('')
if new:
    L.append('## New issues'); L += [f'- **{k}**: {m}' for k, m in new[:60]]; L.append('')
if PP:
    L.append('## All open issues'); L += [f'- **{k}**: {m}' for k, m in PP[:120]]; L.append('')
if fixed:
    L.append('## Fixed since last run'); L += [f'- {k}: {m}' for k, m in fixed[:40]]; L.append('')
L.append('## Data as of'); L += [f'- {f}: {a}' for f, a in fresh]
open(os.path.join(REP, today + '.md'), 'w').write('\n'.join(L))
print('\n'.join(L[:12]))
print('REPORT', os.path.join(REP, today + '.md'))
