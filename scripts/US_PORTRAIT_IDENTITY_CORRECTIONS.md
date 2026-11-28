# Dan Green and Monica De La Cruz portrait corrections

The existing assets linked to Dan Green (FL-09) and Monica De La Cruz (TX-15) depicted other people. Both primary and general-election candidate records now use verified replacement photographs. Only the four `Candidate.photo_url` fields were changed in the election database; the UI, party palettes, votes and race metadata were preserved.

## Verified sources

- **Dan Green:** [official campaign biography](https://dangreenfl.com/meet-dan/) identifies him as the former Deputy Assistant Secretary of Defense for Strategy and Force Development. The replacement comes from [Daniel R. Green's official DoD portrait on Commons](https://commons.wikimedia.org/wiki/File:Daniel_R._Green.jpg), by JoAnne Sorrentino, marked public domain. This matches the subject named in the campaign biography. No unverified Wikidata identifier was assigned; the manifest records the official-source evidence under a local identity key.
- **Monica De La Cruz:** [official congressional biography](https://delacruz.house.gov/about/) identifies her as the TX-15 representative. The replacement is the [House-authored official portrait on Commons](https://commons.wikimedia.org/wiki/File:Rep._Monica_De_La_Cruz_-_118th_Congress.jpg), marked public domain. Her identity is associated with Wikidata Q115496109.

Both original downloaded source files were checked against their Commons SHA-1 metadata. Source images and metadata remain in `data/portrait_identity_repairs`.

## Saved images and edits

- [Dan Green final PNG](../app/static/images/portraits/us_identity_repairs/dan_green_verified.png)
- [Monica De La Cruz final PNG](../app/static/images/portraits/us_identity_repairs/monica_de_la_cruz_verified.png)
- [Exact prompt set and generated-image paths](../data/portrait_identity_repairs/prompts.json)

The background extraction used **built-in imagegen**, followed by the existing `portrait_pipeline.frame` function for the 512 × 256 transparent canvas. These are AI-assisted derivatives of the verified photographs, rather than pixel-identical originals. The renderer supplies the existing Republican map colour (`#b2182b`); the colour is not baked into the image. White clothing remains white.

All four replaced source assets were backed up without overwriting them. The [publication record](../data/portrait_identity_repairs/publication.json) records candidate IDs, old/new URLs, source attribution, hashes, identity evidence and the backup location. The manifest registers the replacements and URL upgrades, so existing publication helpers can keep using the corrected images. The credits file includes both sources.

## Verification

The existing 33 portrait/publication tests passed. All four running race-result API responses returned the new versioned portrait URLs. Browser verification and screenshots are recorded in [browser_verification.json](../data/portrait_identity_repairs/browser_verification.json).
