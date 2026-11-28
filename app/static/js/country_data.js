// Shared data interface for country maps (CODEBASE_AUDIT.md A21/A23/A31). A country map used to hand-write one fetch function per data file, each with its own cache, in-flight
// promise and error reset, and nothing made sure the files it combined (boundaries + results) belonged to the same publication. This module gives a country one declaration:
//
//   const nepalData = CountryData.create({ label: "Nepal", files: { national: "nepal_national_results.json", geojson: "nepal_constituencies.geojson", results: "nepal_results.json" } });
//   nepalData.load(["geojson", "results"]).then(({ geojson, results }) => ...)
//
// - one request per file: concurrent callers share the in-flight promise, completed files are cached, a failure is forgotten so the next call retries;
// - files requested TOGETHER are checked for coherence: when the server answers them from data generations (X-Data-Generation, see app/services/data_generations.py) every
//   response must name the same generation. If a publish landed between the requests the set is fetched again (up to `attempts`), and if it never settles the load REJECTS
//   rather than mixing new boundaries with old results. A response without the header (a file that is not part of a generation) is accepted as is;
// - the existing per-country fetch functions stay as thin adapters over this, so renderers do not change.
(function () {
  const DEFAULT_ATTEMPTS = 3;

  function urlFor(name) {
    return typeof staticDataUrl === "function" ? staticDataUrl(name) : `/static/data/${name}`;
  }

  // Fetch every file once; resolve to { data: [...], generations: [...] }.
  function fetchOnce(names, fetchImpl) {
    return Promise.all(
      names.map((name) =>
        fetchImpl(urlFor(name), { cache: "no-cache" }).then((response) => {
          if (!response.ok) throw new Error(`${name}: ${response.status}`);
          const generation = response.headers && response.headers.get ? response.headers.get("X-Data-Generation") : null;
          return response.json().then((json) => ({ json, generation }));
        })
      )
    ).then((parts) => ({ data: parts.map((p) => p.json), generations: parts.map((p) => p.generation) }));
  }

  function coherent(generations) {
    const named = generations.filter((g) => g);
    return named.every((g) => g === named[0]);
  }

  // Resolves to the parsed JSON of each file, in order, once all of them agree on the data generation.
  function fetchCoherentJsonSet(names, options = {}) {
    const attempts = options.attempts || DEFAULT_ATTEMPTS;
    const fetchImpl = options.fetchImpl || ((...args) => window.fetch(...args));
    const attempt = (n) =>
      fetchOnce(names, fetchImpl).then((result) => {
        if (coherent(result.generations)) return result.data;
        if (n >= attempts) throw new Error(`data generation changed while loading ${names.join(", ")}`);
        return attempt(n + 1);
      });
    return attempt(1);
  }

  function create({ label, files, attempts }) {
    const loaded = {}; // key -> parsed JSON
    const inflight = new Map(); // "key,key" -> promise of the whole requested set

    function load(keys) {
      const wanted = keys.slice();
      if (wanted.length === 1 && wanted[0] in loaded) return Promise.resolve({ [wanted[0]]: loaded[wanted[0]] });
      // A set that is already completely loaded together is served from memory.
      if (wanted.every((k) => k in loaded) && togetherSet.has(wanted.slice().sort().join(","))) {
        return Promise.resolve(Object.fromEntries(wanted.map((k) => [k, loaded[k]])));
      }
      const id = wanted.slice().sort().join(",");
      if (inflight.has(id)) return inflight.get(id);
      const promise = fetchCoherentJsonSet(wanted.map((k) => files[k]), { attempts })
        .then((data) => {
          wanted.forEach((k, i) => {
            loaded[k] = data[i];
          });
          togetherSet.add(id);
          return Object.fromEntries(wanted.map((k, i) => [k, data[i]]));
        })
        .catch((error) => {
          throw new Error(`${label} data unavailable: ${error.message}`);
        })
        .finally(() => inflight.delete(id));
      inflight.set(id, promise);
      return promise;
    }

    const togetherSet = new Set();
    return {
      load,
      get: (key) => loaded[key] || null,
      reset: () => {
        Object.keys(loaded).forEach((k) => delete loaded[k]);
        togetherSet.clear();
        inflight.clear();
      },
    };
  }

  window.CountryData = { create, fetchCoherentJsonSet };
})();
