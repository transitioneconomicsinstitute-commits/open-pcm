"""Local web app for OPEN-PCM: model library, file explorer, table editor, runs and a results dashboard.

The server is Python's stdlib http.server and binds to the loopback interface
by default. Packaged models can always be opened. When the server is bound to
loopback, it can also browse this machine's folders, open any case folder or
.xlsx workbook, edit models in the workspace (~/OPEN-PCM/models), and write
results under ~/OPEN-PCM/results. Bound to any other address it opens
packaged models read-only and nothing else.
"""
from __future__ import annotations

import argparse, json, re, math, os, sys, threading, time, traceback, uuid, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import numpy as np, pandas as pd

from . import workbook, Case, CaseError, __version__, dispatch, library, report
from .run import MODES
from .errors import explain_error
from .validate import check_case, problem_rows

ROOT = Path(__file__).resolve().parent
EXAMPLES = ROOT / 'examples'
PAGE = Path(__file__).with_name('gui_page.html')
DEFAULT_HOST = '127.0.0.1'
DEFAULT_PORT = 8760
MAX_HOURS = 8760
LOOPBACK = ('127.0.0.1', 'localhost', '::1')
ALLOW_PATHS = False  # set by make_server: only a loopback-bound server opens arbitrary paths
RUNS = {}            # run id -> (case, result, meta); the last few runs, for per-location price series
MAX_RUNS = 8
_lock = threading.Lock()
RUN = dict(state='idle', message='', started=0.0, ended=0.0, result=None, error=None, help=None)  # the one background run

DEMOS = {}  # demo id -> report html path
def run_demo():
    """Solve the bundled demo through the Python API (open_pcm.demo) and return its summary and a report URL."""
    import tempfile
    from . import api
    saved = _run_dest('synthetic_4node') if ALLOW_PATHS else None  # loopback only: keep it with the other saved runs
    r = api.demo(str(saved) if saved else tempfile.mkdtemp(prefix='open_pcm_demo_'))
    with _lock:
        did = uuid.uuid4().hex[:10]; DEMOS[did] = r.report
        while len(DEMOS) > MAX_RUNS: DEMOS.pop(next(iter(DEMOS)))
    return dict(demo=did, year=r.year, report_url='/api/demo_report?id=' + did, text=r.summary(), mean_price=r.mean_price, unserved_mwh=r.unserved_mwh, load_mwh=r.load_mwh, saved_to=str(saved) if saved else None)

# ---------------------------------------------------------------- cases

def example_names():
    """Example folders that contain a case.json, in name order."""
    names = []
    if EXAMPLES.is_dir():
        for p in sorted(EXAMPLES.iterdir()):
            if p.is_dir() and (p / 'case.json').is_file():
                names.append(p.name)
    return names

def resolve_path(name):
    """An absolute path to a case folder or .xlsx workbook on this machine."""
    p = Path(os.path.expanduser(name))
    if not p.is_absolute():
        raise ValueError('give the absolute path of a case folder or .xlsx workbook')
    p = p.resolve()
    if p.is_file() and p.suffix.lower() == '.xlsx':
        return p
    if p.is_dir() and (p / 'nodes.csv').is_file():
        return p
    raise ValueError(f'no case folder or .xlsx workbook at {p}')

def resolve_case(name, allow_paths=None):
    """An example folder name, a packaged library model path, or (loopback servers only) any absolute path.
    Rejects relative paths and traversal."""
    if allow_paths is None: allow_paths = ALLOW_PATHS
    if not name or not isinstance(name, str):
        raise ValueError('choose an example case')
    if name.startswith('/') or name.startswith('~') or (len(name) > 2 and name[1] == ':'):
        p = resolve_path(name)
        if allow_paths or library.is_packaged(p):
            return p
        raise ValueError('case must be an example folder name or a packaged model')
    if name in ('.', '..') or '/' in name or '\\' in name or os.path.sep in name:
        raise ValueError('case must be an example folder name')
    folder = (EXAMPLES / name).resolve()
    try:
        folder.relative_to(EXAMPLES.resolve())
    except ValueError:
        raise ValueError('case must be an example folder name')
    if not (folder / 'case.json').is_file():
        raise ValueError(f'no example case named {name!r}')
    return folder

