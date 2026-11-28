# Vendored D3

| | |
|---|---|
| Package | `d3` 7.9.0 (npm), file `dist/d3.min.js` -> `d3.v7.9.0.min.js` |
| Source | https://registry.npmjs.org/d3/-/d3-7.9.0.tgz (npm integrity `sha512-e1U46jVP+w7Iut8Jt8ri1YsPOvFpg46k+K8TpCb0P+zjCkjkPnV7WzfDJzMHy1LnA+wj5pLT1wjO901gLXeEhA==`) |
| File SHA-256 | `f2094bbf6141b359722c4fe454eb6c4b0f0e42cc10cc7af921fc158fceb86539` |
| File SRI | `sha384-CjloA8y00+1SDAUkjs099PVfnY2KmDC2BZnws9kh8D/lX1s46w6EPhpXdqMfjK6i` |
| License | ISC (see `LICENSE`, copied unchanged from the package) |
| Vendored | 2026-10-22, replacing `https://unpkg.com/d3@7/dist/d3.js` (a moving major-version URL with no integrity hash; `d3@7` resolved to 7.9.0 that day) |

The map loads this file from the app's own origin, so a CDN outage no longer prevents the map from starting.
To upgrade: download the new package tarball, verify its npm integrity, copy `dist/d3.min.js` to a new versioned filename, update the hashes above and the two
`<script>` tags (`map.html`, `race_polling.html`), and re-run `tests/test_stage11_dependencies.py` and the browser tests.
