# Conversion notes: WAPP nodal (West Africa)

Converted from `open-pcm-pro/open_pcm_pro/inputs_validated` for 2027.

| item | value |
|---|---|
| nodes | 666 |
| generators | 86 |
| storage | 0 |
| branches | 745 |
| dropped_plants | 10 |
| peak_MW | 8986.0 |
| capacity_MW | 16311.8 |

## Assumptions

- zones are the `country` column
- load shapes from load_shape_8760_2027.csv
- network built from lines.csv and transformers.csv
- wheeling charges for 10 borders from wheeling.csv
- regions.csv: each zone rolls up to WAPP
- no plant is marked must_run: the case data and notes give minimum outputs but no evidence that any plant must run, so the minimums apply only with unit commitment on
