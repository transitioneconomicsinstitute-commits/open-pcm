"""Command line.

    open-pcm CASE OUT [--year Y] [--hours START END] [--blocks N ...] [--mode MODE]   solve (also: open-pcm run ...)
    open-pcm demo OUT                      solve the bundled example (one command, no case needed)
    open-pcm new FOLDER [--empty]          start a case folder
    open-pcm check CASE                    list problems with a case
    open-pcm info CASE [--json]            short case summary: buses, lines, plants by type, load, years
    open-pcm to-xlsx CASE BOOK.xlsx        case folder -> workbook
    open-pcm from-xlsx BOOK.xlsx FOLDER    workbook -> case folder
    open-pcm export-results DIR [--out F.xlsx]   saved results -> one Excel workbook
    open-pcm compare OUT_A OUT_B           table of load, unserved energy, mean price, cost, curtailment, losses for two runs (B minus A)
    open-pcm sweep CASE --param P --values V...  rerun with fuel_price_scale, load_scale or renewable_scale; [--out DIR] keeps runs and sweep.csv
    open-pcm gui                           local web UI
    open-pcm library [--json]              list the bundled model library: region, name, buses, plants, case path for run
    open-pcm doctor [--json]               check the installation (exit 1 if any check FAILs)
    open-pcm version                       print the installed version (also --version)

CASE is a case folder or an .xlsx workbook.
"""
import argparse, json, os, shlex, subprocess, sys
from . import Case, dispatch, __version__
from .validate import CaseError
from .errors import explain_error

def _version():
    try:
        from importlib.metadata import version
        return version('open-pcm')
    except Exception:
        return __version__

def _csv(df, path, digits):
    df.round(digits).to_csv(path, index=False)

COMMANDS=('run','demo','new','check','to-xlsx','from-xlsx','compare','sweep','export-results','gui','doctor','library','info')

def main(argv=None):
    argv=list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ('-V','--version','version'):
        print(f'open-pcm {_version()}'); return 0
    if argv and argv[0] in COMMANDS:
        cmd=argv.pop(0)
        if cmd!='run': return _command(cmd, argv)
    try:
        return run(argv)
    except (CaseError, FileNotFoundError) as e:
        print(e, file=sys.stderr); print('Hint: '+explain_error(e)['help'], file=sys.stderr); return 2