def _writable(path):
    if not ALLOW_PATHS:
        raise PermissionError('editing needs the server on 127.0.0.1')
    p = resolve_path(path)
    if p.suffix.lower() == '.xlsx':
        raise PermissionError('edit workbooks in Excel; folders can be edited here')
    return p

# ---------------------------------------------------------------- runs

def _int(v, field):
    try:
        result=int(v)
        if isinstance(v,bool) or float(v)!=result: raise ValueError()
        return result
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f'{field} must be an integer')

def parse_run(body):
    """Read and check a run request. Returns kwargs for run_case."""
    if not isinstance(body, dict):
        raise ValueError('request must be a JSON object')
    case_name = body.get('case') or body.get('example')
    year = _int(body.get('year'), 'year')
    start = _int(body.get('start', 0), 'start')
    end = _int(body.get('end', 167), 'end')
    mode = body.get('mode') or None
    if mode is not None:
        mode = str(mode).strip().lower()
        if mode not in MODES:
            raise ValueError('mode must be one of ' + ', '.join(MODES))
    if start < 0 or end > 8759 or start > end:
        raise ValueError('hours must satisfy 0 <= start <= end <= 8759')
    if end - start + 1 > MAX_HOURS:
        raise ValueError(f'a run can cover at most {MAX_HOURS} hours')
    blocks = body.get('blocks')
    blocks = None if blocks in (None, '', 0, '0') else _int(blocks, 'blocks')
    if blocks is not None and blocks <= 0: raise ValueError('blocks must be positive')
    lookahead = body.get('lookahead')
    lookahead = None if lookahead in (None,'') else _int(lookahead,'lookahead')
    if lookahead is not None and (lookahead < 0 or lookahead > 8759): raise ValueError('lookahead must be between 0 and 8759')
    detail = body.get('detail_hours')
    detail = None if detail in (None, '') else _int(detail, 'detail_hours')
    if detail is not None and detail <= 0: raise ValueError('detail_hours must be positive')
    terminal = body.get('terminal_policy')
    if terminal not in (None, 'free', 'initial', 'target', 'value'): raise ValueError('invalid terminal policy')
    pools = body.get('market_pools')
    if pools is not None and (not isinstance(pools, dict) or any(not isinstance(v,str) or not v.strip() for v in pools.values())):
        raise ValueError('market_pools must map areas to pool names')
    uc = body.get('unit_commitment')
    uc = None if uc in (None, '') else bool(uc)
    return dict(case_name=case_name, year=year, start=start, end=end, mode=mode, blocks=blocks,
                save=bool(body.get('save', False)), unit_commitment=uc, lookahead=lookahead,
                detail_hours=detail, terminal_policy=terminal, market_pools=pools,
                pool_area_column=body.get('pool_area_column'),full_detail='detail_hours' in body and detail is None)

def run_case(case_name, year, start, end, mode=None, blocks=None, save=False, unit_commitment=None, lookahead=None, detail_hours=None,
             terminal_policy=None, market_pools=None, pool_area_column=None, full_detail=False, log=None):
    """Solve a case and return the summary, chart series and dashboard data.
    unit_commitment, when given, overrides case.json for this run only."""
    folder = resolve_case(case_name)
    case = Case(str(folder))
    if unit_commitment is not None: case.cfg['unit_commitment'] = unit_commitment
    if full_detail: case.cfg['detail_hours'] = None
    if market_pools is not None: case.cfg['market_pools'] = market_pools
    if pool_area_column is not None: case.cfg['pool_area_column'] = pool_area_column
    t0 = time.time()
    result = dispatch(case, year, range(start, end + 1), mode=mode, blocks=blocks, lookahead=lookahead, detail_hours=detail_hours,
                      terminal_policy=terminal_policy, log=log or (lambda _s: None))
    out = summarise(result, case_name=folder.name, year=year, start=start, end=end)
    out['seconds'] = round(time.time() - t0, 2)
    out['dashboard'] = dashboard(case, result, year)
    run_id = uuid.uuid4().hex[:12]
    with _lock:
        RUNS[run_id] = (case, result)
        while len(RUNS) > MAX_RUNS: RUNS.pop(next(iter(RUNS)))
    out['run_id'] = run_id
    if save and ALLOW_PATHS:
        out['saved_to'] = str(save_run(case, result, year, folder))
    return out

