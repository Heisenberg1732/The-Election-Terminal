# Legal readiness audit: The Election Terminal

Date: November 25, 2026 (America/New_York).

Operating assumptions confirmed by the owner: a United States–operated website, free to visitors, with no advertising. The operator's state, legal entity, intended foreign audiences and existing permission agreements were not supplied. Those details can change the analysis.

**Recommendation: do not publicly launch the current package unchanged.** Clear or replace the restricted/uncleared inputs, publish accurate privacy and licensing information, and verify the production configuration first. The factual election functionality can be retained; a complete redesign is unnecessary.

This is a technical legal-risk review, not a lawyer's opinion, a finding that infringement has occurred, or a guarantee against claims. A U.S. lawyer familiar with copyright, internet publishing and privacy should review the clearance decisions and final launch documents. Paying nothing for an input, providing a free website, and being a legally recognized nonprofit are different things. Noncommercial use is not automatically fair use. [U.S. Copyright Office fair-use guidance](https://www.copyright.gov/fair-use/more-info.html).

## 1. What was examined and what was not

Reviewed application routes, templates and browser scripts; ingestion/source clients; portrait provenance; geospatial builders; assistant speech/chat paths; broadcasting controls; database schema and aggregate image-reference metadata; deployment files; dependency declarations and installed package metadata. Searched the source tree for permission, attribution, privacy and licensing records, and checked selected governing sources online.

Read-only inventory results:

| Item | Observed result | Meaning / limitation |
|---|---:|---|
| Installed Python distributions | 133 | This development environment includes optional ingestion, voice and test software. It is not the production image's definitive SBOM. |
| Distinct domains referenced in scanned source/data | 927 | Includes historical datasets, citations and inactive examples; these are not 927 confirmed active integrations. |
| Candidate rows with a photo URL | 4,121 | 3,992 distinct URL/path strings; references do not establish ownership or licensing. |
| Portrait manifest asset entries | 5,188 | Includes variants/derivatives, not 5,188 different people. |
| Asset entries with rights recorded as “unrecorded (asset predates the manifest)” | 5,069 | A confirmed documentation/clearance gap, not proof that each image infringes. |
| Portrait people records with license metadata | 119 | A useful existing foundation; it does not clear all legacy files. |
| Public portrait credit records | 111 | The JSON exists, but I did not find a visible credits page/link wired to it in the inspected templates/scripts. |
| Targeted public-mode and remote-security tests | 184 passed | `tests/test_security.py` and `tests/test_stage3_remote_security.py`; not a penetration test or legal certification. |

Supporting inventories and code references are saved in [output/audits/legal_2026-11-25](output/audits/legal_2026-11-25). No application code was changed. No credentials were printed, no providers were contacted on your behalf, and nothing was deployed.

This review does **not** verify every portrait's original license, every source's historical/current contract, every jurisdiction's election restrictions, the built container's full contents, or the legal enforceability of future site documents. No signed contracts or private permissions were available for inspection. Sources and terms must be rechecked at launch and when they change.

## 2. Ranked findings

“Confirmed” below concerns the technical observation. It does not mean that a court has found a violation. Effort: S = limited documentation/configuration work; M = several focused implementation/verification tasks; L = substantial source-by-source clearance or replacement.