def _command(cmd, argv):
    from . import workbook
    if cmd=='gui':
        from .gui import main as gui_main
        return gui_main(argv)
    if cmd=='library':
        a=argparse.ArgumentParser(prog='open-pcm library', description='List the model library the GUI shows: region, name, buses, plants and the case path to pass to open-pcm run.')
        a.add_argument('--json', action='store_true', help='print the models as JSON rows'); A=a.parse_args(argv)
        from .library import list_models
        rows=[dict(region=m['region'], name=m['name'], buses=m['nodes'], plants=m['generators'], path=m['path']) for m in list_models()]
        if A.json: print(json.dumps(rows, indent=2))
        else:
            for r in rows: print(f"{r['region']}\t{r['name']}\t{r['buses']} buses\t{r['plants']} plants\t{r['path']}")
        return 0
    if cmd=='doctor':
        a=argparse.ArgumentParser(prog='open-pcm doctor', description='Check the installation. Exit 0 if no check FAILs, 1 otherwise.')
        a.add_argument('--json', action='store_true', help='print the checks as JSON rows'); A=a.parse_args(argv)
        from .doctor import run_checks, format_checks
        rows=run_checks()
        print(json.dumps(rows, indent=2) if A.json else format_checks(rows))
        return 1 if any(r['status']=='FAIL' for r in rows) else 0
    a=argparse.ArgumentParser(prog=f'open-pcm {cmd}')
    if cmd=='compare':
        a.description='Print a table of load, unserved energy, mean price, production cost, curtailment and line losses for two finished runs. Differences are B minus A.'
        a.add_argument('out_a', metavar='OUT_A', help='output folder of the first run (holds summary_YEAR.json)')
        a.add_argument('out_b', metavar='OUT_B', help='output folder of the second run')
        a.add_argument('--csv', metavar='OUT', help='also write the table to this CSV file'); A=a.parse_args(argv)
        from .compare import compare
        try: c=compare(A.out_a, A.out_b)
        except FileNotFoundError as e: print(e, file=sys.stderr); return 2
        c.name_a,c.name_b=os.path.basename(os.path.normpath(A.out_a))[:14],os.path.basename(os.path.normpath(A.out_b))[:14]
        print(c)
        if A.csv: c.to_csv(A.csv)
        return 0
    if cmd=='sweep':
        a.add_argument('case'); a.add_argument('--param', required=True, choices=('fuel_price_scale','load_scale','renewable_scale'))
        a.add_argument('--values', nargs='+', type=float, required=True); a.add_argument('--year', type=int)
        a.add_argument('--hours', nargs=2, type=int, default=[0,167], metavar=('START','END')); a.add_argument('--out', help='folder for the run folders and sweep.csv (default: temporary folder)')
        A=a.parse_args(argv)
        from .api import sweep, format_sweep
        try: rows=sweep(A.case, A.param, A.values, A.year, tuple(A.hours), A.out)
        except (CaseError, FileNotFoundError) as e: print(e, file=sys.stderr); return 2
        print(format_sweep(rows, A.param)); return 0
    if cmd=='export-results':
        a.add_argument('results_dir'); a.add_argument('--out', help='workbook to write (default RESULTS_DIR/results.xlsx)')
        A=a.parse_args(argv)
        from .export import export_results
        try: print(f'wrote {export_results(A.results_dir, A.out)}'); return 0
        except (RuntimeError, FileNotFoundError) as e: print(e, file=sys.stderr); return 2
    if cmd=='demo':
        a.add_argument('out', nargs='?', default='open_pcm_demo', help='output folder (default open_pcm_demo)')
        A=a.parse_args(argv)
        case=os.path.join(os.path.dirname(os.path.abspath(__file__)),'examples','synthetic_4node')
        print('Solving the bundled synthetic 4-node example (2027, first 48 hours).')
        return run([case, A.out, '--year', '2027', '--hours', '0', '47'])
    if cmd=='new':
        a.add_argument('folder'); a.add_argument('--empty', action='store_true',
                       help='headers only, instead of a copy of the synthetic example')
        A=a.parse_args(argv); workbook.new_case(A.folder, empty=A.empty)
        print(f'created {A.folder}. Edit the CSV files, then: open-pcm check {A.folder}'); return 0
    if cmd=='info':
        a=argparse.ArgumentParser(prog='open-pcm info', description='Print a short summary of a case before running it.')
        a.add_argument('case'); a.add_argument('--json', action='store_true', help='print the summary as JSON'); A=a.parse_args(argv)
        try: C=Case(A.case, validate=False)
        except (CaseError, FileNotFoundError) as e:
            print(f'Cannot read case {A.case}: {e}', file=sys.stderr); return 2
        g=C.generators; col='fuel' if 'fuel' in g.columns else 'type'
        plants=[dict(type=str(k), count=int(len(d)), mw=round(float(d.mw.sum()),1)) for k,d in g.groupby(col, sort=True)]
        n=len(C.profiles); by=int(C.cfg['base_year'])
        peak=float(C.load(by, range(n)).sum(axis=0).max()) if n else 0.0
        S=dict(buses=len(C.nodes), lines=len(C.branches), plants=plants, plants_total=dict(count=int(len(g)), mw=round(float(g.mw.sum()),1)),
               load_hours=n, peak_load_mw=round(peak,1), years=[by])
        if A.json: print(json.dumps(S, indent=2)); return 0
        print(f"Buses: {S['buses']}\nLines: {S['lines']}\nPlants: {len(g)} ({S['plants_total']['mw']:.0f} MW)")
        for p in plants: print(f"  {p['type']}: {p['count']} plants, {p['mw']:.0f} MW")
        print(f"Load data: {n} hours, peak {peak:.0f} MW\nYears: {by} (base year; others scale demand by demand_growth)"); return 0
    if cmd=='check':
        a.add_argument('case'); a.add_argument('--json', action='store_true', help='print problems as JSON rows'); A=a.parse_args(argv)
        from .validate import check_case, format_problems, problem_rows
        problems=check_case(Case(A.case, validate=False))
        if A.json:
            print(json.dumps(problem_rows(problems), indent=2)); return 1 if problems else 0
        if problems:
            print(format_problems(problems)); return 1
        print('ok'); return 0
    if cmd=='to-xlsx':
        a.add_argument('case'); a.add_argument('xlsx'); A=a.parse_args(argv)
        workbook.case_to_xlsx(A.case, A.xlsx); print(f'wrote {A.xlsx}'); return 0
    a.add_argument('xlsx'); a.add_argument('folder'); a.add_argument('--overwrite', action='store_true')
    A=a.parse_args(argv); workbook.xlsx_to_case(A.xlsx, A.folder, overwrite=A.overwrite)
    print(f'wrote {A.folder}'); return 0