def parse_sweep(body):
    """Read and check a sweep request. Returns kwargs for sweep_case."""
    from .api import SWEEP_PARAMS
    if not isinstance(body, dict): raise ValueError('request must be a JSON object')
    param = body.get('param')
    if param not in SWEEP_PARAMS: raise ValueError('param must be one of ' + ', '.join(SWEEP_PARAMS))
    vals = body.get('values')
    if not isinstance(vals, list) or not 1 <= len(vals) <= 12: raise ValueError('give between 1 and 12 values')
    try: vals = [float(v) for v in vals]
    except (TypeError, ValueError): raise ValueError('values must be numbers')
    if any(not math.isfinite(v) or v <= 0 for v in vals): raise ValueError('values must be positive numbers')
    year = _int(body.get('year'), 'year')
    start = _int(body.get('start', 0), 'start'); end = _int(body.get('end', 167), 'end')
    if start < 0 or end > 8759 or start > end: raise ValueError('hours must satisfy 0 <= start <= end <= 8759')
    if end - start + 1 > MAX_HOURS: raise ValueError(f'a run can cover at most {MAX_HOURS} hours')
    return dict(case_name=body.get('case') or body.get('example'), param=param, values=vals, year=year, start=start, end=end)

def sweep_case(case_name, param, values, year, start, end, log=None):
    from .api import sweep
    folder = resolve_case(case_name)
    if log: log(f'Sweeping {param} over {len(values)} values')
    rows = sweep(str(folder), param, values, year=year, hours=(start, end))
    return dict(kind='sweep', param=param, year=year, start=start, end=end, rows=_clean(rows))

def estimate_remaining(elapsed_s, done, total):
    """Rough seconds left from elapsed time and progress; None until 10% is done."""
    if not total or done is None or done < 0.1 * total or done <= 0: return None
    return max(0.0, elapsed_s * (total - done) / done)

def _run_worker(kwargs):
    fn = run_case
    if 'param' in kwargs: fn = sweep_case
    def note(msg):
        with _lock: RUN['message'] = str(msg).strip().splitlines()[-1] if str(msg).strip() else RUN['message']
        m = re.search(r'solved through (\d+)', str(msg))
        if m and RUN.get('hours_total'):
            with _lock: RUN['hours_done'] = max(0, min(RUN['hours_total'], int(m.group(1)) - RUN['hours_from'] + 1))
    try:
        out = fn(log=note, **kwargs)
        with _lock: RUN.update(state='done', result=out, ended=time.time())
    except Exception as e:
        if not isinstance(e, (ValueError, CaseError, FileNotFoundError)): traceback.print_exc()
        with _lock: RUN.update(state='error', error=str(e) or 'the run failed; see the server window for details', help=explain_error(e)['help'], ended=time.time())

def start_run(kwargs):
    """Start a run in a background thread. Only one run at a time."""
    folder = resolve_case(kwargs['case_name'])          # a bad case name is refused straight away
    probs = check_case(Case(str(folder), validate=False))
    if probs: raise ProblemsError(probs)
    with _lock:
        if RUN['state'] == 'running':
            raise RunBusy('a run is already in progress; wait for it to finish')
        a, b = kwargs.get('start'), kwargs.get('end')
        RUN.update(state='running', message='Starting', started=time.time(), ended=0.0, result=None, error=None, help=None,
                   hours_from=a, hours_total=(b - a + 1) if isinstance(a, int) and isinstance(b, int) and b >= a else 0, hours_done=0)
    threading.Thread(target=_run_worker, args=(kwargs,), daemon=True).start()
    return dict(started=True)

