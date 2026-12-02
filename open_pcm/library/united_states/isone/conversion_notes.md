# Conversion notes: ISONE (illustrative, county level)

| item | value |
|---|---|
| nodes | 2214 |
| generators | 2098 |
| storage | 163 |
| branches | 1885 |
| peak_MW | 20534.0 |
| capacity_MW | 32071.5 |

## Assumptions

- public-data network (HIFLD lines, EIA-860 units, county load); not an ISO operational model
- plant costs are generic by technology (see US_TECH in open_pcm/convert.py), not market offers
- hourly load shape built from the atlas seasonal snapshots at 02, 08, 14 and 20 h; solar is a clear-sky shape; wind is synthetic
- bus peak = atlas mean load / mean of the shape, so energy matches the atlas; bus peaks are not coincident
- 775 line records without parameters, endpoints or in-service status were left out
- 58 islands with load tied to the nearest bus on the main grid by an unconstrained link
- batteries are 2 h and pumped hydro 10 h; hydro has a 38% annual capacity factor

- buses merged by `county`: 2214 buses became 102; 1885 lines became 151 (parallel lines combined)
- inter-county transmission limits kept; limits inside a county dropped
