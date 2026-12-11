# Municipality results: what was filled on December 1, 2026, and what cannot be yet

Scope: the "Subdivision by: Municipality" map outside New England (AR, IL, MI, NJ, NY, OH, PA), 2026 primary and general. Every number is a real source count summed by an exact municipality; nothing is allocated by area or population.

## Coverage now (municipalities with any stored result for the biggest statewide race)

| State | Primary | General | Municipalities |
|---|---:|---:|---:|
| Arkansas | 393 (36%) | 382 (35%) | 1,095 |
| Illinois | 661 (39%) | 132 (8%) | 1,694 |
| Michigan | 182 (12%) | 530 (34%) | 1,540 |
| New Jersey | 73 (13%) | 309 (55%) | 564 |
| New York | 21 (2%) | 210 (21%) | 1,012 |
| Ohio | 38 (2%) | 38 (2%) | 1,690 |
| Pennsylvania | 2,551 (99%) | 357 (14%) | 2,572 |

Before today: Arkansas 0/0, Illinois 573/120, New York 0/204.

## What was added

- **Arkansas** (`ingestion/arkansas_township_results.py`): townships are not reporting units, so a township is stored only where it is exactly the union of whole precincts that already have stored official-export results (a precinct split between townships makes both ineligible). 398 townships, 100 races, 17,226 rows. The rest of Arkansas stays unshaded.
- **Illinois primary**: the resolver now ties a clerk's "BLAIRSVILLE 4" to the Census "Blairsville Precinct" and "Algonquin ALG 24" to Algonquin township (McHenry, Williamson, Randolph, Wabash, Monroe and others): 6,972 → 8,124 rows. Williamson's November feed also loads now.
- **New York**: Monroe County's two district primary races (NY-25, State Senate 54), plus refreshed county feeds (Dutchess now complete, Westchester, Putnam, Lancaster PA).
- **Names**: Census numbered subdivisions ("Precinct 4", "Township 3") showed as "4 Recinct 4" / "3 Ownship 3"; fixed in the boundary builder and the Arkansas and Illinois boundary files rebuilt.

## Why the rest is not there

No state publishes municipal returns for the general election yet. Pennsylvania's and Illinois's statewide precinct files for November are not on their sites (checked December 1; both states publish after certification), New Jersey is now filled from the Division of Elections municipal PDFs (`ingestion/load_new_jersey_municipal.py`, 2026-12-11); Ohio and Michigan publish by county board, and New York by county board. The remaining ~480 counties each publish on their own platform, and many (the "Enhanced Voting" counties listed in `output/audits/municipal_county_search_2026-11-17/`) switch precinct detail off. Cook (suburban), Kane and Peoria print only precinct codes with no township key.

When PA or IL publish their statewide files, `municipal_expansion.pa_primary` / `il_primary` are the models: the same file format, a different election.