def run_status():
    with _lock:
        st = RUN['state']
        end = RUN['ended'] if st in ('done', 'error') else time.time()
        out = dict(state=st, message=RUN['message'], elapsed_s=round(end - RUN['started'], 1) if st != 'idle' else 0.0)
        if RUN.get('hours_total'):
            out['hours_done'] = RUN.get('hours_done', 0); out['hours_total'] = RUN['hours_total']
            out['remaining_s'] = estimate_remaining(out['elapsed_s'], out['hours_done'], out['hours_total']) if st == 'running' else None
        if st == 'error': out['error'] = RUN['error']; out['help'] = RUN['help']
        if st == 'done': out['result'] = RUN['result']
        return out

def _run_dest(folder):
    return library.results_root() / Path(folder).stem / time.strftime('%Y%m%d-%H%M%S')

def save_run(case, result, year, folder):
    """Write the run's CSV tables and report under ~/OPEN-PCM/results/<model>/<timestamp>."""
    from .__main__ import write_outputs
    dest = _run_dest(folder)
    dest.mkdir(parents=True, exist_ok=True)
    write_outputs(result, year, str(dest))
    report.write(case, result, year, str(dest), case_name=Path(folder).stem)
    return dest

def _series(v, digits=2):
    return [None if not math.isfinite(float(x)) else round(float(x), digits) for x in v]

def summarise(result, case_name, year, start, end):
    price = result['price']
    gen = result['gen']
    use = result['use']
    price_cols = [c for c in price.columns if c != 'hour']
    hour = [int(h) for h in price['hour'].tolist()]
    mean_price = price[price_cols].mean(axis=1).astype(float).tolist() if price_cols else [0.0] * len(hour)
    # Per-location series only for small cases; larger ones fetch a location on demand.
    traces = {str(c): [float(v) for v in price[c].tolist()] for c in price_cols} if len(price_cols) <= 60 else {}
    total_gen = float(gen['MWh'].sum()) if len(gen) else 0.0
    total_use = float(use['unserved_MWh'].sum()) if len(use) else 0.0
    total_load = float(use['load_MWh'].sum()) if len(use) else 0.0
    by_unit = [
        dict(name=str(r['name']), node=int(r['node']) if 'node' in r and r['node']==r['node'] else r.get('node'),
             type=str(r['type']), MWh=round(float(r['MWh']), 3))
        for r in gen.to_dict('records')
    ]
    meta = result.get('meta') or {}
    out = dict(
        case=case_name, year=int(year), start=int(start), end=int(end), hours=int(end) - int(start) + 1,
        mode=result.get('mode'), status=meta.get('status') or 'Optimal', flagged=bool(meta.get('flagged', False)),
        load_MWh=round(total_load, 3), generation_MWh=round(total_gen, 3), unserved_MWh=round(total_use, 3),
        price_mean_usd_mwh=round(float(sum(mean_price) / len(mean_price)), 3) if mean_price else None,
        price_min_usd_mwh=round(float(min(mean_price)), 3) if mean_price else None,
        price_max_usd_mwh=round(float(max(mean_price)), 3) if mean_price else None,
        generation=by_unit,
        chart=dict(hour=hour, mean_price_usd_mwh=mean_price, series=traces, locations=[str(c) for c in price_cols]),
    )
    if 'zone' in gen.columns:
        out['generation'] = [dict(row, zone=str(r['zone'])) for row, r in zip(out['generation'], gen.to_dict('records'))]
    if 'shed_MWh' in use.columns:
        shed = float(use['shed_MWh'].sum())
        out['shed_MWh'] = round(shed, 3)
        out['shed_share'] = round(shed / total_load, 6) if total_load else 0.0
        gh = result.get('gen_hourly')
        if gh is not None and 'shed' in gh.columns:
            out['hours_with_shedding'] = int((gh['shed'].to_numpy(float) > 1e-6).sum())
    return out