| ID | Priority | Finding / exposure | Confidence | Effort |
|---|---|---|---|---|
| L01 | Pre-launch blocker | Restricted publisher feeds, notably NBC, need permission review or a replacement source. | High: integration and restrictive published terms; existing private permissions unknown | M–L |
| L02 | Pre-launch blocker | GADM-derived public map files need redistribution clearance or replacement. | High: builder provenance and GADM terms | M |
| L03 | Pre-launch blocker | Thousands of portrait assets have unrecorded rights; licensed credits also need a usable public presentation. | High: manifest counts and inspected UI | L; placeholders are a quicker launch option |
| L04 | Pre-launch gate | No complete source/license ledger governs maps, polls, exports and API outputs. | High: mixed sources, incomplete rights records | L, staged by active features |
| L05 | Conditional blocker | PyMuPDF is AGPL/commercial; consequences depend on deployment and integration. | High on dependency/imports; conditional on deployed use | S–M for isolation/replacement; counsel review |
| L06 | Pre-launch gate | Unofficial Edge TTS access and separate engine/model licenses need review. | High on code; public service permission unverified | M |
| L07 | Pre-launch gate | A complete public privacy notice and assistant-specific disclosures are missing. | High on inspected routes/templates and data flows | M |
| L08 | Pre-launch gate | Public deployment must retain hardened owner/broadcast/AI boundaries. | High on configuration and passing tests; production not certified | S–M |
| L09 | Important | Election projections, incomplete data and pollster ratings require defensible editorial controls. | High on feature presence; legal exposure fact-dependent | M |
| L10 | Important | Voter-file/raw-data handling must stay separate from public aggregate statistics. | Current aggregate design confirmed; raw archive coverage not exhaustive | S–M |
| L11 | Important | Accessibility needs a separate functional review. | Review gap confirmed; legal applicability depends on operator/jurisdiction | M–L |
| L12 | Important / conditional | Foreign privacy, database and election-publication rules need targeted review. | Conditional; global features confirmed | M–L |
| L13 | Important | News text, logos, branding and your own code ownership need a clearance process. | Integration/ownership-documentation gap confirmed | M |
| L14 | Operational | Publish operator/contact/correction terms and plan for complaints and incidents. | No complete site policy package located | S–M |

## 3. Findings and recommendations

### L01 — Results feeds: public access is not a blanket republication license

