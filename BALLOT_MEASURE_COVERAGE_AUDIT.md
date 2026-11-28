# U.S. statewide ballot-measure coverage audit and repair

Reviewed November 12, 2026. Implemented and verified against the running Election Terminal.

## Result

- All 165 statewide measures have sourced nonzero vote totals: 164 state measures in 40 states, plus D.C. Initiative 86. The roster was reconciled by state, election date and measure identity against [the 2026 catalog](https://ballotpedia.org/2026_ballot_measures).
- 162 statewide measures have accepted calls or projections; 106 were not marked CALLED in the pre-import backup. Calls are distinct from certified final results.
- The remaining statewide measures are Alaska Ballot Measure 2 and California Propositions 4 and 42. Their available evidence does not support a call.
- New Hampshire Question 2 is retained as a local school-district aggregate. Each school district decides separately, so a statewide adoption call is intentionally prohibited.
- Jurisdictions without a statewide measure in this 2026 catalog: Connecticut, Delaware, Illinois, Maine, Mississippi, New Jersey, New York, Pennsylvania, South Carolina, Texas. No fictitious measure was added for them.

## Repairs implemented

- Registered Washington Initiatives 645, 638 and 1, with reviewed statewide source IDs and all 39 county returns. Local Seattle/Tacoma/Bellingham initiatives are not substituted for state measures.
- Connected D.C. Initiative 86 to the [Board of Elections public results service](https://electionresults.dcboe.org/), including all eight wards. Its explicit winner flag supports a call; the unofficial results label does not become certification.
- Recovered local batches for Minnesota, Missouri, Nebraska, Hawaii, New Hampshire and Wyoming, and the new Washington measures. Alaska’s August Ballot Measure 1 now includes all 40 State House districts, reconciled exactly to its official statewide totals.
- Filled the missing Kansas August amendment statewide totals from the [certified state publication](https://www.sos.ks.gov/elections/26elec/2026-Primary-Election-Official-Vote-Totals.pdf). Its separate November citizenship amendment retains its own date and identity.
- Retired 29 duplicate placeholders through aliases and hid three withdrawn or unqualified proposals. Existing result history and canonical navigation remain available. Corrected mismatched titles and descriptions without redesigning the interface.
- Added shared measure-specific passage rules. Florida amendments require 60%; New Hampshire Question 1 requires two-thirds; Colorado’s 55% constitutional-amendment rule retains the Amendment 87 simple-majority exception. A legal No outcome can have fewer votes than Yes.
- Preserved reviewed NBC, NPR and Fox decision flags, including a later desk call when the first feed remains uncalled. Counts remain a coherent source batch. Contradictory decisions are withheld for review.
- Preserved calling provenance: a mathematical projection is not relabelled as a news-desk call or certification. California’s extended mail count requires an external projection or a final result rather than an estimated-complete percentage alone.
- Excluded blanks, overvotes, undervotes and modeled “Estimated Blanks” from voting options, candidate shares, map leaders and the vote-history chart. Exact reviewed source IDs still guard against accidentally dropping a real choice.
- Corrected map shares and margin calculations using recorded voting options. A zero-vote placeholder remains unshaded even when its progress field is populated. Idaho’s six-option advisory question uses the existing per-candidate palette.
- Older captured secondary counts were withheld where newer stored returns were already present. Exact withdrawn import rows are recorded in the audit directory; pre-existing result history was preserved.

## Remaining local coverage gaps

Statewide totals are available for every measure. Complete local coverage is not claimed. These four measures still lack a local breakdown in the verified sources checked:

| State | Date | Measure | Local coverage |
|---|---|---|---|
| Kansas | 2026-08-04 | Constitutional Amendment | 0/105 |
| Tennessee | 2026-11-03 | Amendment 1 | 0/95 |
| Tennessee | 2026-11-03 | Amendment 3 | 0/95 |
| Vermont | 2026-11-03 | Proposal 3 | 0/256 |

The Tennessee public election site returned a CloudFront 403 in both normal HTTP/browser access. The checked NBC page supplies county results only for Amendment 2. The checked Vermont national feeds supply town results only for Proposal 4; the official public general-election JSON inspected did not expose Proposal 3. Kansas’s certified August summary supplies statewide totals; its county breakdown was not located in the verified sources. These are documented gaps, not fabricated geographic allocations.

Other partial local coverage is listed below. Some map subdivisions are uninhabited or do not report independently; an unshaded shape does not automatically mean a missing election. No votes are distributed into those shapes by estimation.

| State | Measure | Subdivisions with recorded votes / mapped subdivisions | Unshaded names |
|---|---|---|---|
| HI | Question 2 | 4/5 | Kalawao |
| HI | Measure 1 | 4/5 | Kalawao |
| IN | Public Question 1 | 89/92 | Benton, Warren, Jennings |
| IN | Question 2 | 87/92 | Spencer, Martin, Benton, Warren, Jennings |
| KS | Constitutional Amendment | 0/105 | Wilson, Chase, Coffey, Labette, Franklin, Scott, Brown, Gray, Kearny, Rush, Hamilton, Nemaha, Pottawatomie, Kiowa, Riley, Wichita, Wyandotte, Atchison, Bourbon, Doniphan, Norton, Marshall, Morton, Seward, Jefferson, Lyon, Russell, Ford, Wabaunsee, Geary, Lincoln, Hodgeman, Sheridan, Ellis, Osage, Graham, Osborne, Mitchell, Pawnee, Finney, Stanton, Dickinson, Thomas, Grant, Elk, Rice, Clark, Butler, Montgomery, Decatur, Jewell, Washington, Kingman, McPherson, Pratt, Douglas, Lane, Chautauqua, Anderson, Greenwood, Barber, Miami, Phillips, Meade, Harper, Wallace, Linn, Johnson, Sedgwick, Sumner, Sherman, Leavenworth, Reno, Morris, Logan, Neosho, Harvey, Allen, Gove, Cherokee, Rawlins, Crawford, Cloud, Jackson, Haskell, Trego, Comanche, Ness, Cheyenne, Saline, Stevens, Greeley, Edwards, Smith, Stafford, Marion, Rooks, Woodson, Ellsworth, Republic, Cowley, Ottawa, Clay, Shawnee, Barton |
| MA | Question 1 | 350/351 | New Ashford |
| MA | Question 2 | 350/351 | New Ashford |
| MA | Question 3 | 350/351 | New Ashford |
| MA | Question 4 | 350/351 | New Ashford |
| MA | Question 5 | 350/351 | New Ashford |
| MA | Question 6 | 350/351 | New Ashford |
| MA | Question 7 | 350/351 | New Ashford |
| MA | Question 8 | 350/351 | New Ashford |
| MA | Question 9 | 349/351 | New Ashford, Windsor |
| MI | Proposal 1 | 78/83 | Gladwin, Dickinson, Arenac, Mackinac, Antrim |
| MI | Michigan Proposal 2 | 78/83 | Gladwin, Dickinson, Arenac, Mackinac, Antrim |
| MO | Amendment 7 | 114/115 | St. Louis |
| MO | Amendment 8 | 114/115 | St. Louis |
| MO | Amendment 6 | 114/115 | St. Louis |
| NH | Question 1 | 237/259 | Atkinson and Gilmanton Academy, Crawfords, Dixs, Ervings, Kilkenny, Second College, Success, Wentworth Location, Hale's, Greens, Martins, Odell, Chandlers, Low and Burbanks, Beans Grant, Livermore, Beans Purchase, Hadleys, Pinkhams, Sargents, Cutts, Thompson and Meserves |
| NH | Question 2 | 235/259 | Atkinson and Gilmanton Academy, Cambridge, Crawfords, Dixs, Ervings, Kilkenny, Second College, Success, Wentworth Location, Hale's, Greens, Martins, Odell, Chandlers, Low and Burbanks, Beans Grant, Dixville, Livermore, Beans Purchase, Hadleys, Pinkhams, Sargents, Cutts, Thompson and Meserves |
| TN | Amendment 1 | 0/95 | Shelby, Sumner, Carter, Monroe, Campbell, Anderson, Wilson, Perry, Dyer, Cocke, Fentress, Humphreys, White, Moore, Tipton, Giles, Hamilton, Sevier, Greene, Robertson, Blount, Bedford, Gibson, Crockett, Union, Coffee, Maury, Meigs, McMinn, Loudon, Putnam, Hickman, Henry, Grainger, Smith, Rhea, Knox, Weakley, Hamblen, Williamson, Marshall, Sullivan, Johnson, Cheatham, Rutherford, Roane, Lauderdale, Benton, Davidson, Scott, Cumberland, Claiborne, DeKalb, Grundy, Henderson, Jackson, Obion, Hancock, Lincoln, Washington, Carroll, Madison, Hardin, Dickson, Bledsoe, Sequatchie, Wayne, Marion, Lake, Montgomery, Stewart, Haywood, Chester, Lewis, Overton, McNairy, Clay, Van Buren, Decatur, Macon, Fayette, Cannon, Houston, Hardeman, Polk, Pickett, Lawrence, Hawkins, Unicoi, Bradley, Morgan, Franklin, Jefferson, Warren, Trousdale |
| TN | Amendment 2 | 94/95 | Rhea |
| TN | Amendment 3 | 0/95 | Shelby, Sumner, Carter, Monroe, Campbell, Anderson, Wilson, Perry, Dyer, Cocke, Fentress, Humphreys, White, Moore, Tipton, Giles, Hamilton, Sevier, Greene, Robertson, Blount, Bedford, Gibson, Crockett, Union, Coffee, Maury, Meigs, McMinn, Loudon, Putnam, Hickman, Henry, Grainger, Smith, Rhea, Knox, Weakley, Hamblen, Williamson, Marshall, Sullivan, Johnson, Cheatham, Rutherford, Roane, Lauderdale, Benton, Davidson, Scott, Cumberland, Claiborne, DeKalb, Grundy, Henderson, Jackson, Obion, Hancock, Lincoln, Washington, Carroll, Madison, Hardin, Dickson, Bledsoe, Sequatchie, Wayne, Marion, Lake, Montgomery, Stewart, Haywood, Chester, Lewis, Overton, McNairy, Clay, Van Buren, Decatur, Macon, Fayette, Cannon, Houston, Hardeman, Polk, Pickett, Lawrence, Hawkins, Unicoi, Bradley, Morgan, Franklin, Jefferson, Warren, Trousdale |
| VT | Proposal 3 | 0/256 | Roxbury, Vershire, Glover, Coventry, Holland, Irasburg, Morgan, Brownington, Tinmouth, Worcester, Brighton, Williamstown, Marshfield, Topsham, Huntington, Montgomery, Chester, Hancock, Lowell, Peru, Belvidere, Craftsbury, Wardsboro, Newark, Sharon, Greensboro, St. Johnsbury, Monkton, Granby, Hinesburg, Andover, Richmond, Sheldon, Woodstock, Troy, Warren's, Albany, Barnard, Plymouth, Weston, Athens, Marlboro, Somerset, Wilmington, Danby, Mount Tabor, Shrewsbury, Sudbury, Avery's, Norton, Warner's, Bakersfield, Berkshire, Franklin, Richford, Granville, Ripton, Warren, Cabot, Fayston, Plainfield, Sunderland, Woodford, Stowe, Chelsea, Orange, Strafford, Putney, Wheelock, Bennington, Landgrove, Sandgate, Winhall, Hardwick, Peacham, Walden, St. George, Underhill, Bridgewater, Stannard, Weathersfield, Halifax, Charleston, Middlebury, Barton, Wells, Baltimore, Searsburg, Ferdinand, Essex Junction, Eden, Pittsfield, Glastenbury, Manchester, Sheffield, Waterford, Bolton, Westford, Derby, Westmore, Starksboro, Dover, Georgia, West Rutland, East Montpelier, Pittsford, Grafton, Bloomfield, Corinth, Bristol, Lewis, Killington, Fairfield, Brookfield, Guilford, Washington, Rochester, Ludlow, Middletown Springs, Townshend, Arlington, Stamford, Wolcott, Buels, Brookline, Kirby, East Haven, Leicester, Groton, Salisbury, Braintree, Stratton, Fletcher, Newfane, Isle La Motte, Hubbardton, Randolph, Cavendish, Swanton, Burke, Dorset, Berlin, Middlesex, Norwich, Westfield, Bethel, Jericho, Hartland, Reading, Royalton, Brattleboro, Dummerston, Stockbridge, West Windsor, Benson, Windsor, Jamaica, Rockingham, Vernon, Whitingham, Windham, Chittenden, Ira, Mendon, Mount Holly, Pawlet, Proctor, Wallingford, Maidstone, Concord, Guildhall, Lemington, Cornwall, New Haven, Orwell, Shoreham, Weybridge, Fairfax, Highgate, Elmore, Hyde Park, Johnson, Waterville, Bradford, Montpelier, Newbury, Thetford, Tunbridge, West Fairlee, Alburgh, Grand Isle, Burlington, South Burlington, Bridport, Williston, Duxbury, Clarendon, Lyndon, Sutton, Readsboro, Rupert, Shaftsbury, North Hero, Goshen, Barnet, Charlotte, West Haven, Whiting, Danville, Colchester, Calais, Shelburne, Addison, Lincoln, Panton, Moretown, Waitsfield, Averill, Lunenburg, Victory, South Hero, Cambridge, Jay, Pomfret, Springfield, Hartford, Ryegate, Fair Haven, Northfield, Castleton, Poultney, Londonderry, Westminster, Enosburgh, Waltham, Winooski, Brunswick, Pownal, Woodbury, Ferrisburgh, Morristown, Fairlee, Brandon, Canaan, Waterbury, Milton, Vergennes, Essex, St. Albans City, St. Albans Town, Newport City, Newport Town, Rutland City, Rutland Town, Barre City, Barre Town |
| VT | Proposal 4 | 238/256 | Warren's, Somerset, Avery's, Warner's, Ferdinand, Essex Junction, Glastenbury, Lewis, Buels, Averill, St. Albans City, St. Albans Town, Newport City, Newport Town, Rutland City, Rutland Town, Barre City, Barre Town |

## Verification

- 319 automated regression tests passed across ingestion, live priority, calling, ballot thresholds, routes, vote history and statewide call refresh. One existing Starlette/httpx deprecation warning was non-fatal.
- All 166 displayed result and map API entries passed: nonzero statewide totals, valid option shares, correct local vote leaders and margins, at most one accepted winner, roster visibility, and duplicate/excluded menu checks.
- Six actual Chrome checks passed: Florida Amendment 2, New Hampshire Question 1, Minnesota’s amendment, Washington Initiative 645, D.C. Initiative 86 and Idaho’s advisory question. Screenshots are retained. No page JavaScript errors were observed in these checks.
- 157 decided binary outcomes matched the independently published catalog, using state, date and measure identity. The advisory plurality question and still-undecided catalog entries were not forced into this binary comparison.
- Ruff passed for the new modules and ballot tests; undefined-name analysis passed for all changed production Python files; JavaScript syntax validation passed.
- The running server was restarted with the fixes. No new paid source, API credential, model call or UI layout was introduced.

## Complete reviewed roster

“Projected” below includes the application’s existing conservative mathematical projection method. It is not a guarantee that every remaining ballot is known, and it does not certify a result.

| State | Date | Measure | Accepted result | Basis | Local coverage |
|---|---|---|---|---|---|
| AK | 2026-08-18 | Ballot Measure 1 | Projected Yes | MATH_CLINCHED | 40/40 |
| AK | 2026-11-03 | Ballot Measure 2 | Uncalled | — | 40/40 |
| AK | 2026-11-03 | Ballot Measure 3 | Yes | NETWORK_PROJECTION | 40/40 |
| AL | 2026-05-19 | Amendment 1 | Yes | PROVIDER_FINAL | 67/67 |
| AL | 2026-05-19 | Amendment 2 | Yes | PROVIDER_FINAL | 67/67 |
| AL | 2026-11-03 | Amendment 1 | Yes | NETWORK_PROJECTION | 67/67 |
| AL | 2026-11-03 | Amendment 2 | Yes | NETWORK_PROJECTION | 67/67 |
| AL | 2026-11-03 | Amendment 3 | Yes | NETWORK_PROJECTION | 67/67 |
| AL | 2026-11-03 | Amendment 4 | Yes | NETWORK_PROJECTION | 67/67 |
| AR | 2026-11-03 | Issue 1 | Projected Yes | MATH_CLINCHED | 75/75 |
| AR | 2026-11-03 | Issue 4 | Projected Yes | MATH_CLINCHED | 75/75 |
| AR | 2026-11-03 | Issue 2 | Projected Yes | MATH_CLINCHED | 75/75 |
| AR | 2026-11-03 | Issue 3 | Projected No | MATH_CLINCHED | 75/75 |
| AZ | 2026-11-03 | Proposition 317 | Yes | NETWORK_PROJECTION | 15/15 |
| AZ | 2026-11-03 | Proposition 141 | Yes | NETWORK_PROJECTION | 15/15 |
| AZ | 2026-11-03 | Proposition 142 | No | NETWORK_PROJECTION | 15/15 |
| AZ | 2026-11-03 | Proposition 144 | No | NETWORK_PROJECTION | 15/15 |
| AZ | 2026-11-03 | Proposition 316 | Yes | NETWORK_PROJECTION | 15/15 |
| AZ | 2026-11-03 | Proposition 318 | Yes | NETWORK_PROJECTION | 15/15 |
| AZ | 2026-11-03 | Proposition 319 | Yes | NETWORK_PROJECTION | 15/15 |
| AZ | 2026-11-03 | Proposition 320 | No | NETWORK_PROJECTION | 15/15 |
| CA | 2026-11-03 | Proposition 1 | Yes | NETWORK_PROJECTION | 58/58 |
| CA | 2026-11-03 | Proposition 2 | Yes | NETWORK_PROJECTION | 58/58 |
| CA | 2026-11-03 | Proposition 3 | Yes | NETWORK_PROJECTION | 58/58 |
| CA | 2026-11-03 | Proposition 4 | Uncalled | — | 58/58 |
| CA | 2026-11-03 | Proposition 5 | Yes | NETWORK_PROJECTION | 58/58 |
| CA | 2026-11-03 | Proposition 37 | Yes | NETWORK_PROJECTION | 58/58 |
| CA | 2026-11-03 | Proposition 38 | Yes | NETWORK_PROJECTION | 58/58 |
| CA | 2026-11-03 | Proposition 39 | No | NETWORK_PROJECTION | 58/58 |
| CA | 2026-11-03 | Proposition 40 | No | NETWORK_PROJECTION | 58/58 |
| CA | 2026-11-03 | Proposition 41 | No | NETWORK_PROJECTION | 58/58 |
| CA | 2026-11-03 | Proposition 42 | Uncalled | — | 58/58 |
| CA | 2026-11-03 | Proposition 43 | No | NETWORK_PROJECTION | 58/58 |
| CA | 2026-11-03 | Proposition 44 | No | NETWORK_PROJECTION | 58/58 |
| CA | 2026-11-03 | Proposition 45 | No | NETWORK_PROJECTION | 58/58 |
| CO | 2026-11-03 | Amendment 81 | No | NETWORK_PROJECTION | 64/64 |
| CO | 2026-11-03 | Amendment 82 | No | NETWORK_PROJECTION | 64/64 |
| CO | 2026-11-03 | Amendment 83 | No | NETWORK_PROJECTION | 64/64 |
| CO | 2026-11-03 | Amendment 84 | No | NETWORK_PROJECTION | 64/64 |
| CO | 2026-11-03 | Amendment 85 | No | NETWORK_PROJECTION | 64/64 |
| CO | 2026-11-03 | Amendment 86 | No | NETWORK_PROJECTION | 64/64 |
| CO | 2026-11-03 | Amendment 87 | Yes | NETWORK_PROJECTION | 64/64 |
| CO | 2026-11-03 | Proposition 132 | Yes | NETWORK_PROJECTION | 64/64 |
| CO | 2026-11-03 | Proposition 133 | Yes | NETWORK_PROJECTION | 64/64 |
| CO | 2026-11-03 | Proposition 134 | Yes | NETWORK_PROJECTION | 64/64 |
| CO | 2026-11-03 | Proposition 135 | Yes | NETWORK_PROJECTION | 64/64 |
| CO | 2026-11-03 | Proposition 136 | No | NETWORK_PROJECTION | 64/64 |
| CO | 2026-11-03 | Proposition 137 | Yes | NETWORK_PROJECTION | 64/64 |
| CO | 2026-11-03 | Proposition NN | Yes | NETWORK_PROJECTION | 64/64 |
| DC | 2026-11-03 | Initiative 86 | Yes | NETWORK_PROJECTION | 8/8 |
| FL | 2026-11-03 | Amendment 1 | No | NETWORK_PROJECTION | 67/67 |
| FL | 2026-11-03 | Amendment 2 | No | NETWORK_PROJECTION | 67/67 |
| FL | 2026-11-03 | Amendment 3 | Yes | NETWORK_PROJECTION | 67/67 |
| GA | 2026-11-03 | Amendment 1 | Yes | NETWORK_PROJECTION | 159/159 |
| GA | 2026-11-03 | Amendment 2 | Yes | NETWORK_PROJECTION | 159/159 |
| GA | 2026-11-03 | Amendment 3 | Yes | NETWORK_PROJECTION | 159/159 |
| HI | 2026-11-03 | Question 2 | Yes | NETWORK_PROJECTION | 4/5 |
| HI | 2026-11-03 | Measure 1 | Yes | NETWORK_PROJECTION | 4/5 |
| IA | 2026-11-03 | Amendment 1 | Yes | NETWORK_PROJECTION | 99/99 |
| ID | 2026-11-03 | Idaho Advisory Question: House Bill 932 | Projected Winchester Model 1873 “Gun that Won the West” (.44-40) | MATH_CLINCHED | 44/44 |
| ID | 2026-11-03 | Idaho Constitutional Amendment: House Joint Resolution 4 | Projected No | MATH_CLINCHED | 44/44 |
| ID | 2026-11-03 | Idaho Constitutional Amendment: House Joint Resolution 6 | Projected Yes | MATH_CLINCHED | 44/44 |
| ID | 2026-11-03 | Proposition 1 | No | NETWORK_PROJECTION | 44/44 |
| IN | 2026-11-03 | Public Question 1 | Yes | NETWORK_PROJECTION | 89/92 |
| IN | 2026-11-03 | Question 2 | Yes | NETWORK_PROJECTION | 87/92 |
| KS | 2026-08-04 | Constitutional Amendment | No | PROVIDER_FINAL | 0/105 |
| KS | 2026-11-03 | Constitutional Amendment | Projected Yes | MATH_CLINCHED | 105/105 |
| KY | 2026-11-03 | Amendment 1 | Yes | NETWORK_PROJECTION | 120/120 |
| LA | 2026-05-16 | Amendment 1 | No | PROVIDER_FINAL | 64/64 |
| LA | 2026-05-16 | Amendment 2 | No | PROVIDER_FINAL | 64/64 |
| LA | 2026-05-16 | Amendment 3 | No | PROVIDER_FINAL | 64/64 |
| LA | 2026-05-16 | Amendment 4 | No | PROVIDER_FINAL | 64/64 |
| LA | 2026-05-16 | Amendment 5 | No | PROVIDER_FINAL | 64/64 |
| LA | 2026-11-03 | Amendment 1 | Yes | NETWORK_PROJECTION | 64/64 |
| LA | 2026-11-03 | Amendment 10 | No | NETWORK_PROJECTION | 64/64 |
| LA | 2026-11-03 | Amendment 2 | No | NETWORK_PROJECTION | 64/64 |
| LA | 2026-11-03 | Amendment 3 | Yes | NETWORK_PROJECTION | 64/64 |
| LA | 2026-11-03 | Amendment 4 | Yes | NETWORK_PROJECTION | 64/64 |
| LA | 2026-11-03 | Amendment 5 | No | NETWORK_PROJECTION | 64/64 |
| LA | 2026-11-03 | Amendment 6 | Yes | NETWORK_PROJECTION | 64/64 |
| LA | 2026-11-03 | Amendment 7 | Yes | NETWORK_PROJECTION | 64/64 |
| LA | 2026-11-03 | Amendment 8 | Yes | NETWORK_PROJECTION | 64/64 |
| LA | 2026-11-03 | Amendment 9 | Yes | NETWORK_PROJECTION | 64/64 |
| MA | 2026-11-03 | Question 1 | Yes | NETWORK_PROJECTION | 350/351 |
| MA | 2026-11-03 | Question 2 | Yes | NETWORK_PROJECTION | 350/351 |
| MA | 2026-11-03 | Question 3 | No | NETWORK_PROJECTION | 350/351 |
| MA | 2026-11-03 | Question 4 | Yes | NETWORK_PROJECTION | 350/351 |
| MA | 2026-11-03 | Question 5 | No | NETWORK_PROJECTION | 350/351 |
| MA | 2026-11-03 | Question 6 | Yes | NETWORK_PROJECTION | 350/351 |
| MA | 2026-11-03 | Question 7 | No | NETWORK_PROJECTION | 350/351 |
| MA | 2026-11-03 | Question 8 | No | NETWORK_PROJECTION | 350/351 |
| MA | 2026-11-03 | Question 9 | Yes | NETWORK_PROJECTION | 349/351 |
| MD | 2026-11-03 | Question 1 | For | NETWORK_PROJECTION | 24/24 |
| MD | 2026-11-03 | Question 2 | For | NETWORK_PROJECTION | 24/24 |
| MD | 2026-11-03 | Question 3 | For | NETWORK_PROJECTION | 24/24 |
| MI | 2026-11-03 | Proposal 1 | No | NETWORK_PROJECTION | 78/83 |
| MI | 2026-11-03 | Michigan Proposal 2 | Yes | NETWORK_PROJECTION | 78/83 |
| MN | 2026-11-03 | Amendment 1 | Yes | NETWORK_PROJECTION | 87/87 |
| MO | 2026-08-04 | Amendment 1 | Yes | PROVIDER_FINAL | 115/115 |
| MO | 2026-08-04 | Amendment 2 | Yes | PROVIDER_FINAL | 115/115 |
| MO | 2026-08-04 | Amendment 4 | No | PROVIDER_FINAL | 115/115 |
| MO | 2026-08-04 | Amendment 5 | No | PROVIDER_FINAL | 115/115 |
| MO | 2026-11-03 | Amendment 3 | No | NETWORK_PROJECTION | 115/115 |
| MO | 2026-11-03 | Amendment 7 | No | NETWORK_PROJECTION | 114/115 |
| MO | 2026-11-03 | Amendment 8 | Yes | NETWORK_PROJECTION | 114/115 |
| MO | 2026-11-03 | Amendment 6 | Yes | NETWORK_PROJECTION | 114/115 |
| MO | 2026-11-03 | Proposition A | No | NETWORK_PROJECTION | 115/115 |
| MT | 2026-11-03 | Initiative 132 | Projected Yes | MATH_CLINCHED | 56/56 |
| MT | 2026-11-03 | Initiative 133 | Projected Yes | MATH_CLINCHED | 56/56 |
| MT | 2026-11-03 | Initiative 194 | Projected Yes | MATH_CLINCHED | 56/56 |
| NC | 2026-11-03 | Constitutional Amendment - Maximum Income Tax Rate Of 3.5% | Projected Yes | MATH_CLINCHED | 100/100 |
| NC | 2026-11-03 | Constitutional Amendment - Property Tax Levy Limit | Projected Yes | MATH_CLINCHED | 100/100 |
| NC | 2026-11-03 | Constitutional Amendment - Require Photo Id For Voting | For | NETWORK_PROJECTION | 100/100 |
| ND | 2026-06-09 | Constitutional Measure 1 | Yes | PROVIDER_FINAL | 53/53 |
| ND | 2026-11-03 | Measure 2 | No | NETWORK_PROJECTION | 53/53 |
| ND | 2026-11-03 | Constitutional Measure 1 | No | NETWORK_PROJECTION | 53/53 |
| NE | 2026-11-03 | Measure 440 | Against | NETWORK_PROJECTION | 93/93 |
| NE | 2026-11-03 | Measure 441 | Against | NETWORK_PROJECTION | 93/93 |
| NE | 2026-11-03 | Measure 442 | For | NETWORK_PROJECTION | 93/93 |
| NE | 2026-11-03 | Amendment No. 1 | Against | NETWORK_PROJECTION | 93/93 |
| NH | 2026-11-03 | Question 1 | No | NETWORK_PROJECTION | 237/259 |
| NH | 2026-11-03 | Question 2 | Local decisions only | — | 235/259 |
| NM | 2026-11-03 | Bond Question 1 | Yes | NETWORK_PROJECTION | 33/33 |
| NM | 2026-11-03 | Bond Question 2 | Yes | NETWORK_PROJECTION | 33/33 |
| NM | 2026-11-03 | Bond Question 3 | Yes | NETWORK_PROJECTION | 33/33 |
| NM | 2026-11-03 | Amendment 1 | Yes | NETWORK_PROJECTION | 33/33 |
| NM | 2026-11-03 | Amendment 2 | Yes | NETWORK_PROJECTION | 33/33 |
| NM | 2026-11-03 | Amendment 3 | Yes | NETWORK_PROJECTION | 33/33 |
| NM | 2026-11-03 | Amendment 4 | For | NETWORK_PROJECTION | 33/33 |
| NV | 2026-11-03 | Question 6 | Yes | NETWORK_PROJECTION | 17/17 |
| NV | 2026-11-03 | Question 7 | Yes | NETWORK_PROJECTION | 17/17 |
| OH | 2026-11-03 | Ohio State Issue 3 To require voters to present photo identification in order to vote | Yes | NETWORK_PROJECTION | 88/88 |
| OK | 2026-06-16 | State Question 832 | No | PROVIDER_FINAL | 77/77 |
| OK | 2026-08-25 | State Question 844 | No | PROVIDER_FINAL | 77/77 |
| OK | 2026-08-25 | State Question 846 | Yes | PROVIDER_FINAL | 77/77 |
| OK | 2026-11-03 | State Question 845 | No | NETWORK_PROJECTION | 77/77 |
| OK | 2026-11-03 | State Question 847 | No | NETWORK_PROJECTION | 77/77 |
| OR | 2026-05-19 | Referendum 120 | No | PROVIDER_FINAL | 36/36 |
| RI | 2026-11-03 | Question 1 | Approve | NETWORK_PROJECTION | 39/39 |
| RI | 2026-11-03 | Question 2 | Approve | NETWORK_PROJECTION | 39/39 |
| RI | 2026-11-03 | Question 3 | Reject | NETWORK_PROJECTION | 39/39 |
| RI | 2026-11-03 | Question 4 | Projected Reject | MATH_CLINCHED | 39/39 |
| RI | 2026-11-03 | Question 5 | Approve | NETWORK_PROJECTION | 39/39 |
| SD | 2026-11-03 | Amendment I | No | NETWORK_PROJECTION | 66/66 |
| SD | 2026-11-03 | Amendment J | Yes | NETWORK_PROJECTION | 66/66 |
| SD | 2026-11-03 | Amendment K | Yes | NETWORK_PROJECTION | 66/66 |
| SD | 2026-11-03 | Amendment L | No | NETWORK_PROJECTION | 66/66 |
| TN | 2026-11-03 | Amendment 1 | Yes | NETWORK_PROJECTION | 0/95 |
| TN | 2026-11-03 | Amendment 2 | Yes | NETWORK_PROJECTION | 94/95 |
| TN | 2026-11-03 | Amendment 3 | Yes | NETWORK_PROJECTION | 0/95 |
| UT | 2026-11-03 | Constitutional Amendment A | FOR | NETWORK_PROJECTION | 29/29 |
| UT | 2026-11-03 | Constitutional Amendment B | AGAINST | NETWORK_PROJECTION | 29/29 |
| VA | 2026-11-03 | Question 1 | Yes | NETWORK_PROJECTION | 133/133 |
| VA | 2026-11-03 | Question 2 | Yes | NETWORK_PROJECTION | 133/133 |
| VA | 2026-11-03 | Question 3 | Yes | NETWORK_PROJECTION | 133/133 |
| VA | 2026-04-21 | April 2026 Special Election Amendment | Yes | PROVIDER_FINAL | 133/133 |
| VT | 2026-11-03 | Proposal 3 | Yes | NETWORK_PROJECTION | 0/256 |
| VT | 2026-11-03 | Proposal 4 | Yes | NETWORK_PROJECTION | 238/256 |
| WA | 2026-11-03 | Initiative 645 | No | NETWORK_PROJECTION | 39/39 |
| WA | 2026-11-03 | Initiative 638 | Yes | NETWORK_PROJECTION | 39/39 |
| WA | 2026-11-03 | Initiative 1 | No | NETWORK_PROJECTION | 39/39 |
| WI | 2026-11-03 | Question 1 | Yes | NETWORK_PROJECTION | 72/72 |
| WI | 2026-11-03 | Question 2 | No | NETWORK_PROJECTION | 72/72 |
| WI | 2026-11-03 | Question 3 | Yes | NETWORK_PROJECTION | 72/72 |
| WV | 2026-11-03 | Amendment 1 | For | NETWORK_PROJECTION | 55/55 |
| WY | 2026-11-03 | Proposition 1 | Against | NETWORK_PROJECTION | 23/23 |

## Evidence and recovery records

- Machine-readable roster and passage rules: `ingestion/us_ballot_measures_2026.json`.
- Sources, captured responses, import ledger, before-state metadata/flags, withdrawn stale import rows, API checks, screenshots and test logs: `output/audits/ballot_measures_2026-11-11/`.
- Pre-edit source/configuration backups: `output/backups/ballot_measures_2026-11-11/`.
- Legal/source references include [Florida Elections](https://dos.fl.gov/elections/laws-rules/constitutional-amendmentsinitiatives/), [Colorado’s official Blue Book](https://content.leg.colorado.gov/sites/default/files/2026-bluebook-english-accessible.pdf), [New Hampshire election details](https://www.sos.nh.gov/2026-election-details), [Alaska’s primary results](https://www.elections.alaska.gov/enr/26PRIM/results/ElectionSummaryReportRPT.pdf), [D.C. BOE](https://electionresults.dcboe.org/), and the pinned public NBC/NPR/Fox state result pages recorded in the registry.
