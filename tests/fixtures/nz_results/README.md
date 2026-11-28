Official XML previews captured November 7, 2026, before poll close, from
https://media.election.net.nz/xml/ (election.xml, electorates.xml, parties.xml,
candidates.xml and e01/e01.xml). They contain zero counts, not election results.

geometry_names.json and presentation.json contain existing program metadata;
poll records are omitted from the presentation fixture.

Tests modify these XML structures **in memory** to replay synthetic batches and
corrections. Synthetic votes are never written to application results or the
production database. The live-browser audit uses real production returns.
