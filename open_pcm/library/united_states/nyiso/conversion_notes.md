# Conversion notes: NYISO (illustrative, county level)

| item | value |
|---|---|
| nodes | 2887 |
| generators | 1548 |
| storage | 68 |
| branches | 2041 |
| peak_MW | 22677.6 |
| capacity_MW | 40580.5 |

## Assumptions

- public-data network (HIFLD lines, EIA-860 units, county load); not an ISO operational model
- plant costs are generic by technology (see US_TECH in open_pcm/convert.py), not market offers
- hourly load shape built from the atlas seasonal snapshots at 02, 08, 14 and 20 h; solar is a clear-sky shape; wind is synthetic
- 142 MW of mean load on boundary buses shared with another ISO, in counties with no plants here, was left out
- bus peak = atlas mean load / mean of the shape, so energy matches the atlas; bus peaks are not coincident
- 1271 line records without parameters, endpoints or in-service status were left out
- 60 islands with load tied to the nearest bus on the main grid by an unconstrained link
- batteries are 2 h and pumped hydro 10 h; hydro has a 38% annual capacity factor

- buses merged by `county`: 2887 buses became 85; 2041 lines became 143 (parallel lines combined)
- inter-county transmission limits kept; limits inside a county dropped