def dashboard(case, result, year):
    """Everything the results page draws, kept small enough to send for a full nodal year."""
    s = report.summary(case, result, year)
    gh = result.get('gen_hourly')
    mix = {}
    if gh is not None:
        for c in gh.columns:
            if c not in ('hour', 'must_take_surplus'): mix[c] = _series(gh[c].to_numpy(), 1)
    price = result['price']; cols = [c for c in price.columns if c != 'hour']
    mean = price[cols].mean(axis=1).to_numpy(float) if cols else np.zeros(len(price))
    duration = _series(np.sort(mean)[::-1])
    nodes = case.nodes
    loc = {}
    for c in cols:
        v = price[c].to_numpy(float)
        loc[str(c)] = dict(mean=round(float(v.mean()), 2), max=round(float(v.max()), 2))
    mp = report.map_data(case, result)
    hours = max(len(price), 1)
    lines = []
    for r in result['flows'].to_dict('records'):
        mva = float(r['MVA']); load = (float(r['fwd_MWh']) + float(r['rev_MWh'])) / hours / mva if mva > 0 else 0.
        lines.append(dict(name=str(r['name']), frm=str(r['frm']), to=str(r['to']), MVA=mva, loading=round(load, 3),
                          congested_h=int(r.get('congested_h', 0) or 0)))
    lines.sort(key=lambda d: (-d['congested_h'], -d['loading']))
    gen = result['gen']
    by_type = gen.groupby('type').MWh.sum().sort_values(ascending=False) if len(gen) else pd.Series(dtype=float)
    plants = gen.sort_values('MWh', ascending=False).head(200)
    out = dict(summary=s, hour=[int(h) for h in price['hour']], mix=mix, mean_price=_series(mean),
               duration=duration, locations=loc, map=mp,
               lines=lines[:300], gen_by_type={k: round(float(v), 1) for k, v in by_type.items()},
               plants=[dict(name=str(r['name']), type=str(r['type']), node=str(r.get('zone', r['node'])),
                            MWh=round(float(r['MWh']), 1)) for r in plants.to_dict('records')])
    if s.get('pools'): out['pools'] = s['pools']
    if 'reserve' in result:
        rv = result['reserve']
        out['reserve'] = dict(requirement=_series(rv.requirement_MW), shortfall=_series(rv.shortfall_MW),
                              price=_series(rv.price_usd_mw))
    if 'interchange' in result:
        out['interchange'] = result['interchange'].round(1).to_dict('records')
    if s.get('regions'): out['regions'] = s['regions']
    if s.get('wheeling'): out['wheeling'] = s['wheeling']['by_border']
    return out

def location_series(run_id, loc):
    with _lock:
        item = RUNS.get(run_id)
    if item is None: raise ValueError('that run is no longer in memory; run it again')
    price = item[1]['price']
    for c in price.columns:
        if str(c) == str(loc) and c != 'hour':
            return dict(location=str(loc), values=_series(price[c].to_numpy(float)))
    raise ValueError(f'no location {loc!r} in that run')

# ---------------------------------------------------------------- files and models

def browse(path=None):
    """Folders and case files under `path` (default: home). Loopback servers only."""
    if not ALLOW_PATHS: raise PermissionError('browsing needs the server on 127.0.0.1')
    p = Path(os.path.expanduser(path or '~')).resolve()
    if not p.is_dir(): raise ValueError(f'{p} is not a folder')
    entries = []
    try:
        items = sorted(p.iterdir(), key=lambda q: q.name.lower())
    except PermissionError:
        raise PermissionError(f'cannot read {p}')
    for q in items:
        if q.name.startswith('.'): continue
        try:
            if q.is_dir():
                entries.append(dict(name=q.name, path=str(q), kind='case' if (q / 'nodes.csv').is_file() else 'folder'))
            elif q.suffix.lower() == '.xlsx':
                entries.append(dict(name=q.name, path=str(q), kind='workbook'))
        except OSError:
            continue
    return dict(path=str(p), parent=str(p.parent) if p.parent != p else None,
                is_case=(p / 'nodes.csv').is_file(), entries=entries,
                shortcuts=[dict(name='Home', path=str(Path.home())), dict(name='Workspace', path=str(library.workspace()))])

