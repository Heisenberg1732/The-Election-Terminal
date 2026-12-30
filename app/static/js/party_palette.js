// One palette for the U.S. parties' colours, in both themes (owner, 2026-12-18).
//
// Light mode keeps the colours the site has always used. Dark mode (Settings > Appearance) gets brighter, still unmistakable ones: a blue that reads as blue and a red that reads as red on a dark
// page, and "flip" shades that are deeper but never near-black. The Green and Libertarian parties have their own colours; a regular independent or minor party is grey; the few major independents
// whose races have no third party of their own to stand for them share one purple (MAJOR_INDEPENDENTS). Everything that paints a U.S. party reads it from here, so the map, its keys, the
// sidebar bars, the polling pages and the seat bars cannot drift apart.
//
// The theme is read once, when the page loads (the Settings page changes it, and the map page is opened afterwards).
(function (root) {
  "use strict";

  const LIGHT = {
    DEM: "#2166ac", REP: "#b2182b", LIB: "#f0b400", GRN: "#4fae2e", MAJOR_IND: "#7b3fa0", IND: "#8a8a8a",
    FLIP: { DEM: "#053061", REP: "#67001f", OTHER: "#4a1d6b" },
    // The first shade of a primary's two big parties (a candidate colour, not the party's own).
    DEM_FIRST_SHADE: "#00008b", DEM_DEEP_SHADE: "#2e0854", DEM_PURPLE_SHADE: "#8e44ad",
    PRIMARY_PENDING: "#4a90e2",
  };
  const DARK = {
    // A hold is a light, clear blue / red and a flip a clearly deeper, more saturated one (owner, 2026-12-20: flips must not look like holds). The page is dark, so a flip cannot go near-black;
    // the gap comes from lifting the holds instead.
    DEM: "#5a96ee", REP: "#e9505c", LIB: "#f2c230", GRN: "#62c244", MAJOR_IND: "#a878dc", IND: "#9097a6",
    FLIP: { DEM: "#2147d6", REP: "#b50f2e", OTHER: "#8248c8" },
    DEM_FIRST_SHADE: "#4a6cf0", DEM_DEEP_SHADE: "#9b6fd9", DEM_PURPLE_SHADE: "#b072d1",
    PRIMARY_PENDING: "#8ec5ff",
  };

  // City mayoral elections (owner, 2026-12-25): no two candidates on a city's ballot look alike. A Democrat or Republican is "DEM" / "REP" blue or red where one of each faces the field; everyone else --
  // every no-party and independent candidate, and a second Democrat or Republican -- has a hue of their own (CITY_HUES, never a blue or a red), the same in both rounds, on the map, the lists and the polls.
  // Only "Write-in" is grey. Keyed by the state code the city is held under; a test keeps every name on the ballot listed.
  const CITY_HUES = { teal: ["#00796b", "#2bb3a0"], purple: ["#8e24aa", "#bd5fd3"], amber: ["#a15c00", "#e39b2c"], green: ["#558b2f", "#94cc5a"], gold: ["#b59b00", "#e6d24a"], brown: ["#6d4c41", "#bc9686"], sage: ["#5f8a72", "#a8cdb6"], olive: ["#827717", "#b5ad45"], tan: ["#b08d6a", "#e3c7a4"], forest: ["#1b5e20", "#57a75d"], orange: ["#ef6c00", "#ff9d45"], slate: ["#37474f", "#cfd8dc"], pink: ["#d8579b", "#f49ac4"], lavender: ["#9e86c8", "#cdbcf0"] };
  const CITY_CANDIDATES = {"91": {"Nithya Raman": "DEM", "Spencer Pratt": "REP", "Karen Bass": "purple", "Adam Miller": "teal", "Rae Chen Huang": "amber", "Juanita Lopez": "green", "Andrew K. Kim": "gold", "Suzy Kim": "brown", "Asaad Alnajjar": "sage", "Bryant Acosta": "olive", "John Logsdon": "tan", "Tish Hyman": "forest", "Andrej A. Selivra": "orange", "Nelson Cheng": "slate"}, "92": {"Charlie Crist": "DEM", "Kenneth T. Welch": "purple", "Jim Large": "REP", "Brandi Gabbard": "amber", "Maria Lynne Scruggs": "teal", "Kevin Batdorf": "green"}, "93": {"David Holt": "REP", "Matthew Pallares": "teal"}, "73": {"Ashleigh Aitken": "DEM", "Alfredo Rodriguez": "teal", "Imran Sharief": "purple"}, "75": {"Jim Ross": "amber", "Steve Cavender": "purple", "Hunter Crow": "DEM", "Shaun Mallory": "green", "C. Phillip Dobson": "gold"}, "76": {"Rick Erickson": "REP", "Lisa Cohen-Adkinson": "purple", "Kara Rogers": "amber", "John Gunter": "green", "Dan Sheppard": "gold", "Richard Leon": "brown"}, "77": {"Matt Orlando": "teal", "Jeff Weninger": "REP"}, "79": {"Paulette Guajardo": "teal", "Gil Hernandez": "REP", "David Ainsworth Sr.": "purple", "Kaylynn Paxson": "amber", "Dave Heasley": "green", "Chelise Hyatt": "gold", "John Calkusic": "brown"}, "80": {"John McCann": "REP", "Francisco Tamayo": "DEM", "Yair Gersten": "teal"}, "81": {"Mark Hill": "teal", "Rod Vilhauer": "REP", "John Keating": "amber", "Shona Sowell": "green"}, "82": {"Michelle Romero": "REP", "Hollie Chadwick": "teal", "Adam Price": "DEM", "Andrew \"Your Boy Rue\" Ramirez": "purple", "Angeles Scorsetti": "green"}, "83": {"Larry Agran": "DEM", "Maksim Egorov": "teal"}, "84": {"Al Zapanta": "teal", "Zhanae Jackson": "DEM", "Olivia Novelo Abreu": "purple"}, "85": {"Victor D. Treviño": "amber", "Alyssa Cigarroa": "DEM", "JD Gonzalez": "purple", "Poncho Casso": "teal", "Jorge A. Garza": "green"}, "86": {"Linda Gorton": "REP", "Raquel Carter": "DEM", "Greg O'Neal": "teal", "C. E. Huffman": "purple", "Darnell Tagaloa": "amber", "Skip Horine": "green", "Ramazani Asmani": "gold"}, "87": {"Rex Richardson": "DEM", "Joshua Rodriguez": "REP", "Chris Sweeney": "teal", "Lee Goldin": "purple", "Terri Rivers": "amber", "Oscar Cancio": "green"}, "88": {"Craig Greenberg": "DEM", "Shameka Parrish-Wright": "purple", "Jeff Yocum": "teal", "JusAustin Lane": "amber", "Tina Burnell": "green", "Bob DeVore": "REP", "Lisa Holliday Harris": "brown", "Jody Hurt": "sage", "Douglas Lattimore": "olive", "S. Dattilo": "tan", "Matthew Bailey": "forest"}, "89": {"Mark McBrayer": "REP", "Stephen J. Sanders": "teal", "Peggy Bohmfalk": "purple", "G. Todd Winans": "amber"}, "90": {"Ras Baraka": "DEM", "Jhamar Youngblood": "purple", "Noble Milton": "REP", "Debra Salters": "teal", "Sheila Montague": "amber", "Tanisha Garner": "green", "Douglas Davis": "gold", "Nasheedah Singleton": "brown"}, "94": {"Daniele Monroe-Moreno": "DEM", "Scott Black": "purple", "Henry Thorns": "teal", "Zaire Langdon": "amber", "Gary Bouchard": "green"}, "95": {"Barbara Lee": "DEM", "Julius Robinson": "teal", "Brenda Grisham": "purple", "Mindy Pechenuk": "REP"}, "96": {"Steven Giordano": "DEM", "Shannon Martin": "purple", "Eric Strazzeri": "amber"}, "97": {"Janet Cowell": "DEM", "Ashleigh Heath Armstrong": "teal"}, "98": {"Kate Marshall": "DEM", "Kathleen Taylor": "REP", "George \"Eddie\" Lorton": "amber", "Devon T. Reese": "teal", "Tim Ross": "purple", "Greg \"Nutt\" Nuttle": "green", "Corinthia M. Yancey": "gold", "John Wayne Zink": "brown", "Jesse O. Razo": "sage"}, "99": {"Dan Shimell": "DEM", "Valerie Amezcua": "purple", "Dwayne Shipp": "teal"}};
  // D.C.'s mayoral general, where the two independents would otherwise both be grey. Only these names are fixed: everyone else in D.C. (its primaries, its delegate) follows the usual rules.
  const DC_MAYOR = {"Rhonda Hamilton": "teal", "Nadeem Adam Khan": "purple", "Robert L. Gross": "GRN", "Robert Gross": "GRN", "Write-in": "IND", "Total Write-ins": "IND"};

  function build(isDark) {
    const colors = isDark ? DARK : LIGHT;

    // The fixed colour of a candidate in a city election, or null where the usual rules apply.
    function cityHexFor(fips, name) {
      const city = CITY_CANDIDATES[fips] || (fips === "11" && DC_MAYOR[name] ? DC_MAYOR : null);
      if (!city) return null;
      const own = city[name];
      if (!own) return /write-?in/i.test(name) ? colors.IND : null;       // a later election's ballot is not listed here: the map gives it colours in turn
      return CITY_HUES[own] ? CITY_HUES[own][isDark ? 1 : 0] : colors[own];
    }

    // Independents with a race of their own that is not a third party's: the ones the owner named (2026-12-18) -- Nebraska, Montana, South Dakota and Idaho's Senate races -- plus Maine's
    // independent candidate for governor, who is polled and covered the same way. Everyone else running as an independent, unaffiliated or without a party is grey.
    const MAJOR_INDEPENDENTS = ["dan osborn", "seth bodnar", "brian bengs", "todd achilles", "rick bennett"];
    function plainName(name) {
      return String(name == null ? "" : name).toLowerCase().replace(/\([^)]*\)/g, " ").replace(/[^a-z ]+/g, " ").replace(/\s+/g, " ").trim();
    }
    function isMajorIndependent(name) {
      const plain = plainName(name);
      return !!plain && MAJOR_INDEPENDENTS.includes(plain);
    }

    // The family a source's party text belongs to. Spellings differ by feed ("DEM", "Democratic", "Democrat"; "LIB", "Libertarian"; "GRN", "Green Party", "Pacific Green").
    function key(party) {
      const p = String(party == null ? "" : party).trim().toLowerCase();
      if (!p) return "OTHER";
      if (p === "dem" || p.startsWith("democrat")) return "DEM";
      if (p === "rep" || p.startsWith("republican")) return "REP";
      if (p === "lib" || p.startsWith("libertarian")) return "LIB";
      if (p === "grn" || p.includes("green")) return "GRN";
      if (p === "ind" || p === "independent" || p === "unaffiliated" || p === "no party preference" || p === "npp" || p === "nonpartisan") return "IND";
      return "OTHER";
    }

    function hexToRgb(hex) {
      const n = parseInt(String(hex).slice(1), 16);
      return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
    }

    // The colour of a candidate's party: a major independent by name, otherwise the party's family. Independents and minor parties are grey.
    function hexFor(party, name) {
      const family = key(party);
      if ((family === "IND" || family === "OTHER") && isMajorIndependent(name)) return colors.MAJOR_IND;
      return family === "OTHER" ? colors.IND : colors[family];
    }
    function rgbFor(party, name) {
      return hexToRgb(hexFor(party, name));
    }

    return { dark: isDark, colors, flip: colors.FLIP, key, isMajorIndependent, hexFor, rgbFor, hexToRgb, cityHexFor, MAJOR_INDEPENDENTS, CITY_CANDIDATES, CITY_HUES, DC_MAYOR };
  }

  const detectedDark = typeof document !== "undefined" && document.documentElement.getAttribute("data-theme") === "dark";
  const api = build(detectedDark);
  api.build = build;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.PartyPalette = api;
})(typeof window !== "undefined" ? window : globalThis);