def write_outputs(r, y, out):
    """Write a result's tables as CSV files into out."""
    _csv(r['price'], os.path.join(out,f'prices_hourly_{y}.csv'), 2)
    gcols=['name','node','type']+(['zone'] if 'zone' in r['gen'].columns else [])
    vals=[c for c in ('MWh','reserve_MWh','starts','start_cost_usd','hours_on') if c in r['gen'].columns]
    r['gen'].groupby(gcols)[vals].sum().round(0).reset_index().to_csv(
        os.path.join(out,f'generation_{y}.csv'), index=False)
    _csv(r['use'], os.path.join(out,f'unserved_{y}.csv'), 0)
    _csv(r['flows'], os.path.join(out,f'flows_{y}.csv'), {c: 3 if 'loss' in c or 'two_way' in c else 0 for c in r['flows'].columns})
    for key in ('curtailment','must_take_surplus'):
        if key in r and len(r[key].columns)>1: _csv(r[key], os.path.join(out,f'{key}_{y}.csv'), 2)
    for key in ('curtailment_by_plant','hydro_budget'):
        if key in r: _csv(r[key], os.path.join(out,f'{key}_{y}.csv'), 1)
    if 'net_position' in r: _csv(r['net_position'], os.path.join(out,f'net_position_{y}.csv'), 2)
    if 'transfers' in r: _csv(r['transfers'], os.path.join(out,'transfers.csv'), 4)
    if 'imbalance' in r: _csv(r['imbalance'], os.path.join(out,f'imbalance_{y}.csv'), 2)
    if 'balancing_flows' in r: _csv(r['balancing_flows'], os.path.join(out,f'balancing_flows_{y}.csv'), 2)
    if 'zonal' in r:
        _csv(r['zonal']['price'], os.path.join(out,f'zonal_prices_{y}.csv'), 2)
        _csv(r['zonal']['flows'], os.path.join(out,f'zonal_flows_{y}.csv'), 2)
    if 'storage' in r: _csv(r['storage'], os.path.join(out,f'storage_{y}.csv'), 4)
    if 'reserve' in r: _csv(r['reserve'], os.path.join(out,f'reserve_{y}.csv'), 3)
    if 'interchange' in r: _csv(r['interchange'], os.path.join(out,f'interchange_{y}.csv'), 2)
    if 'wheeling' in r: _csv(r['wheeling'], os.path.join(out,f'wheeling_{y}.csv'), 2)
    if 'region_limits' in r: _csv(r['region_limits'], os.path.join(out,f'region_limits_{y}.csv'), 2)
    for key in ('pool_positions','schedule_adjustments'):
        if key in r: _csv(r[key], os.path.join(out,f'{key}_{y}.csv'), 4)
    if 'meta' in r:
        with open(os.path.join(out,'meta.json'),'w', encoding='utf-8') as f:
            json.dump(r['meta'], f, indent=1)
            f.write('\n')
    if 'gen_hourly' in r: _csv(r['gen_hourly'], os.path.join(out,f'generation_hourly_by_type_{y}.csv'), 2)

def _quote(path):
    """Quote a path for the current shell: double quotes on Windows (cmd, PowerShell), shlex.quote elsewhere."""
    path=str(path)
    return subprocess.list2cmdline([path]) if sys.platform=='win32' else shlex.quote(path)

