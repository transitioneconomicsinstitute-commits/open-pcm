"""Case data: a folder of CSV files plus case.json. See README for the schema."""
import os, json, numpy as np, pandas as pd

def num(v,d=0.):
    try: v=float(v)
    except (TypeError,ValueError): return d
    return d if v!=v else v

INTERCHANGE_COLUMNS=['name','node','import_mw','export_mw','price_usd_mwh','price_profile']
DEFAULTS=dict(base_year=2026,discount_rate=0.08,voll_usd_mwh=1500.,ref_node=None,demand_growth=0.0,
              line_loss_frac=0.015,flow_cost_usd_mwh=0.01,mode='nodal',imbalance_penalty_usd_mwh=None,line_losses='demand',losses_in_demand_pct=None,
              reserve_up_frac=0.0,reserve_up_mw=0.0,reserve_penalty_usd_mwh=None,spill_usd_mwh=None,
              shed_usd_mwh=None,shed_frac=0.25,
              unit_commitment=False,uc_mip_gap=0.01,uc_time_limit_s=300,uc_min_up_h=1,uc_min_down_h=1,uc_start_usd_mw=0.0)

class Case:
    def __init__(s,path,validate=True):
        s.path=path
        if str(path).lower().endswith('.xlsx'):
            import tempfile
            from .workbook import xlsx_to_case
            s._tmp=tempfile.TemporaryDirectory(prefix='open_pcm_')
            path=str(xlsx_to_case(path, os.path.join(s._tmp.name,'case')))
        def r(f,req=True,cm=None):
            p=os.path.join(path,f)
            if os.path.exists(p): return pd.read_csv(p, comment=cm)
            if os.path.exists(p+'.gz'): return pd.read_csv(p+'.gz', comment=cm)  # large tables may be stored gzipped
            if req: raise FileNotFoundError(f'case is missing {f}')
            return None
        cfg=json.load(open(os.path.join(path,'case.json'), encoding='utf-8')) if os.path.exists(os.path.join(path,'case.json')) else {}
        s.cfg={**DEFAULTS,**cfg}
        s.nodes=r('nodes.csv'); s.generators=r('generators.csv'); s.branches=r('branches.csv')
        s.profiles=r('profiles.csv')
        s.storage=r('storage.csv', req=False)
        if s.storage is None:
            s.storage=pd.DataFrame(columns=['name','node','mw','mwh','efficiency','initial_mwh','vom'])
        s.interchange=r('interchange.csv', req=False)
        if s.interchange is None: s.interchange=pd.DataFrame(columns=INTERCHANGE_COLUMNS)
        s.regions=r('regions.csv', req=False, cm='#')
        s.wheeling=r('wheeling.csv', req=False, cm='#')
        if s.wheeling is not None and 'usd_mwh' not in s.wheeling.columns: s.wheeling=None
        if s.cfg['ref_node'] is None and len(s.nodes) and 'node' in s.nodes.columns:
            try: s.cfg['ref_node']=int(s.nodes.node.iloc[0])
            except (TypeError,ValueError): pass
        if validate:
            from .validate import check_case, CaseError
            problems=check_case(s)
            if problems: raise CaseError(problems)
    def peaks(s,year):
        """Node peak demand in MW for `year`, grown at `demand_growth` per year from `base_year`."""
        g=s.cfg['demand_growth']
        return s.nodes.peak_MW.values*(1+g)**(year-s.cfg['base_year'])
    def load(s,year,hours):
        """node x hour demand in MW. A bus uses its `load_profile` column of profiles.csv when it has one, else `load`."""
        H=np.asarray(hours)
        if 'load_profile' in s.nodes.columns:
            cols=s.nodes.load_profile.where(s.nodes.load_profile.notna() & (s.nodes.load_profile.astype(str)!=''),'load').astype(str)
            sh=np.vstack([s.profiles[c].values[H] for c in cols]) if len(cols) else np.zeros((0,len(H)))
        else:
            sh=np.tile(s.profiles['load'].values[H],(len(s.nodes),1))
        return s.peaks(year)[:,None]*sh

def crf(r,n):
    """Capital recovery factor for rate r over n years; crf(0, n) = 1/n."""
    if n<=0: raise ValueError("n must be positive")
    if r<=-1: raise ValueError("r must be greater than -1")
    if r==0: return 1.0/n
    return r*(1+r)**n/((1+r)**n-1)
