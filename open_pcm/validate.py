"""Checks on a loaded case, so bad inputs fail early with a message that names the file and row."""
import re
import numpy as np, pandas as pd
from .model import must_run

class CaseError(ValueError):
    """Raised when case files are inconsistent. Holds every problem found, not just the first."""
    def __init__(self, problems):
        self.problems=list(problems)
        super().__init__('invalid case:\n  - '+'\n  - '.join(self.problems))

REQUIRED={
    'nodes.csv':['node','peak_MW'],
    'generators.csv':['name','node','type','mw'],
    'branches.csv':['from','to','MVA','x_pu'],
    'profiles.csv':['load'],
}
GEN_TYPES=('thermal','hydro','solar','wind')

def _label(df,i,f,col):
    """Spreadsheet position of a problem: header is row 1, so data index i is row i+2."""
    n=df['name'].iloc[i] if 'name' in df.columns else None
    return f'{f} row {i+2}'+(f' ({n})' if isinstance(n,str) and n else '')+f', column {col}'

def _fmt(v):
    return repr(v) if isinstance(v,str) else (f'{v:g}' if isinstance(v,(int,float,np.number)) else str(v))

def _numeric(df,col,f,out,min_value=None,positive=False,optional=False):
    if col not in df.columns: return
    v=pd.to_numeric(df[col],errors='coerce')
    for i in range(len(df)):
        raw=df[col].iloc[i]
        if pd.isna(raw):
            if not optional: out.append(f'{_label(df,i,f,col)}: {col} is empty')
            continue
        x=v.iloc[i]
        if pd.isna(x) or not np.isfinite(x): out.append(f'{_label(df,i,f,col)}: {col}={_fmt(raw)} is not a number'); continue
        if positive and not x>0: out.append(f'{_label(df,i,f,col)}: {col} must be > 0, got {x:g}')
        elif min_value is not None and x<min_value: out.append(f'{_label(df,i,f,col)}: {col} must be >= {min_value:g}, got {x:g}')

_HINTS=(
    ('is not a node in nodes.csv','add the node to nodes.csv or correct the id'),
    ('is missing column','add the column to the file header, then fill it in'),
    ('is not a number','replace it with a plain number (no units or text)'),
    ('is empty','fill in the cell'),
    ('must be >= ','use a value at or above the limit'),
    ('must be > 0','use a value above zero'),
    ('is not a column in profiles.csv','add that column to profiles.csv or correct the name'),
    ('expected one of','use one of the listed types'),
)

def add_hint(msg):
    """Append a one-line fix hint to a known kind of problem message."""
    for key,hint in _HINTS:
        if key in msg: return f'{msg}. Fix: {hint}'
    return msg

def format_problems(problems):
    """Group problem messages by file and end with a count, for the CLI and the GUI."""
    groups={}
    for m in problems:
        head=m.split(' ',1)[0]
        groups.setdefault(head.rstrip(':') if head.endswith(('.csv','.json','.csv:','.json:')) else 'other',[]).append(m)
    lines=[]
    for f,ms in groups.items():
        lines.append(f'{f} ({len(ms)}):'); lines+=['  - '+m for m in ms]
    n=len(problems)
    lines.append(f'{n} problem{"" if n==1 else "s"} found.')
    return '\n'.join(lines)

_ROW=re.compile(r'^(?P<file>\S+) row (?P<row>\d+)(?: \([^)]*\))?, column (?P<column>[^:]+): (?P<problem>.*?)(?:\. Fix: (?P<fix>.*))?$',re.S)

def problem_rows(problems):
    """Split problem strings into dicts with file, row, column, problem and fix. Row and column are None for file-level problems."""
    out=[]
    for m in problems:
        r=_ROW.match(m)
        if r: out.append(dict(file=r['file'],row=int(r['row']),column=r['column'],problem=r['problem'],fix=r['fix'] or ''))
        else:
            head,_,rest=m.partition(': ')
            f=head if head.endswith(('.csv','.json')) and rest else ''
            body=rest if f else m
            body,_,fix=body.partition('. Fix: ')
            out.append(dict(file=f,row=None,column=None,problem=body,fix=fix))
    return out