def _next_steps(out, y, report=True):
    """Print the commands to open the report, export to Excel and compare runs, using the real output folder."""
    q=_quote(out)
    print('\nNext steps:')
    if report: print(f'  open the report:   {_quote(os.path.join(out, f"report_{y}.html"))}')
    print(f'  export to Excel:   open-pcm export-results {q}')
    print(f'  compare with run:  open-pcm compare {q} OTHER_OUTPUT_FOLDER')

def run(argv):
    a=argparse.ArgumentParser(prog='open-pcm', epilog='Other commands: '+', '.join(COMMANDS[1:])+'. See open-pcm COMMAND -h.')
    a.add_argument('case'); a.add_argument('out'); a.add_argument('--year',type=int,default=None,help='year to solve (default: base_year in case.json)')
    a.add_argument('--hours',type=int,nargs=2,metavar=('START','END'),help='inclusive hour-of-year range (default 0 167)')
    a.add_argument('--mode', choices=('nodal','zonal','zonal-nodal'),
                   help='nodal (default), zonal, or zonal-nodal; overrides case.json')
    a.add_argument('--blocks', type=int, nargs='+', metavar='N',
                   help='consecutive block lengths in hours; one N repeats to cover the horizon')
    a.add_argument('--lookahead', type=int, default=None, metavar='HOURS', help='additional future hours beyond each retained block')
    a.add_argument('--detail-hours', type=int, default=None, help='exact near-term commitment hours; relax only the distant tail')
    a.add_argument('--terminal-policy', choices=('free','initial','target','value'), default=None, help='storage ending-energy treatment')
    a.add_argument('--initial-state', help='previous meta.json or a chronological checkpoint JSON file')
    a.add_argument('--pools', help='JSON file mapping area names to commercial pool names')
    a.add_argument('--pool-area-column', default=None, help='nodes.csv area column for pool grouping (default zone)')
    a.add_argument('--time-limit' , type=float, help='HiGHS time limit in seconds')
    a.add_argument('--accept-gap', type=float,
                   help='keep a time-limited solve whose relative gap or objective error is at most this')
    a.add_argument('--no-report', action='store_true', help='skip summary_YEAR.json and report_YEAR.html')
    a.add_argument('--skip-check', action='store_true', help='do not run the open-pcm check validation before solving')
    A=a.parse_args(argv); C=Case(A.case, validate=False)
    if not A.skip_check:
        from .validate import check_case, format_problems
        problems=check_case(C)
        if problems:
            print(format_problems(problems)); print('Not solving: fix the problems above, or pass --skip-check.'); return 1
    os.makedirs(A.out,exist_ok=True)
    if A.year is None: A.year=int(C.cfg['base_year'])
    initial_state=None
    if A.initial_state:
        with open(A.initial_state, encoding='utf-8') as f: initial_state=json.load(f)
        initial_state=initial_state.get('final_state',initial_state)
    if A.pools:
        with open(A.pools, encoding='utf-8') as f: C.cfg['market_pools']=json.load(f)
    if A.pool_area_column: C.cfg['pool_area_column']=A.pool_area_column
    H=None if A.hours is None else range(A.hours[0],A.hours[1]+1)
    blocks=None if A.blocks is None else (A.blocks[0] if len(A.blocks)==1 else A.blocks)
    r=dispatch(C,A.year,H,mode=A.mode,blocks=blocks,time_limit=A.time_limit,accept_gap=A.accept_gap,lookahead=A.lookahead,
               detail_hours=A.detail_hours,terminal_policy=A.terminal_policy,initial_state=initial_state)
    y=A.year
    write_outputs(r, y, A.out)
    if not A.no_report:
        from . import report
        name=os.path.basename(os.path.normpath(A.case))
        s=report.write(C, r, y, A.out, case_name=name)
        print(f"load {s['load_MWh']:,.0f} MWh, unserved {s['unserved_MWh']:,.0f} MWh, mean price "
              f"{s['price_mean_usd_mwh']:,.2f} $/MWh. Report: {os.path.join(A.out, f'report_{y}.html')}")
    else: print(f'Outputs: {A.out}')
    print('done')
    _next_steps(A.out, y, report=not A.no_report)
    return 0

if __name__=='__main__':
    sys.exit(main())