**Evidence:** [app/services/nbc_client.py:59](app/services/nbc_client.py#L59) accesses NBC's `firecracker` results endpoint. The client also documents its connection to candidate headshots. Other builders/source registries refer to publishers and aggregators. A source URL or successful HTTP response does not document permission.

NBCUniversal's published terms expressly restrict extraction, scraping, aggregation and repurposing without authorization. That is a significant clearance issue for the existing integration; this audit cannot determine whether you already have a separate agreement or which contractual provisions are enforceable in your circumstances. [NBCUniversal prohibited actions](https://www.nbcuniversal.com/terms/prohibited-actions), [terms](https://www.nbcuniversal.com/terms).

Recommended treatment:

1. List each active results, polling, news and portrait provider, including fallback/corroboration clients. Separate factual counts, editorial calls, prose, photographs and logos: permission for one may not cover the others.
2. For publisher endpoints, preserve the applicable terms and your authorization. If not authorized, exclude that integration from the public launch until cleared or replace it with suitable official/open sources. Do not quietly relabel publisher data as official data.
3. Prefer official election-authority exports or APIs with documented reuse terms. Their facts may be reusable, but state/local/foreign government material is not automatically covered by the U.S. federal-government public-domain rule. [Copyright Office overview](https://www.copyright.gov/what-is-copyright/).
4. Treat civicAPI differently from a clearly restricted publisher endpoint: its website affirmatively promotes a free, open API for developers and journalists. Record that permission evidence and the exact endpoint/version; clarify redistribution, caching, attribution and upstream third-party material where ambiguous. This is a permission signal, not proof that every upstream photo or news call is sublicensed. [civicAPI](https://civicapi.org/), [API documentation](https://civicapi.org/api-documentation).
5. Verify any AP/other key-based account's actual agreement, audience, caching and redistribution scope. The presence of a configuration variable does not show a valid subscription or license; none was inspected here.

Do not defeat authentication, paywalls, CAPTCHAs or other access barriers, rotate identities to evade blocks, or continue after an applicable revocation without legal advice. Ordinary browser automation is not inherently unlawful, and a terms breach is not automatically a federal computer crime; copyright, contract and state-law exposure can still remain. The DOJ charging policy is not a civil safe harbor. [DOJ CFAA policy explanation](https://www.justice.gov/archives/opa/pr/department-justice-announces-new-policy-charging-cases-under-computer-fraud-and-abuse-act).

### L02 — GADM map redistribution is a concrete launch concern

**Evidence:** [ingestion/build_antigua_election_results.py:111](ingestion/build_antigua_election_results.py#L111) and [ingestion/build_kazakhstan_election_results.py:93](ingestion/build_kazakhstan_election_results.py#L93) fetch GADM boundaries. The generated `app/static/data/antigua_constituencies.geojson` and `kazakhstan_regions.geojson` exist and are in the public static-data tree.

GADM allows academic/other noncommercial use but separately restricts redistribution without prior permission. Its academic-article map exception should not be assumed to authorize a general interactive election website serving GeoJSON. [GADM license](https://gadm.org/license.html).

Before exposing those derived files, obtain suitable written permission, identify an applicable existing grant, or rebuild them from appropriately licensed official/open geometry. Keep evidence of the replacement's license and preserve accurate constituency boundaries: an administrative-area substitute is not necessarily the same electoral unit. A no-ad website does not resolve GADM's separate redistribution condition. This is not a conclusion that every rendered map is infringing; counsel should assess the specific derived files and delivery method.

### L03 — Portrait clearance and attribution are incomplete

**Evidence:** [ingestion/portrait_manifest.py:26](ingestion/portrait_manifest.py#L26) accepts `approved` and `legacy_approved` statuses; legacy assets can explicitly retain unrecorded rights. The manifest contains 5,069 such asset entries. The candidate table contains only a `photo_url`, not a license/author record. [app/static/data/portrait_credits.json](app/static/data/portrait_credits.json) provides 111 credit records, but a JSON file alone does not ensure users receive required attribution.

A politician being publicly known, an image appearing on a campaign/news website, or the program removing its background does not establish reuse rights. The photographer's copyright is distinct from the subject's identity/publicity interests. Commons licenses differ by file; some require attribution and adapted images may need ShareAlike treatment. [Wikimedia reuse guidance](https://commons.wikimedia.org/wiki/Commons:Reusing_content_outside_Wikimedia), [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).

Create a public-release rights status separate from visual/identity approval. For every served portrait or derivative record: original source/file page, photographer/rightsholder, exact license version or permission, license link, retrieval/review date, identity verification, original hash and modification notice. Preserve that chain through cropping/background removal and party-color presentation. License a qualifying ShareAlike adaptation appropriately; this does not automatically license unrelated application code under CC BY-SA.

Use cleared images first. For unresolved images, a neutral silhouette/placeholder is a practical lower-risk launch option. Do not invent a license or assume that putting the party color behind a cutout creates independent rights. Avoid implied endorsement in promotional materials. Present credits accessibly through an image-credit link or associated credits interface, with any specific placement requirements honored.

The existing reviewed Commons pipeline, explicit modification notices and withdrawal records are useful safeguards. Extend them to legacy assets rather than discarding them. No image was removed during this audit.

### L04 — Geodata, polling datasets and exports need a license ledger

**Evidence:** [ingestion/build_australia_states.py:4](ingestion/build_australia_states.py#L4) identifies geoBoundaries/ABS data; [ingestion/build_elsalvador_departments.py:4](ingestion/build_elsalvador_departments.py#L4) identifies geoBoundaries/OpenStreetMap provenance; [app/geo/compute_county_timezones.py:3](app/geo/compute_county_timezones.py#L3) uses OSM-derived timezone data. [app/templates/faq.html:74](app/templates/faq.html#L74) links a combined data-sheet PDF. Individual builders retain some source notes, but there is no complete permission/attribution gate for all public outputs.

Apply these distinctions:

- Natural Earth publishes its map data as public domain, including electronic dissemination. It is a useful lower-friction source where geographically appropriate. [Natural Earth terms](https://www.naturalearthdata.com/about/terms-of-use/).
- geoBoundaries currently directs users to per-boundary source/license records and requires attribution. Do not infer a uniform license for every vintage from a code comment. Include the required map-page credit where specified. [geoBoundaries licensing information](https://www.geoboundaries.org/).
- OSM-derived material can carry ODbL obligations. Distinguish software licenses, source databases, adapted databases and produced maps; applicability to derived timezone labels needs review rather than assuming every output is automatically ODbL. [OpenStreetMap license](https://www.openstreetmap.org/copyright), [timezonefinder licensing](https://timezonefinder.readthedocs.io/en/latest/3_about.html).
- UK OGL data requires the applicable attribution statement; third-party material and excluded rights need separate treatment. [National Archives OGL guidance](https://www.nationalarchives.gov.uk/information-management/re-using-public-sector-information/uk-government-licensing-framework/open-government-licence/).
- FiveThirtyEight's repository generally licenses datasets CC BY 4.0 and code MIT, unless otherwise noted. Verify the exact files, revision and exceptions instead of applying that statement to unrelated polling sites or successors. [Repository licensing](https://github.com/fivethirtyeight/data).

For all other official/county/pollster sources, save actual reuse terms or a documented legal basis. A permissive GitHub software license does not necessarily cover data copied into that repository. Factual votes and percentages are different from copyrighted prose, photography and creative compilations; overseas database rights may also matter. [EU database directive](https://eur-lex.europa.eu/eli/dir/1996/9/oj/eng).

Apply the ledger to **every delivery format**: maps, tooltips, treemaps, PDFs, downloadable files and public JSON endpoints. Bulk exports may raise issues not resolved merely by displaying a few factual figures. Do not apply your own blanket license to third-party material you cannot sublicense. Keep required notices in exported PDFs and distributed datasets, not just the website FAQ.

### L05 — Dependency licenses: deployment matters, especially PyMuPDF

**Evidence:** [requirements-ingestion.txt:5](requirements-ingestion.txt#L5) lists PyMuPDF. [ingestion/municipal_canvass_pdf.py:88](ingestion/municipal_canvass_pdf.py#L88) imports `fitz`; `ingestion/municipal_verified_feeds.py:231` invokes that parser. The installed PyMuPDF metadata identifies AGPL-3.0/commercial dual licensing.

The existing Dockerfile installs runtime requirements, not the complete optional ingestion requirements. Therefore the development installation alone does **not** establish that the public image will contain or expose PyMuPDF. Inventory the actual build and execution paths.

If PyMuPDF is integrated into a networked/distributed covered work, resolve the AGPL obligations or commercial license with counsel. Alternatively replace those parsing paths with appropriately licensed tools already used elsewhere, such as `pdfplumber`/`pypdf`, and verify extraction order and vote-total reconciliation. Standalone offline extraction does not automatically impose an AGPL license on factual vote totals or every downstream website. Isolation is not automatically sufficient either; the actual integration determines the result. [AGPL text](https://www.gnu.org/licenses/agpl-3.0.en.html), [PyMuPDF licensing](https://pymupdf.io/licensing).

Also distinguish ordinary GPL, LGPL and permissive licensing. Conventional GPL does not contain AGPL's network-interaction provision; a server using GPL software is not automatically required to publish its entire source merely because people visit the site. Distribution, modifications, linking and combinations still require review. Preserve required notices and source/relinking obligations where applicable. [GNU license FAQ](https://www.gnu.org/licenses/gpl-faq.html).

Create a deployment-specific SBOM and `THIRD_PARTY_NOTICES` covering Python packages, native libraries bundled in wheels, browser libraries, fonts, models and binaries. D3's existing ISC license and DejaVu's existing license are positive examples. No root `LICENSE`/`COPYING` or consolidated third-party notice file was located, but lack of an open-source license for your **own** code does not itself make operating your site unlawful.

### L06 — Voice engines, model files and online voice service have separate rights

**Evidence:** [requirements-assistant.txt](requirements-assistant.txt) pins Piper, Kokoro-ONNX and Edge TTS. [app/services/metternich_online_voice.py:49](app/services/metternich_online_voice.py#L49) defaults to the unofficial Edge path when installed; line 59 creates the online request. Cached stock MP3 replies can be retained for later delivery. The selected online voice is `en-US-GuyNeural` in `app/services/metternich_voice_profile.py:9`; its comment describes a narrator-style approximation, not a cloned narrator.

The Edge client itself describes using Microsoft's online service without a normal API key. Its open-source license is not a grant of Microsoft's service/output redistribution rights. I did not verify permission for this public, server-mediated use or redistribution of cached speech. Clear that use with Microsoft under applicable terms or keep that path out of public deployment in favor of a permitted speech option. This is **unverified permission**, not a finding that the service is necessarily unlawful. [Client repository](https://github.com/rany2/edge-tts), [Microsoft service terms](https://www.microsoft.com/en-us/servicesagreement).

For local alternatives, verify the exact versions/artifacts, not just engine names:

| Component | Observed license information | Launch action |
|---|---|---|
| Piper 1.8.0 | Installed metadata: GPL-3.0-or-later | Review actual server/distribution integration; retain notices/source obligations where triggered. |
| Northern English voice | Local attribution identifies OpenSLR 83, CC BY-SA 4.0 | Preserve attribution and verify the exact model card and output/derivative conditions. [Dataset](https://www.openslr.org/83/). |
| Kokoro-82M model | Apache-2.0 indicated by upstream/local attribution | Preserve license/notice for the exact model, ONNX conversion and voice pack. [Model](https://huggingface.co/hexgrad/Kokoro-82M). |
| Kokoro runtime / phonemizer | Local attribution identifies MIT runtime and GPL-3.0 eSpeak NG | Review the combination and any distributed binaries; the model license does not replace these licenses. |
| Edge client | Installed metadata: LGPLv3 | Handle software obligations separately from online service permission. |

Do not advertise a celebrity/narrator imitation as that person's authorized voice or introduce voice cloning without separate review. A stock synthetic voice/style choice does not by itself prove identity impersonation. Hosting/model compute may still cost money even when the website is free.

### L07 — Privacy: the assistant has more than one external data flow

**Evidence:** no dedicated privacy/terms/credits templates were found. The FAQ gives a brief assistant explanation. [app/static/js/metternich.js:10](app/static/js/metternich.js#L10) uses browser speech recognition; lines 408–431 configure continuous/interim recognition and look for wake phrases in recognized text. Commands/conversation context are sent by the browser at line 346. Edge synthesis sends reply text externally, and `app/services/metternich_chat.py` implements Anthropic question answering. [app/templates/base.html:14](app/templates/base.html#L14) loads Google Fonts from third-party hosts.

Important distinction: **wake detection is not necessarily local microphone processing**. The browser may use its vendor's recognition service while listening, before your code identifies the assistant's name in the transcript. Do not promise that nothing leaves the device until the wake word. The inspected app code does not establish that raw microphone audio is stored by your server; vendor processing/retention must be described separately.

Before public voice/chat access, map and disclose:

- Host/CDN access logs, IP addresses, security rate-limit state, any cookies/storage and retention.
- Microphone/browser-recognition processing, transcript submission, assistant history, Edge reply synthesis and Anthropic requests; identify actual providers and purposes.
- Broadcast-room identifiers and the map/drawing/session content shared with paired devices.
- Contact/deletion/correction procedures, actual retention periods, subprocessors and material policy-change handling.

Keep microphone use expressly opt-in with a visible listening state, easy stop control, permission revocation guidance and a text-only route. Do not record bystanders or create voiceprints/speaker-identification profiles without separate analysis. Ordinary speech recognition and biometric identification are not interchangeable legal categories.

Publish a truthful privacy notice even if a particular statute's applicability remains uncertain. Free/no-ad status does not establish exemption, and it does not establish nonprofit status. CCPA applies to covered for-profit businesses meeting statutory conditions; do not assume that a small free site automatically meets them. CalOPPA has a separate commercial-site/PII analysis. Other states have different definitions and thresholds. [California CCPA guidance](https://www.oag.ca.gov/privacy/ccpa), [CalOPPA guidance](https://www.oag.ca.gov/privacy/facts/online-privacy/privacy-policy).

COPPA requires separate consideration if the service is child-directed or you have relevant actual knowledge of under-13 use; an “adults only” label is not a substitute for analyzing the real service. Avoid collecting birth dates or identification documents merely to appear compliant. [FTC COPPA guidance](https://www.ftc.gov/business-guidance/resources/complying-coppa-frequently-asked-questions).

For a simpler launch, leave public open-ended chat and arbitrary speech disabled, offer read-only maps/text navigation, and self-host the font with its proper license. If enabling Anthropic, review the API commercial terms/DPA and current usage policy, disclose AI interaction clearly, and retain safeguards for election answers. The API terms permit powering end-user products; do not confuse API access with a personal chat subscription. [Anthropic commercial terms](https://www.anthropic.com/legal/commercial-terms), [current usage policy](https://www.anthropic.com/legal/aup).

### L08 — Public hosting must not expose the desktop owner's control plane

**Positive evidence:** `app/services/security.py:68` supports explicit public mode; [fly.toml:13](fly.toml#L13) enables it. Existing controls restrict owner tools, public AI spending and operational endpoints, sanitize mirrored HTML and constrain origins. `.dockerignore` excludes `.env`, the owner's encrypted assistant account and backups. The selected 184 tests passed. These safeguards should be retained, not treated as missing vulnerabilities.

Before launch on **any** host:

1. Set `ELECTION_TERMINAL_PUBLIC=1`, HTTPS and an explicit production host allow-list. Do not rely solely on Fly-specific detection when using another host.
2. Verify from a real outside browser that owner credential/configuration/ingestion operations, room discovery and privileged diagnostics are blocked as intended. API keys belong only in the server secret store.
3. Keep public assistant chat/speech off until licensed and disclosed; rate limits and budget caps remain necessary when enabled. `app/api/routes_metternich.py:95` and `:101` implement those separate opt-ins.
4. Treat QR codes/room credentials as sensitive control capabilities; verify expiry, revocation, session isolation and no unintended exposure of chat text or credentials in mirrored content. HTML sanitization does not itself prove confidentiality.
5. Review build artifacts and public static paths, not just `.gitignore`. [Dockerfile:24](Dockerfile#L24) copies `data/` into a seed image; use a reviewed deployment allow-list to avoid shipping unnecessary raw downloads, private usage data, account/session material or uncleared assets. The sampled Git check did not find the named `.env`/key/account paths tracked; this was not a complete historical secret scan.

Use a separate production host rather than exposing your personal desktop wholesale. Document incident handling, dependency updates, backup access and deletion. Security promises in the privacy notice must match reality. [FTC security guidance](https://www.ftc.gov/business-guidance/resources/start-security-guide-business).

### L09 — Calls and pollster grades need publication accountability

**Evidence:** the app publishes its own projections and historical accuracy ratings. `app/templates/poll_grading.html:6` already says grades describe historical accuracy and are not a verdict on a firm's honesty; retain that useful distinction. The FAQ already distinguishes a lead, projection and certification. These are strengths, not missing features.

For public release, retain reproducible inputs, calculation/version dates, sample sizes and coverage limitations; identify estimates and incomplete counts; distinguish your projections from official certification and from another newsroom's call. Preserve retraction/correction records and make reporting errors easy.

Grades should be framed as disclosed statistical evaluations, not unsupported accusations of fraud, dishonesty or political intent. A measured signed polling error is not proof of motive. An opinion label is not a universal defense when it implies false underlying facts. Have counsel review prominent claims, especially named-person/organization allegations and misleading party/portrait associations. Do not present your grading as an official endorsement or claim that a source verified a call unless it actually did.

This is an editorial/legal-risk recommendation, not a conclusion that the present grading or projection system is defamatory. Terms disclaimers cannot substitute for accurate underlying reporting.

### L10 — Aggregate voter statistics are different from individual voter files

**Evidence:** the inspected voter-related database tables are aggregate registration/statistics tables, and `app/services/civicapi_early_vote.py` explicitly distinguishes ballot participation/registered party from candidate votes. No individual-voter table was identified in that schema check. The FEC client documents candidate campaign-finance totals, not a public donor-directory feature.

Preserve that scope. Review raw caches and any future voter-file ingestion separately. Do not publish names, addresses, birth dates, identifiers, contact details, protected-voter records or row-level participation files just because a state makes some records obtainable. Restrictions vary by state and permitted purpose. Public availability is not unlimited reuse permission. [Election Assistance Commission guidance](https://www.eac.gov/election-officials/voter-lists-registration-confidentiality-and-voter-list-maintenance), [California voter-file rules](https://www.sos.ca.gov/administration/regulations/current-regulations/elections/access-voter-registration-information).

If individual FEC contributor information is ever added, its names/addresses have specific sale/use restrictions, including solicitation use. Do not apply a blanket “government data is free for anything” policy to it. [FEC guidance](https://www.fec.gov/updates/using-information-obtained-from-fec-reports/).

No comprehensive inspection of every raw archived record was performed, so absence of a voter table is not a certification that all deployment files are free of personal data.

### L11 — Accessibility needs a launch acceptance test

The application relies heavily on SVG maps, color, tooltips, animations, side panels and generated PDFs. The existing FAQ, tables and reduced-motion support help. They do not establish keyboard/screen-reader equivalence for every map interaction.

Have an accessibility specialist test keyboard selection and focus, meaningful region/candidate labels, non-color status distinctions, readable contrast, zoom/reflow, reduced motion, accessible table alternatives and screen-reader announcements for changing results. Provide an accessible HTML alternative where a PDF is not adequately tagged. Use WCAG 2.2 AA as an engineering target; the exact legal standard/applicability depends on jurisdiction and the service. Do not automatically apply government Title II deadlines to this private site or assume a free online service is always exempt. [DOJ web guidance](https://www.ada.gov/resources/web-guidance/), [WCAG 2.2](https://www.w3.org/TR/WCAG22/).

### L12 — International coverage is not international legal clearance

Offering world-election results does not by itself establish that every foreign law applies. Equally, a U.S. server does not eliminate all foreign exposure.

Identify intended audiences and countries specifically served. Review relevant polling/exit-poll publication restrictions, election-day rules, local map/territory labeling issues, government-data licenses and database rights. No country-by-country election-blackout review was completed here; do not treat all countries as cleared. Consider restricting only an affected feature/region where counsel identifies a real requirement rather than automatically blocking every foreign visitor.

GDPR Article 3 can apply to a non-EU operator offering services to people in the EU or monitoring behavior there; mere worldwide accessibility is not the whole test. If triggered, analyze lawful basis, special-category political data, rights requests, international transfers and any representation requirement. Avoid making a blanket cookie-consent or GDPR-exemption claim from the no-ad business model. [Official GDPR text](https://eur-lex.europa.eu/eli/reg/2016/679/oj/eng).

### L13 — News, branding and code ownership

The ticker includes third-party headlines (`app/services/ticker_service.py`), and the product displays portraits, flags, party identifiers and other names. Audit stored headline/snippet content and its source terms; link to original stories and avoid republishing articles, screenshots or news graphics without a suitable basis. Attribution does not cure missing permission.

Use party/candidate names and logos only in a defensible identification/editorial context, with no false affiliation or endorsement. Government seals and third-party trademarks can have separate restrictions. Conduct a real clearance search for “The Election Terminal,” its logo/domain and assistant branding, including similar marks and relevant common-law use; this audit did not perform that search. [USPTO clearance guidance](https://www.uspto.gov/trademarks/basics/why-search-similar-trademarks).

Document ownership/assignments for human contributions and any outside contractors, and retain AI-tool terms/version records for generated code. Do not claim that AI generation guarantees originality, ownership or noninfringement. U.S. copyrightability depends on human authorship, with the actual contribution assessed individually. You can keep your own code proprietary if compatible with third-party obligations; a free website does not require an MIT license. [Copyright Office AI report](https://www.copyright.gov/ai/Copyright-and-Artificial-Intelligence-Part-2-Copyrightability-Report.pdf).

### L14 — Operator documents and complaint handling

Before launch, have counsel finalize: operator/contact information; a truthful privacy notice; appropriate terms of use; third-party notices/credits; a source/methodology page; and a corrections/rights-complaint process. Explain that the site is independent, may display incomplete/unofficial information, and does not issue official voting instructions or certifications. Do not promise immunity through a disclaimer or use terms to claim ownership of all imported data.

A copyright-complaint contact is sensible. A registered DMCA agent/safe-harbor program is a separate, conditional decision, especially if user uploads/hosting/linking features are introduced. Section 512 is not blanket protection for the operator's own selected/republished content. [Copyright Office Section 512 guidance](https://www.copyright.gov/512/).

Nothing about an independent factual election website automatically establishes that it is a political committee. Reassess campaign-finance/disclaimer rules if you add campaign coordination, paid political placements, fundraising, endorsements or advocacy spending. Individual uncompensated internet exceptions and media rules have specific conditions. [FEC internet guidance](https://www.fec.gov/updates/internet-communications-and-activity/), [disclaimer guidance](https://www.fec.gov/help-candidates-and-committees/advertising-and-disclaimers/).

Choose an operator/entity and discuss media/cyber liability coverage if the exposure warrants it. An LLC or insurance is not a substitute for source clearance, and neither guarantees protection from your own conduct. The operator's state is still needed for a tailored business/privacy analysis.

## 4. Small implementation stages for a later coding task

These are recommendations only. They were not implemented during this audit.

### Stage A — Establish the release inventory and quarantine rules

Build separate ledgers for active providers, datasets, assets and software/model artifacts. Each entry should contain an identifier, owner/source URL, version/hash, collection method, applicable terms/license and evidence date, permitted website/API/PDF uses, attribution/modification requirements, personal-data status, review owner and disposition.

Use dispositions such as `cleared`, `cleared-with-attribution`, `permission-pending`, `replace`, and `counsel-reviewed-exception`. Do not equate the existing portrait `legacy_approved` flag with legal clearance. A counsel-approved fair-use exception needs a specific rationale, not a default for all unknown assets.

**Acceptance:** every intended public feature traces to reviewed inputs; no unresolved NBC/GADM/legacy-photo issue silently passes as licensed. Keep a source/asset snapshot and a reversible feature rollback plan.

### Stage B — Clear or replace the highest-risk inputs

Resolve NBC/publisher and GADM uses first; clear portraits in display-priority order, using placeholders where necessary. Keep official/open alternatives where their terms support the intended use. Confirm civicAPI's documented scope and any remaining questions rather than assuming it is equivalent to a restricted publisher feed.

**Acceptance:** replacements preserve race identity, geography, vote totals, provenance and update coverage. Automated checks prevent an uncleared asset or source from reappearing through a fallback importer. Exported files inherit source credits and any required restrictions.

### Stage C — Resolve software/model delivery and credits

Produce a clean production-image SBOM; decide the PyMuPDF integration/license path; verify voice models, phonemizer/binaries and service permissions; assemble license texts and source offers where required. Add appropriate, usable public credits without redesigning the election UI. Some providers require page-level attribution, so a hidden FAQ alone may be insufficient.

**Acceptance:** reviewers can map every distributed dependency/model/asset to a license or permission; derivative notices and attribution are present in web and export formats; software notices are retained in the built image.

### Stage D — Minimize personal data and disclose actual processing

Inventory retention/logging/storage, self-host fonts if desired, keep voice/chat opt-in and public paid-account features off until reviewed, and implement the final privacy/AI notices and contact process. Review broadcast snapshots for confidential fields. Do not automatically add analytics, tracking cookies, account registration or age-ID collection merely for compliance.

**Acceptance:** notice text matches network/storage observations in a clean browser; microphone off stops recognition; text-only navigation works; providers/retention are documented; deletion and incident procedures are actionable. COPPA/state/GDPR applicability is evaluated against the real operator and audience.

### Stage E — Publication accuracy, accessibility and production safety

Retain source/time/estimate/projection distinctions, methodology and grade sample sizes; add correction workflows and an independent-site notice. Perform keyboard/screen-reader/color/reduced-motion testing. Verify public-mode controls externally on the intended host, not just through localhost.

**Acceptance:** no accidental owner/controller exposure, no client-side credentials, correct origin/session boundaries, functioning rate limits and spending caps, accessible alternatives for essential election information, and correction/takedown requests reach a monitored contact.

### Stage F — Counsel sign-off and continuing review

Give counsel this audit, the completed ledgers, exact contracts, production SBOM and site documents. Review remaining uncertain sources, fair-use decisions, privacy applicability, pollster-rating wording, entity/insurance and targeted foreign features. Assign an owner to revisit permissions when source terms, business model, audiences, dependencies or features change.

**Acceptance:** a recorded decision exists for each pre-launch gate and conditional blocker. Any restricted feature remains off until the decision supports release. Recheck the deployed artifact against that approved inventory.

## 5. Practical lower-risk initial release

The most manageable first public version is: read-only results/polls/maps from cleared sources; verified/licensed portraits or silhouettes; required visible credits; truthful data/methodology/privacy/contact pages; public-mode security; no ad tracking; and public open-ended AI/online speech disabled until their terms and disclosures are settled. Preserve the existing map design and navigation. Add desktop-style broadcasting to the public offering only after its session/privacy controls are verified for that environment.

This is a path to reduce exposure, not a requirement to remove your existing features permanently. The most urgent work is rights clearance and a truthful release inventory—not a cosmetic redesign or a generic disclaimer pasted onto the current build.