def open_model(path):
    """Settings, editable tables and profile columns for one model."""
    folder = resolve_case(path)
    case = Case(str(folder), validate=False)
    tables = {}
    for t in library.EDITABLE:
        df = getattr(case, t, None)
        if df is None: df = pd.DataFrame()
        df = df.astype(object).where(pd.notna(df), None)
        tables[t] = dict(columns=[str(c) for c in df.columns], rows=df.values.tolist())
    prof = case.profiles
    profiles = [dict(name=str(c), mean=round(float(pd.to_numeric(prof[c], errors='coerce').mean()), 4),
                     max=round(float(pd.to_numeric(prof[c], errors='coerce').max()), 4)) for c in prof.columns if c != 'hour']
    info = library.describe(folder) if folder.is_dir() else dict(path=str(folder), name=folder.name, readonly=True)
    info['readonly'] = info.get('readonly') or not ALLOW_PATHS or folder.suffix.lower() == '.xlsx'
    return dict(info=info, config=case.cfg, tables=tables, profiles=profiles, problems=check_case(case), problem_rows=problem_rows(check_case(case)),
                modes=list(MODES))

def save_table(path, table, columns, rows):
    folder = _writable(path)
    n = library.write_table(folder, table, rows, columns)
    case = Case(str(folder), validate=False)
    probs = check_case(case)
    return dict(saved=n, problems=probs, problem_rows=problem_rows(probs))

def save_config(path, config):
    folder = _writable(path)
    library.write_config(folder, config)
    probs = check_case(Case(str(folder), validate=False))
    return dict(saved=True, problems=probs, problem_rows=problem_rows(probs))

def copy_model(src, name):
    if not ALLOW_PATHS: raise PermissionError('copying needs the server on 127.0.0.1')
    return dict(path=str(library.copy_model(resolve_case(src), name)))

def cases_root():
    return Path.home() / 'open_pcm_cases'

def new_case(name, mode, year):
    """Start a case in ~/open_pcm_cases/<name> (never overwriting), check it and report."""
    if not ALLOW_PATHS: raise PermissionError('creating a case needs the server on 127.0.0.1')
    name = str(name or '').strip()
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', name):
        raise ValueError('folder name: 1 to 64 letters, digits, hyphens or underscores, starting with a letter or digit')
    if mode not in ('nodal', 'zonal'): raise ValueError('mode must be nodal or zonal')
    year = _int(year, 'year')
    if not 2000 <= year <= 2100: raise ValueError('year must be between 2000 and 2100')
    root = cases_root(); folder = root / name
    if folder.exists(): raise ValueError(f'{folder} already exists; choose another name')
    root.mkdir(parents=True, exist_ok=True)
    workbook.new_case(folder)
    cfg_path = folder / 'case.json'
    cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
    cfg.update(mode=mode, base_year=year, title=name)
    cfg_path.write_text(json.dumps(cfg, indent=1) + '\n', encoding='utf-8')
    problems = check_case(Case(str(folder), validate=False))
    return dict(path=str(folder), problems=problems)

def saved_runs():
    """Finished runs saved under the results root: folders holding a summary_YEAR.json."""
    root = library.results_root()
    out = []
    if root.is_dir():
        for f in sorted(root.glob('*/*/summary_*.json'), key=lambda f: str(f), reverse=True):
            out.append(dict(path=str(f.parent), label=f'{f.parent.parent.name} / {f.parent.name}'))
    return dict(runs=out)

def _run_dir(path):
    """A saved run folder inside the results root, or ValueError."""
    p = Path(path or '').resolve()
    try:
        p.relative_to(library.results_root().resolve())
    except ValueError:
        raise ValueError('run is not inside the results folder')
    if not ALLOW_PATHS or not p.is_dir():
        raise ValueError('run not found')
    return p

def compare_runs(a, b):
    from .compare import compare
    pa, pb = _run_dir(a), _run_dir(b)
    c = compare(pa, pb)
    c.name_a, c.name_b = f'{pa.parent.name} / {pa.name}', f'{pb.parent.name} / {pb.name}'
    return c

def models():
    out = library.list_models()
    if not ALLOW_PATHS: out = [m for m in out if m['readonly']]
    return out

