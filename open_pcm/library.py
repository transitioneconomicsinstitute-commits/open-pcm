"""Model library: the packaged models plus the user's own folders.

Packaged models are read-only. To change one, copy it into the workspace
(~/OPEN-PCM/models by default, or $OPEN_PCM_HOME/models) and edit the copy.
Extra library folders can be listed in $OPEN_PCM_LIBRARY, separated by the OS path separator.
"""
import json, os, shutil
from pathlib import Path
import pandas as pd

PKG=Path(__file__).resolve().parent
PACKAGED=(PKG/'examples', PKG/'library')
EDITABLE=('nodes','generators','branches','storage','interchange','regions','wheeling')

def home():
    return Path(os.environ.get('OPEN_PCM_HOME') or Path.home()/'OPEN-PCM')

def workspace():
    return home()/'models'

def results_root():
    return home()/'results'

def roots():
    out=[(p,True) for p in PACKAGED if p.is_dir()]
    out.append((workspace(),False))
    for extra in filter(None,(os.environ.get('OPEN_PCM_LIBRARY') or '').split(os.pathsep)):
        out.append((Path(extra).expanduser(),False))
    return out

def is_packaged(path):
    p=Path(path).resolve()
    for r in PACKAGED:
        try:
            p.relative_to(r.resolve()); return True
        except ValueError:
            pass
    return False

def _count(path):
    try:
        with open(path,'rb') as f: return max(sum(1 for line in f if not line.startswith(b'#'))-1,0)
    except OSError:
        return 0

def describe(folder):
    folder=Path(folder)
    cfg={}
    if (folder/'case.json').is_file():
        try: cfg=json.loads((folder/'case.json').read_text())
        except ValueError: cfg={}
    return dict(path=str(folder), name=cfg.get('title') or folder.name, region=cfg.get('region') or 'Other',
                description=cfg.get('description',''), base_year=cfg.get('base_year'),
                nodes=_count(folder/'nodes.csv'), generators=_count(folder/'generators.csv'),
                branches=_count(folder/'branches.csv'), readonly=is_packaged(folder),
                source=cfg.get('source',''))

def list_models():
    seen=set(); out=[]
    for root,ro in roots():
        if not root.is_dir(): continue
        for dirpath,dirs,files in os.walk(root):
            depth=len(Path(dirpath).relative_to(root).parts)
            if depth>3: dirs[:]=[]; continue
            dirs[:]=sorted(d for d in dirs if not d.startswith('.') and d!='results')
            if 'nodes.csv' in files and ('profiles.csv' in files or 'profiles.csv.gz' in files):
                p=str(Path(dirpath).resolve())
                if p not in seen:
                    seen.add(p); out.append(describe(dirpath))
                dirs[:]=[]
    return sorted(out, key=lambda m:(m['region'] in ('Other','Examples'), m['region']=='Other', m['region'], m['name']))

def copy_model(src, name):
    """Copy a model into the workspace under `name`. Returns the new folder."""
    safe=''.join(ch if ch.isalnum() or ch in '-_ ' else '_' for ch in str(name)).strip()
    if not safe: raise ValueError('give the copy a name')
    dest=workspace()/safe
    if dest.exists(): raise FileExistsError(f'{dest} already exists')
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns('results'))
    cfg_path=dest/'case.json'
    cfg=json.loads(cfg_path.read_text()) if cfg_path.is_file() else {}
    cfg['title']=safe
    cfg_path.write_text(json.dumps(cfg, indent=1)+'\n')
    return dest

def read_table(folder, table):
    p=Path(folder)/f'{table}.csv'
    if not p.is_file(): return pd.DataFrame()
    return pd.read_csv(p, comment='#')

def write_table(folder, table, rows, columns):
    if table not in EDITABLE: raise ValueError(f'{table} cannot be edited here')
    if is_packaged(folder): raise PermissionError('packaged models are read-only; save a copy first')
    df=pd.DataFrame(rows, columns=columns)
    df=df.replace('', pd.NA).dropna(how='all')
    df.to_csv(Path(folder)/f'{table}.csv', index=False)
    return len(df)

def write_config(folder, cfg):
    if is_packaged(folder): raise PermissionError('packaged models are read-only; save a copy first')
    if not isinstance(cfg, dict): raise ValueError('settings must be an object')
    (Path(folder)/'case.json').write_text(json.dumps(cfg, indent=1)+'\n')
