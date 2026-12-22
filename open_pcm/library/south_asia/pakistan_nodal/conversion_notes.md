# Conversion notes: Pakistan nodal

Converted from `open-pcm-pakistan/open_pcm_pro/inputs` for 2027.

| item | value |
|---|---|
| nodes | 881 |
| generators | 122 |
| storage | 0 |
| branches | 1147 |
| dropped_plants | 9 |
| peak_MW | 24544.0 |
| capacity_MW | 36324.0 |

## Assumptions

- bus ids are not all integers: renumbered 1..N, original id kept in bus_id
- zones are the `system` column
- load shapes: month x hour x daytype from load_shape.csv, expanded to 8,760 hours
- regions.csv: each zone rolls up to Pakistan
- must_run marks the six nuclear units (CHASNUPP_1 to CHASNUPP_4, K2, K3). The case data and notes give a minimum output for other plants but no evidence that they must run, so those minimums apply only with unit commitment on