# ---------------------------------------------------------------- HTTP

class RunBusy(Exception):
    pass

class ProblemsError(Exception):
    def __init__(self, problems):
        self.problems = problems
        super().__init__('the case has %d problem(s); fix them before running' % len(problems))

class Handler(BaseHTTPRequestHandler):
    server_version = 'OPEN-PCM-GUI/' + __version__

    def log_message(self, fmt, *args):
        sys.stderr.write('%s - %s\n' % (self.address_string(), fmt % args))

    def _send(self, status, body, content_type='application/json; charset=utf-8'):
        data = body if isinstance(body, (bytes, bytearray)) else body.encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status, obj):
        self._send(status, json.dumps(_clean(obj), allow_nan=False, default=_jsonable), 'application/json; charset=utf-8')

    def _guard(self, fn):
        try:
            self._json(200, fn())
        except (ValueError, CaseError, json.JSONDecodeError, FileExistsError, FileNotFoundError) as e:
            self._json(400, dict(error=str(e)))
        except ProblemsError as e:
            self._json(400, dict(error=str(e), problems=e.problems, problem_rows=problem_rows(e.problems)))
        except RunBusy as e:
            self._json(409, dict(error=str(e)))
        except PermissionError as e:
            self._json(403, dict(error=str(e)))
        except Exception:
            traceback.print_exc()
            self._json(500, dict(error='the request failed; see the server window for details'))

    def do_GET(self):
        u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}
        path = u.path
        if path in ('/', '/index.html'):
            self._send(200, PAGE.read_text(encoding='utf-8'), 'text/html; charset=utf-8'); return
        routes = {
            '/api/examples': lambda: dict(examples=example_names(), modes=list(MODES), version=__version__, paths=ALLOW_PATHS),
            '/api/models': lambda: dict(models=models(), workspace=str(library.workspace()), paths=ALLOW_PATHS, version=__version__),
            '/api/browse': lambda: browse(q.get('path')),
            '/api/model': lambda: open_model(q.get('path', '')),
            '/api/run_status': run_status,
            '/api/doctor': lambda: dict(rows=__import__('open_pcm.doctor', fromlist=['run_checks']).run_checks()),
            '/api/series': lambda: location_series(q.get('run', ''), q.get('loc', '')),
        }
        routes['/api/runs'] = saved_runs
        routes['/api/compare'] = lambda: (lambda c: dict(name_a=c.name_a, name_b=c.name_b, rows=c.rows))(compare_runs(q.get('a'), q.get('b')))
        if path in routes:
            self._guard(routes[path]); return
        if path == '/api/compare_csv':
            try:
                c = compare_runs(q.get('a'), q.get('b'))
                import tempfile
                with tempfile.TemporaryDirectory() as t:
                    c.to_csv(Path(t) / 'c.csv'); data = (Path(t) / 'c.csv').read_bytes()
            except (ValueError, OSError) as e:
                self._json(400, dict(error=str(e))); return
            self.send_response(200)
            self.send_header('Content-Type', 'text/csv; charset=utf-8')
            self.send_header('Content-Disposition', 'attachment; filename="comparison.csv"')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers(); self.wfile.write(data)
            return
        if path == '/api/demo_report':
            f = DEMOS.get(q.get('id'))
            if f and os.path.isfile(f): self._send(200, Path(f).read_text(encoding='utf-8'), 'text/html; charset=utf-8')
            else: self._json(404, dict(error='not found'))
            return
        if path == '/api/export_excel':
            try:
                from .export import export_results
                p = Path(q.get('path', '')).resolve()
                p.relative_to(library.results_root().resolve())
                if not ALLOW_PATHS or not p.is_dir(): raise ValueError
            except (ValueError, OSError):
                self._json(404, dict(error='not found')); return
            try:
                import tempfile
                with tempfile.TemporaryDirectory() as t:
                    data = Path(export_results(p, Path(t) / 'results.xlsx')).read_bytes()
            except (RuntimeError, FileNotFoundError) as e:
                self._json(400, dict(error=str(e))); return
            self.send_response(200)
            self.send_header('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            self.send_header('Content-Disposition', 'attachment; filename="%s_results.xlsx"' % p.parent.name.replace('"', ''))
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers(); self.wfile.write(data)
            return
        if path == '/api/report':
            try:
                p = Path(q.get('path', '')).resolve()
                p.relative_to(library.results_root().resolve())
                if not ALLOW_PATHS or p.suffix != '.html' or not p.is_file(): raise ValueError
                self._send(200, p.read_text(encoding='utf-8'), 'text/html; charset=utf-8')
            except (ValueError, OSError):
                self._json(404, dict(error='not found'))
            return
        self._json(404, dict(error='not found'))

    def do_POST(self):
        path = urlparse(self.path).path
        length = int(self.headers.get('Content-Length') or 0)
        if length > 20_000_000:
            self._json(400, dict(error='request too large')); return
        raw = self.rfile.read(length) if length else b'{}'
        try:
            body = json.loads(raw.decode('utf-8') or '{}')
        except json.JSONDecodeError as e:
            self._json(400, dict(error=str(e))); return
        if not isinstance(body, dict):
            self._json(400, dict(error='request must be a JSON object')); return
        routes = {
            '/api/demo': run_demo,
            '/api/run': lambda: start_run(parse_run(body)),
            '/api/sweep': lambda: start_run(parse_sweep(body)),
            '/api/save_table': lambda: save_table(body.get('path', ''), body.get('table'), body.get('columns') or [], body.get('rows') or []),
            '/api/save_config': lambda: save_config(body.get('path', ''), body.get('config')),
            '/api/new_case': lambda: new_case(body.get('name'), body.get('mode'), body.get('year')),
            '/api/copy': lambda: copy_model(body.get('path', ''), body.get('name', '')),
        }
        if path not in routes:
            self._json(404, dict(error='not found')); return
        self._guard(routes[path])

def _clean(o):
    """Recursively replace NaN and infinity (numpy, pandas or float) with None."""
    if isinstance(o, dict): return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)): return [_clean(v) for v in o]
    if isinstance(o, np.ndarray): return _clean(o.tolist())
    if isinstance(o, (float, np.floating)): return float(o) if math.isfinite(float(o)) else None
    if o is pd.NaT or o is pd.NA: return None
    return o

