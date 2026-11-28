# Portrait background repairs

Brazil's portrait helpers omitted the background style, exposing the white CSS default even though the Lula and Flávio Bolsonaro assets were already transparent. Brazil, Peru, Colombia, Portugal and Costa Rica now use the shared `candidatePhotoHtml` renderer with their existing election/map palette. Brazil's unmatched candidates use the map's existing neutral colour. Independent candidates retain their own election colour.

The earlier fixes for France, Slovenia, Mongolia, generic presidential elections, El Salvador and Bulgaria remain in place. Tooltip portraits preserve the map swatch colour when borrowing an image from a result row. The page layout and palette definitions are unchanged.

## Asset publication

Nineteen older referenced portraits had opaque or incomplete backgrounds. Their replacements are 512 × 256 transparent PNGs in [app/static/images/portraits/background_repairs](../app/static/images/portraits/background_repairs). Existing originals remain untouched.

These are AI-assisted image edits made with the **built-in imagegen tool**, followed by the existing `portrait_pipeline.frame` layout step. They were visually compared with the original photographs and checked for transparency and framing. They should not be treated as pixel-identical reproductions of the original photographs.

The complete [prompt set and generation paths](../data/portrait_background_edits.json) records the edits and rejected iterations. The [publication record](../data/portrait_background_publication.json) lists every original and final saved path, hashes, alpha measurements, affected data files and backup location. The [visual review grid](../data/portrait_background_grid.png) compares the originals with the replacements on coloured backgrounds.

Repaired portraits: Radostin Vasilev, Ivelin Mihaylov, Nikolay Nenchev, Bozhidar Bozhanov, Hayri Sadakov, Roberto Arzu, Nery Ramos, Maytee Iraheta, Rafael Aguirre, Delphine Batho, Peter Guthrie, Danijel Zivkovic, Powes Parkop, Jarosław Kaczyński, Hannah Spencer, Matt Goodwin, Richard Thomson, Andy Burnham and Nigel Farage.

The party colour is deliberately applied by the renderer, rather than baked into each photograph. The same portrait can therefore follow a different election's palette without regenerating the image. White clothing remains white.

## Preventing regressions

Each replacement is registered in `ingestion/portrait_manifest.json`, with an old-to-new URL upgrade. The existing `atomic_write_json` publication hook applies these upgrades on future static-data rebuilds. Hardcoded UK references also use the replacement files. Regular data updates do not run image generation or require AI credits.

Regression checks cover map-palette backgrounds, both Brazilian rounds, neutral fallbacks, tooltip swatches, original-file hashes, transparent framing, manifest registration and future roster upgrades. Run:

```powershell
.venv\Scripts\python.exe -B -m pytest tests/test_portraits.py tests/test_portrait_background_repairs.py tests/browser/test_map_control_transitions.py -q
```

Browser checks use an isolated server with background collectors disabled. The portrait inventory is read-only and inspects current static-data, JavaScript and database references.

Verified: 33 portrait/publication tests and 12 browser tests passed; JavaScript syntax checks passed. The final inventory inspected 24,194 references covering 5,081 transparent cutouts and 44 vector assets, with no remaining opaque/incomplete portrait backgrounds. The initial unit-test run could not access pytest's temporary directory; rerunning with temporary-directory access passed. The [Brazil browser screenshot](../data/map_motion_review/brazil-portrait-backgrounds.png) confirms the visible result. The [before/after audit](../data/portrait_background_review.json) retains the original issue list alongside the resolved counts.
