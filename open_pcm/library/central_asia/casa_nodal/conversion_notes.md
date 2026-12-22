# Conversion notes: Central Asia nodal (CASA)

Converted from `/Users/Sajjad/Library/Application Support/Claude/scratch-workspaces/7bc414df-d30f-4b7c-aaf4-6a593877f6c8/74ccf994-3560-4fff-93f8-afeab900f6f4/scratch-2026-11-06-959dc6/regions/open-pcm-central-asia/open_pcm_pro/inputs` for 2027.

| item | value |
|---|---|
| nodes | 2134 |
| generators | 183 |
| storage | 6 |
| branches | 2670 |
| dropped_plants | 15 |
| peak_MW | 46186.3 |
| capacity_MW | 72508.1 |

## Assumptions

- zones are the `country` column
- load shapes: month x hour x weekday/weekend from load_caps_month_hour.csv, by country
- generic 110 kV limits not enforced, as in the source model (generic_110kv_limits = 0): 10000 MVA
- Pakistan buses (1) are an export point valued at 60 $/MWh (pak_export_value_usd_mwh), not local load
- wheeling charges for 10 borders from wheeling.csv
- regions.csv: each zone rolls up to CASA
- no plant is marked must_run: the case data and notes give minimum outputs but no evidence that any plant must run (combined heat and power plants may have heat obligations, which they do not state). The minimums of thermal plants and run-of-river hydro apply only with unit commitment on