def _jsonable(o):
    if isinstance(o, (np.integer,)): return int(o)
    if isinstance(o, (np.floating,)): return None if not math.isfinite(float(o)) else float(o)
    if isinstance(o, (np.bool_,)): return bool(o)
    if isinstance(o, Path): return str(o)
    return str(o)

def make_server(host=DEFAULT_HOST, port=DEFAULT_PORT):
    global ALLOW_PATHS
    ALLOW_PATHS = host in LOOPBACK
    if not PAGE.is_file():
        raise FileNotFoundError('gui page is missing: ' + str(PAGE))
    return ThreadingHTTPServer((host, port), Handler)

def serve(host=DEFAULT_HOST, port=DEFAULT_PORT, ready=None):
    httpd = make_server(host, port)
    if ready is not None:
        ready(httpd)
    try:
        httpd.serve_forever()
    finally:
        httpd.server_close()
    return httpd

def main(argv=None):
    """Start the server. Returns only when it stops."""
    p = argparse.ArgumentParser(prog='open-pcm-gui',
        description='Open the OPEN-PCM app in your browser: pick a model, edit it, run it and see the results.')
    p.add_argument('--host', default=DEFAULT_HOST, help='bind address (default 127.0.0.1)')
    p.add_argument('--port', type=int, default=DEFAULT_PORT, help='port (default 8760)')
    p.add_argument('--no-browser', action='store_true', help='do not open a browser window')
    a = p.parse_args(argv)
    url = f'http://{a.host}:{a.port}/'
    print(f'OPEN-PCM {__version__}  {url}  (Ctrl+C to stop)')
    def ready(_h):
        if not a.no_browser:
            threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        serve(a.host, a.port, ready)
    except KeyboardInterrupt:
        pass
    return 0

if __name__ == '__main__':
    main()
