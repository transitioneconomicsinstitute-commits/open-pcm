"""Cases as one Excel workbook, and a starter case folder.

A workbook has one sheet per case file: `case` (two columns, key and value),
`nodes`, `generators`, `branches`, `profiles`, and optionally `storage` and
`interchange`. Reading and writing .xlsx needs openpyxl (`pip install open-pcm[excel]`).
"""
import json, shutil
from pathlib import Path
import pandas as pd

TABLES=('nodes','generators','branches','profiles','storage','interchange')
REQUIRED=('nodes','generators','branches','profiles')
EXAMPLE=Path(__file__).resolve().parent/'examples'/'synthetic_4node'
OPTIONAL_HEADERS=dict(
    storage='name,node,mw,mwh,efficiency,initial_mwh,vom\n',
    interchange='name,node,import_mw,export_mw,price_usd_mwh,price_profile\n')

def _need_openpyxl():
    try:
        import openpyxl  # noqa: F401
    except ImportError:
        raise RuntimeError('reading or writing .xlsx needs openpyxl: pip install "open-pcm[excel]"')

def _empty(folder):
    return not folder.exists() or (folder.is_dir() and not any(folder.iterdir()))

def new_case(folder, empty=False):
    """Start a case folder. By default a copy of the synthetic example to edit; empty=True writes headers only."""
    folder=Path(folder)
    if not _empty(folder): raise FileExistsError(f'{folder} already exists and is not empty')
    if empty:
        folder.mkdir(parents=True, exist_ok=True)
        (folder/'case.json').write_text(json.dumps(dict(base_year=2026, voll_usd_mwh=1500, ref_node=1,
                                                        demand_growth=0.0), indent=1)+'\n', encoding='utf-8')
        (folder/'nodes.csv').write_text('node,name,peak_MW,zone\n', encoding='utf-8')
        (folder/'generators.csv').write_text('name,node,type,mw,heat_rate,fuel_usd_mmbtu,vom,profile,min_mw,must_run,energy_mwh_year,reserve_mw\n', encoding='utf-8')
        (folder/'branches.csv').write_text('name,from,to,MVA,x_pu,loss_pct\n', encoding='utf-8')
        (folder/'profiles.csv').write_text('hour,load\n'+''.join(f'{h},\n' for h in range(8760)), encoding='utf-8')
    else:
        shutil.copytree(EXAMPLE, folder, dirs_exist_ok=True)
        c=json.loads((folder/'case.json').read_text(encoding='utf-8'))
        c['description']='Copied from the SYNTHETIC 4-node example. Replace every file with your own data.'
        (folder/'case.json').write_text(json.dumps(c, indent=1)+'\n', encoding='utf-8')
        rm=folder/'README.md'
        if rm.exists(): rm.unlink()
    for name,head in OPTIONAL_HEADERS.items():
        p=folder/f'{name}.csv'
        if not p.exists(): p.write_text(head, encoding='utf-8')
    return folder

def case_to_xlsx(folder, xlsx):
    """Write a case folder to one workbook."""
    _need_openpyxl(); folder=Path(folder)
    cfg=json.loads((folder/'case.json').read_text(encoding='utf-8')) if (folder/'case.json').exists() else {}
    with pd.ExcelWriter(xlsx, engine='openpyxl') as w:
        pd.DataFrame([dict(key=k, value=json.dumps(v) if isinstance(v,(dict,list)) else v) for k,v in cfg.items()],
                     columns=['key','value']).to_excel(w, sheet_name='case', index=False)
        for t in TABLES:
            p=folder/f'{t}.csv'
            if not p.exists() and (folder/f'{t}.csv.gz').exists(): p=folder/f'{t}.csv.gz'
            if p.exists(): pd.read_csv(p).to_excel(w, sheet_name=t, index=False)
    return xlsx

def _value(v):
    if isinstance(v,str):
        s=v.strip()
        if s[:1] in '{[':
            try: return json.loads(s)
            except ValueError: return v
        return v
    if pd.isna(v): return None
    if float(v).is_integer(): return int(v)
    return float(v)

def xlsx_to_case(xlsx, folder, overwrite=False):
    """Write a workbook out as a case folder of CSV files and case.json."""
    _need_openpyxl(); folder=Path(folder)
    if not overwrite and not _empty(folder): raise FileExistsError(f'{folder} already exists and is not empty')
    sheets=pd.read_excel(xlsx, sheet_name=None)
    missing=[t for t in ('case',)+REQUIRED if t not in sheets]
    if missing: raise ValueError('workbook is missing sheet(s): '+', '.join(missing))
    folder.mkdir(parents=True, exist_ok=True)
    cfg={}
    for rec in sheets['case'].to_dict('records'):
        k=rec.get('key')
        if isinstance(k,str) and k.strip(): cfg[k.strip()]=_value(rec.get('value'))
    (folder/'case.json').write_text(json.dumps(cfg, indent=1)+'\n', encoding='utf-8')
    for t in TABLES:
        if t in sheets:
            df=sheets[t].dropna(how='all')
            df=df.loc[:, [c for c in df.columns if not str(c).startswith('Unnamed')]]
            df.to_csv(folder/f'{t}.csv', index=False)
    return folder