def check_case(case):
    """Return a list of problems with `case`, each with a fix hint. An empty list means the case looks usable."""
    return [add_hint(m) for m in _check_case(case)]

def _check_case(case):
    out=[]
    tables={'nodes.csv':case.nodes,'generators.csv':case.generators,'branches.csv':case.branches,'profiles.csv':case.profiles}
    for f,cols in REQUIRED.items():
        miss=[c for c in cols if c not in tables[f].columns]
        if miss: out.append(f'{f} is missing column(s): {", ".join(miss)}')
    if out: return out
    nodes=pd.to_numeric(case.nodes.node,errors='coerce')
    if nodes.isna().any(): out.append('nodes.csv: node ids must be integers')
    dup=sorted(set(nodes[nodes.duplicated()].dropna().astype(int)))
    if dup: out.append(f'nodes.csv: duplicate node id(s): {dup}')
    known=set(nodes.dropna().astype(int))
    _numeric(case.nodes,'peak_MW','nodes.csv',out,min_value=0)
    def ref(df,col,f):
        for i,v in enumerate(pd.to_numeric(df[col],errors='coerce')):
            if pd.isna(v) or int(v) not in known:
                out.append(f'{_label(df,i,f,col)}: {col}={_fmt(df[col].iloc[i])} is not a node in nodes.csv')
    g=case.generators
    ref(g,'node','generators.csv'); _numeric(g,'mw','generators.csv',out,min_value=0)
    for c in ('heat_rate','fuel_usd_mmbtu','vom','min_mw','reserve_mw','energy_mwh_year','ramp_up_mw','ramp_down_mw','initial_mw','initial_state_hours','start_usd','start_usd_mw','min_up_h','min_down_h'): _numeric(g,c,'generators.csv',out,min_value=0,optional=True)
    if 'min_mw' in g.columns:
        lo=pd.to_numeric(g.min_mw,errors='coerce'); hi=pd.to_numeric(g.mw,errors='coerce')
        for i in np.where(lo>hi)[0]: out.append(f'{_label(g,i,"generators.csv","min_mw")}: min_mw {lo.iloc[i]:g} is above mw {hi.iloc[i]:g}')
    if 'must_run' in g.columns:
        lo=pd.to_numeric(g.min_mw,errors='coerce').fillna(0) if 'min_mw' in g.columns else pd.Series(0.,index=g.index)
        for i,v in enumerate(g.must_run):
            if pd.isna(v) or str(v).strip()=='': continue
            if str(v).strip().lower() not in ('1','1.0','true','yes','y','0','0.0','false','no','n'):
                out.append(f'{_label(g,i,"generators.csv","must_run")}: must_run must be true or false, got {_fmt(v)}')
            elif must_run(dict(must_run=v)) and (g['type'].iloc[i] not in ('thermal','hydro') or not lo.iloc[i]>0):
                out.append(f'{_label(g,i,"generators.csv","must_run")}: a must_run plant must be thermal or hydro with min_mw above 0')
    for i,t in enumerate(g['type']):
        if t not in GEN_TYPES:
            out.append(f'{_label(g,i,"generators.csv","type")}: type={t!r}, expected one of {", ".join(GEN_TYPES)}')
        elif t=='hydro':
            e=pd.to_numeric(g['energy_mwh_year'],errors='coerce').iloc[i] if 'energy_mwh_year' in g.columns else np.nan
            if pd.isna(e): out.append(f'{_label(g,i,"generators.csv","energy_mwh_year")}: hydro plant needs energy_mwh_year')
            p=g['profile'].iloc[i] if 'profile' in g.columns else None
            if isinstance(p,str) and p and p not in case.profiles.columns:
                out.append(f'{_label(g,i,"generators.csv","profile")}: profile {p!r} is not a column in profiles.csv')
        elif t!='thermal':
            p=g['profile'].iloc[i] if 'profile' in g.columns else None
            if not isinstance(p,str) or not p:
                out.append(f'{_label(g,i,"generators.csv","profile")}: {t} plant needs a profile column name')
            elif p not in case.profiles.columns:
                out.append(f'{_label(g,i,"generators.csv","profile")}: profile {p!r} is not a column in profiles.csv')
    for table,label in [(g,'generators.csv'),(case.storage,'storage.csv')]:
        if table is not None and 'name' in table and table.name.duplicated().any(): out.append(f'{label}: names must be unique for chronological state handoff')
    for col in ('initial_on','initial_state_hours','min_up_h','min_down_h'):
        if col in g:
            vals=pd.to_numeric(g[col],errors='coerce').dropna()
            if ((vals%1)!=0).any(): out.append(f'generators.csv: {col} must use whole hours/status')
            if col=='initial_on' and not vals.isin([0,1]).all(): out.append('generators.csv: initial_on must be 0 or 1')
    b=case.branches
    ref(b,'from','branches.csv'); ref(b,'to','branches.csv')
    _numeric(b,'MVA','branches.csv',out,min_value=0); _numeric(b,'x_pu','branches.csv',out,positive=True)
    _numeric(b,'loss_pct','branches.csv',out,min_value=0,optional=True)
    st=case.storage
    if st is not None and len(st):
        for c in ('name','node','mw','mwh'):
            if c not in st.columns: out.append(f'storage.csv is missing column {c}')
        if 'node' in st.columns: ref(st,'node','storage.csv')
        for c in ('mw','mwh'): _numeric(st,c,'storage.csv',out,min_value=0)
        for col in ('efficiency','charge_efficiency','discharge_efficiency'):
            _numeric(st,col,'storage.csv',out,positive=True,optional=True)
            if col in st and (pd.to_numeric(st[col],errors='coerce')>1).any(): out.append(f'storage.csv: {col} must be <= 1')
        for col in ('charge_mw','discharge_mw'):
            _numeric(st,col,'storage.csv',out,positive=True,optional=True)
        for col in ('min_mwh','initial_mwh','terminal_mwh','terminal_value_usd_mwh','cycle_cost_usd_mwh','standing_loss_per_h','vom'):
            _numeric(st,col,'storage.csv',out,min_value=0,optional=True)
        if 'mwh' in st:
            maximum=pd.to_numeric(st.mwh,errors='coerce')
            minimum=pd.to_numeric(st.min_mwh,errors='coerce').fillna(0) if 'min_mwh' in st else pd.Series(0,index=st.index)
            for col in ('min_mwh','initial_mwh','terminal_mwh'):
                if col in st:
                    v=pd.to_numeric(st[col],errors='coerce')
                    if (v>maximum).any() or (v<minimum).any(): out.append(f'storage.csv: {col} is outside charge bounds')
        if 'standing_loss_per_h' in st and (pd.to_numeric(st.standing_loss_per_h,errors='coerce')>=1).any(): out.append('storage.csv: standing_loss_per_h must be < 1')
        if 'availability_profile' in st:
            for profile in st.availability_profile.dropna():
                if str(profile) and str(profile) not in case.profiles: out.append(f'storage.csv: unknown availability profile {profile!r}')
        if 'efficiency' in st.columns:
            e=pd.to_numeric(st.efficiency,errors='coerce')
            for i in np.where(e>1)[0]: out.append(f'{_label(st,i,"storage.csv","efficiency")}: efficiency must be <= 1, got {e.iloc[i]:g}')
    ic=getattr(case,'interchange',None)
    prices=set()
    if ic is not None and len(ic):
        f='interchange.csv'
        for c in ('name','node'):
            if c not in ic.columns: out.append(f'{f} is missing column {c}')
        if 'node' in ic.columns: ref(ic,'node',f)
        for c in ('import_mw','export_mw'): _numeric(ic,c,f,out,min_value=0,optional=True)
        _numeric(ic,'price_usd_mwh',f,out,optional=True)
        for i in range(len(ic)):
            pp=ic['price_profile'].iloc[i] if 'price_profile' in ic.columns else None
            has_p=isinstance(pp,str) and pp!=''
            if has_p:
                prices.add(pp)
                if pp not in case.profiles.columns: out.append(f'{_label(ic,i,f,"price_profile")}: price_profile {pp!r} is not a column in profiles.csv')
            elif 'price_usd_mwh' not in ic.columns or pd.isna(ic['price_usd_mwh'].iloc[i]):
                out.append(f'{_label(ic,i,f,"price_usd_mwh")}: give price_usd_mwh or price_profile')
    hydro=set(g.loc[g['type']=='hydro','profile'].dropna()) if 'profile' in g.columns else set()
    loads={'load'}
    if 'load_profile' in case.nodes.columns:
        for i,c in enumerate(case.nodes.load_profile):
            if isinstance(c,str) and c:
                loads.add(c)
                if c not in case.profiles.columns: out.append(f'{_label(case.nodes,i,"nodes.csv","load_profile")}: load_profile {c!r} is not a column in profiles.csv')
    cfg=case.cfg
    for k in ('reserve_up_frac','reserve_up_mw','reserve_penalty_usd_mwh'):
        v=cfg.get(k)
        if v is None: continue
        try: v=float(v)
        except (TypeError,ValueError): out.append(f'case.json: {k} must be a number'); continue
        if v<0: out.append(f'case.json: {k} must be >= 0')
    for k,top in (('spill_usd_mwh',np.inf),('losses_in_demand_pct',100.)):
        v=cfg.get(k)
        if v is None or (isinstance(v,str) and not v.strip()): continue
        try: v=float(v)
        except (TypeError,ValueError): out.append(f'case.json: {k} must be a number'); continue
        if not 0<=v<top: out.append(f'case.json: {k} must be '+('>= 0' if top==np.inf else 'from 0 to below 100'))
    v=str(cfg.get('line_losses') or 'demand').strip().lower()
    if v not in ('demand','branch'): out.append(f'case.json: line_losses must be "demand" or "branch", got {v!r}')
    elif v=='branch' and str(cfg.get('losses_in_demand_pct') or '').strip()!='': out.append('case.json: losses_in_demand_pct cannot be combined with line_losses "branch"')
    try: ok=float(cfg.get('flow_cost_usd_mwh',0.))>=0
    except (TypeError,ValueError): ok=False
    if not ok: out.append('case.json: flow_cost_usd_mwh must be a number >= 0')
    if float(cfg.get('reserve_up_frac') or 0)>1: out.append('case.json: reserve_up_frac must be at most 1')
    try: voll=float(cfg.get('voll_usd_mwh',1500.))
    except (TypeError,ValueError): voll=np.nan
    sf=cfg.get('shed_frac'); sf=0.25 if sf is None else sf
    try: sf=float(sf)
    except (TypeError,ValueError): out.append('case.json: shed_frac must be a number'); sf=0.25
    if not np.isfinite(sf) or sf<0 or sf>1: out.append('case.json: shed_frac must be between 0 and 1')
    raw=cfg.get('shed_usd_mwh'); default=None
    if raw is not None and not (isinstance(raw,str) and not raw.strip()):
        try: default=float(raw)
        except (TypeError,ValueError): out.append('case.json: shed_usd_mwh must be a number')
        else:
            if not np.isfinite(default) or default<=0: out.append('case.json: shed_usd_mwh must be > 0')
            elif np.isfinite(voll) and default>=voll: out.append('case.json: shed_usd_mwh must be below voll_usd_mwh')
    if 'shed_usd_mwh' in case.nodes.columns:
        vals=pd.to_numeric(case.nodes.shed_usd_mwh,errors='coerce')
        if vals.notna().any() or default is not None:
            for i,raw_value in enumerate(case.nodes.shed_usd_mwh):
                if pd.isna(raw_value):
                    if default is None: out.append(f'{_label(case.nodes,i,"nodes.csv","shed_usd_mwh")}: shed_usd_mwh is empty and case.json has no default')
                    continue
                value=vals.iloc[i]
                if pd.isna(value) or not np.isfinite(value): out.append(f'{_label(case.nodes,i,"nodes.csv","shed_usd_mwh")}: shed_usd_mwh={_fmt(raw_value)} is not a number')
                elif value<=0: out.append(f'{_label(case.nodes,i,"nodes.csv","shed_usd_mwh")}: shed_usd_mwh must be > 0, got {value:g}')
                elif np.isfinite(voll) and value>=voll: out.append(f'{_label(case.nodes,i,"nodes.csv","shed_usd_mwh")}: shed_usd_mwh must be below voll_usd_mwh, got {value:g}')
    n1=cfg.get('n1')
    if n1 is not None:
        if not isinstance(n1,dict): out.append('case.json: n1 must be an object')
        else:
            bnames=set()
            for brrow in case.branches.to_dict('records'):
                a_,b_=int(brrow['from']),int(brrow['to'])
                bnames.add(str(brrow.get('name',f'{a_}-{b_}')))
            n1mode=n1.get('mode','off')
            if n1mode not in ('off','preventive','corrective'):
                out.append(f'case.json: n1 mode must be off, preventive or corrective; got {n1mode!r}')
            erraw=n1.get('emergency_rating',1.0)
            try: er=float(erraw)
            except (TypeError,ValueError): out.append('case.json: n1 emergency_rating must be a number')
            else:
                if not np.isfinite(er) or er<=0: out.append('case.json: n1 emergency_rating must be > 0')
            mrraw=n1.get('max_rounds',6)
            if isinstance(mrraw,bool) or not isinstance(mrraw,int) or mrraw<1:
                out.append(f'case.json: n1 max_rounds must be an integer >= 1; got {mrraw!r}')
            for key,default,allowed in (('contingencies','auto',('auto','lean','all','full')),
                                        ('monitored','all',('all',))):
                val=n1.get(key,default)
                if key=='contingencies':
                    msg='case.json: n1 contingencies must be "auto"/"lean", "all"/"full" or a list of branch names'
                else:
                    msg="case.json: n1 monitored must be 'all' or a list of branch names"
                if isinstance(val,str):
                    if val not in allowed: out.append(msg)
                elif isinstance(val,list):
                    bad=[str(x) for x in val if str(x) not in bnames]
                    if bad: out.append(f'case.json: n1 {key} has unknown branch {bad[0]!r}')
                else:
                    out.append(msg)
    p=case.profiles
    if len(p)!=8760: out.append(f'profiles.csv must have 8760 rows, got {len(p)}')
    for c in p.columns:
        if c=='hour': continue
        v=pd.to_numeric(p[c],errors='coerce')
        if v.isna().any(): out.append(f'profiles.csv: column {c} has {int(v.isna().sum())} empty or non-numeric value(s)')
        elif c in prices: continue
        elif c in hydro and (v<0).any(): out.append(f'profiles.csv: hydro shape {c} must not be negative')
        elif c in hydro: continue
        elif c in loads and (v<0).any(): out.append(f'profiles.csv: load shape {c} must not be negative')
        elif c in loads: continue
        elif c!='load' and ((v<0)|(v>1)).any(): out.append(f'profiles.csv: capacity factors in {c} must be between 0 and 1')
    rn=case.cfg.get('ref_node')
    if rn is not None and known and int(rn) not in known: out.append(f'case.json: ref_node={rn} is not a node in nodes.csv')
    from .regions import check as region_check
    out.extend(region_check(case))
    g=case.generators
    for col in ('start_usd','start_usd_mw','min_up_h','min_down_h'):
        _numeric(g,col,'generators.csv',out,min_value=0,optional=True)
    try:
        from .run import pool_mapping
        pool_mapping(case)
    except (ValueError,TypeError) as e:
        out.append(str(e))
    return out
