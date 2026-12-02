# Conversion notes: PJM (illustrative, county level)

| item | value |
|---|---|
| nodes | 11893 |
| generators | 3782 |
| storage | 65 |
| branches | 10096 |
| peak_MW | 120014.0 |
| capacity_MW | 210604.1 |

## Assumptions

- public-data network (HIFLD lines, EIA-860 units, county load); not an ISO operational model
- plant costs are generic by technology (see US_TECH in open_pcm/convert.py), not market offers
- hourly load shape built from the atlas seasonal snapshots at 02, 08, 14 and 20 h; solar is a clear-sky shape; wind is synthetic
- 871 MW of mean load on boundary buses shared with another ISO, in counties with no plants here, was left out
- bus peak = atlas mean load / mean of the shape, so energy matches the atlas; bus peaks are not coincident
- 3427 line records without parameters, endpoints or in-service status were left out
- 231 islands with load tied to the nearest bus on the main grid by an unconstrained link
- batteries are 2 h and pumped hydro 10 h; hydro has a 38% annual capacity factor

- buses merged by `county`: 11893 buses became 671; 10096 lines became 1269 (parallel lines combined)
- inter-county transmission limits kept; limits inside a county dropped
- 2 groups had their ties scaled up to import 1.2 x (peak load - local capacity), because the public line data under-represent their supply
