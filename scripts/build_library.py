"""Rebuild the packaged model library in open_pcm/library from TEI source data.

    python scripts/build_library.py SOURCES_DIR [--only NAME ...]

SOURCES_DIR holds checkouts of the TEI repositories (open-pcm-pro, open-pcm-pakistan,
open-pcm-central-asia, liberia-model, sapp-model, europe-validation) and the WattView
ISO network atlas unpacked as iso/iso-network-atlas/<ISO>-network.zip. Each model is
converted with open_pcm.convert, checked, and written with profiles.csv gzipped.
"""
import argparse, gzip, shutil, sys, tempfile, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import open_pcm as P
from open_pcm import convert as C

LIB = ROOT / 'open_pcm' / 'library'

def pro(rel, **kw):
    return lambda S, dest: C.from_pro(S / rel, dest, year=2027, **kw)

MODELS = {
    'west_africa/wapp_nodal': pro('open-pcm-pro/open_pcm_pro/inputs_validated', title='WAPP nodal (West Africa)', region='West Africa', pool='WAPP',
        description='West African Power Pool, 14 countries, 666 buses on the 90-330 kV network (OSM topology, Master Plan 2018 parameters). About 1% of demand is unserved behind network limits.',
        source='TEI open-pcm-pro inputs_validated'),
    'west_africa/liberia_nodal': lambda S, dest: C.from_timeslice_nodal(S / 'liberia-model/data/liberia_nodal', dest, title='Liberia nodal (11 bus)',
        region='West Africa', description='Liberia LEC grid, 11 buses, hourly 2023 demand, Mount Coffee hydro, HFO and CLSG imports.',
        source='TEI liberia-model data/liberia_nodal'),
    'southern_africa/sapp_zonal': lambda S, dest: C.from_sapp_zonal(S / 'sapp-model/inputs', dest, title='SAPP zonal (Southern Africa)',
        region='Southern Africa', description='Southern African Power Pool, 20 zones (South Africa split into 8), 2024 hourly demand and renewables.',
        source='TEI sapp-model inputs'),
    'south_asia/pakistan_nodal': pro('open-pcm-pakistan/open_pcm_pro/inputs', title='Pakistan nodal', region='South Asia', pool='Pakistan',
        description='Pakistan NTDC and K-Electric grid, 881 buses, DISCO load shapes, CPPA-G fleet.', source='TEI open-pcm-pakistan'),
    'central_asia/casa_nodal': pro('open-pcm-central-asia/open_pcm_pro/inputs', title='Central Asia nodal (CASA)', region='Central Asia', pool='CASA',
        description='Kazakhstan, Kyrgyzstan, Tajikistan, Uzbekistan, Turkmenistan, Afghanistan and the CASA-1000 link to Pakistan, 2,134 buses. Known issue: 220 kV line limits in the source data leave about 7-10% of demand unserved, mostly in Uzbekistan and Turkmenistan; the network is under review.',
        source='TEI open-pcm-central-asia'),
    'europe/europe_zonal': lambda S, dest: C.from_europe_zonal(S / 'europe-validation/open_pcm_pro/inputs_zonal', dest,
        title='Europe zonal (ENTSO-E, 2019)', region='Europe',
        description='90 bidding-zone and TYNDP nodes, 2019 load and weather, NTC borders. Observed 2019 day-ahead prices are included for comparison.',
        source='TEI europe-validation inputs_zonal'),
}
for iso in ('ERCOT', 'CAISO', 'PJM', 'MISO', 'SPP', 'NYISO', 'ISONE'):
    def build(S, dest, iso=iso):
        tmp = Path(tempfile.mkdtemp())
        with zipfile.ZipFile(S / f'iso/iso-network-atlas/{iso}-network.zip') as z:
            z.extract('network.json', tmp)
        C.from_iso_atlas(tmp / 'network.json', tmp / 'full', title=f'{iso} (illustrative, county level)', region='United States',
            description=f'{iso} footprint from public data (HIFLD transmission, EIA-860 plants, county load), one bus per county. '
                        'Generic costs and synthetic wind and solar: for screening and teaching, not an ISO operational model.',
            source='WattView ISO network atlas (HIFLD, EIA-860 2025, OEDI 8562 county load)')
        out = C.reduce_case(tmp / 'full', dest, 'county', note='inter-county transmission limits kept; limits inside a county dropped', min_import=1.2)
        shutil.rmtree(tmp, ignore_errors=True)
        return out
    MODELS[f'united_states/{iso.lower()}'] = build

def install(name, builder, sources):
    dest = LIB / name
    if dest.exists(): shutil.rmtree(dest)
    builder(sources, dest)
    prof = dest / 'profiles.csv'
    if prof.exists() and prof.stat().st_size > 1_000_000:
        with open(prof, 'rb') as a, gzip.open(str(prof) + '.gz', 'wb', compresslevel=9) as b: shutil.copyfileobj(a, b)
        prof.unlink()
    problems = P.check_case(P.Case(str(dest), validate=False))
    print(f'{name}: {"ok" if not problems else str(len(problems)) + " problems: " + "; ".join(problems[:3])}')

def main():
    a = argparse.ArgumentParser(); a.add_argument('sources'); a.add_argument('--only', nargs='*')
    A = a.parse_args(); S = Path(A.sources).resolve()
    for name, b in MODELS.items():
        if A.only and not any(o in name for o in A.only): continue
        install(name, b, S)

if __name__ == '__main__':
    main()
