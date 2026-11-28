"""Morocco's 92 local-list constituencies: polygon mapping + results JSON.

Geometry: real province/prefecture boundaries (geoBoundaries ADM2, built
from OpenStreetMap -- ODbL). Morocco's constituencies are defined by
decree as lists of communes and no boundary file for them exists; 65 of
the 92 are the only constituency in their province or prefecture. The other 27 are
several constituencies inside one of 10 prefectures/provinces (e.g. Casablanca's
8), and can only be drawn as that one shared polygon -- the map shows
their results together and the side panel lists each constituency
separately. See build_constituencies_geojson.
"""
from __future__ import annotations

import unicodedata

import httpx

from app.services import morocco_client as client

ADM2_GEOJSON_URL = (
    "https://github.com/wmgeolab/geoBoundaries/raw/9469f09/releaseData/gbOpen/MAR/ADM2/geoBoundaries-MAR-ADM2.geojson"
)

# Wikipedia section heading -> (accent-free, lower-case keyword that must
# appear in exactly one ADM2 shapeName, display name for the polygon).
CONSTITUENCY_POLYGON = {
    "Al Hoceïma": ("al hoceima", "Al Hoceïma"),
    "Chefchaouen": ("chefchaouen", "Chefchaouen"),
    "Fahs-Anjra": ("fahs-anjra", "Fahs-Anjra"),
    "Larache": ("larache", "Larache"),
    "M'diq-Fnideq": ("m'diq-fnideq", "M'diq-Fnideq"),
    "Ouezzane": ("ouezzane", "Ouezzane"),
    "Tangier-Assilah": ("tangier", "Tangier-Assilah"),
    "Tétouan": ("tetouan", "Tétouan"),
    "Berkane": ("berkane", "Berkane"),
    "Driouch": ("driouch", "Driouch"),
    "Figuig": ("figuig", "Figuig"),
    "Guercif": ("guercif", "Guercif"),
    "Jerada": ("jerada", "Jerada"),
    "Nador": ("province de nador", "Nador"),
    "Oujda-Angad": ("oujda", "Oujda-Angad"),
    "Taourirt": ("taourirt", "Taourirt"),
    "Boulemane": ("boulemane", "Boulemane"),
    "El Hajeb": ("hajeb", "El Hajeb"),
    "Fez North": ("fes", "Fez"),
    "Fez South": ("fes", "Fez"),
    "Ifrane": ("ifrane", "Ifrane"),
    "Karia-Ghafsai": ("taounate", "Taounate"),
    "Taounate-Tissa": ("taounate", "Taounate"),
    "Meknès": ("meknes", "Meknès"),
    "Moulay Yacoub": ("moulay yacoub", "Moulay Yacoub"),
    "Sefrou": ("sefrou", "Sefrou"),
    "Taza": ("taza", "Taza"),
    "El Gharb": ("kenitra", "Kenitra"),
    "Kenitra": ("kenitra", "Kenitra"),
    "Khemisset-Oulmes": ("khemisset", "Khémisset"),
    "Tiflet-Rommani": ("khemisset", "Khémisset"),
    "Rabat-Chellah": ("prefecture of rabat", "Rabat"),
    "Rabat-Ocean": ("prefecture of rabat", "Rabat"),
    "Salé-El Jadida": ("prefecture of sale", "Salé"),
    "Salé-Medina": ("prefecture of sale", "Salé"),
    "Sidi Kacem": ("sidi kacem", "Sidi Kacem"),
    "Sidi Slimane": ("sidi slimane", "Sidi Slimane"),
    "Skhirate-Témara": ("skhirate", "Skhirate-Témara"),
    "Azilal-Demnate": ("azilal", "Azilal"),
    "Bzou-Ouaouizeght": ("azilal", "Azilal"),
    "Béni Mellal": ("beni mellal", "Béni Mellal"),
    "Fquih Ben Salah": ("fquih", "Fquih Ben Salah"),
    "Khénifra": ("khenifra", "Khénifra"),
    "Khouribga": ("khouribga", "Khouribga"),
    "Aïn Chock": ("prefecture of casablanca", "Casablanca"),
    "Aïn Sebaâ-Hay Mohammadi": ("prefecture of casablanca", "Casablanca"),
    "Al Fida-Mers Sultan": ("prefecture of casablanca", "Casablanca"),
    "Ben M'Sick": ("prefecture of casablanca", "Casablanca"),
    "Casablanca-Anfa": ("prefecture of casablanca", "Casablanca"),
    "Hay Hassani": ("prefecture of casablanca", "Casablanca"),
    "Moulay Rachid": ("prefecture of casablanca", "Casablanca"),
    "Sidi Bernoussi": ("prefecture of casablanca", "Casablanca"),
    "Benslimane": ("benslimane", "Benslimane"),
    "Berrechid": ("berrechid", "Berrechid"),
    "El Jadida": ("el jadida province", "El Jadida"),
    "Médiouna": ("mediouna", "Médiouna"),
    "Mohammedia": ("mohammedia", "Mohammedia"),
    "Nouaceur": ("nouaceur", "Nouaceur"),
    "Settat": ("settat", "Settat"),
    "Sidi Bennour": ("sidi bennour", "Sidi Bennour"),
    "Al Haouz": ("al haouz", "Al Haouz"),
    "Chichaoua": ("chichaoua", "Chichaoua"),
    "El Kelâa des Sraghna": ("sraghna", "El Kelâa des Sraghna"),
    "El Medina-Sidi Youssef Ben Ali": ("marrakech", "Marrakech"),
    "Guéliz-Ennakhil": ("marrakech", "Marrakech"),
    "Ménara": ("marrakech", "Marrakech"),
    "Essaouira": ("essaouira", "Essaouira"),
    "Rehamna": ("rhamna", "Rehamna"),
    "Safi": ("province de safi", "Safi"),
    "Youssoufia": ("youssoufia", "Youssoufia"),
    "Errachidia": ("errachidia", "Errachidia"),
    "Midelt": ("midelt", "Midelt"),
    "Ouarzazate": ("ouarzazate", "Ouarzazate"),
    "Tinghir": ("tinghir", "Tinghir"),
    "Zagora": ("zagora", "Zagora"),
    "Agadir-Ida Outanane": ("agadir", "Agadir-Ida Outanane"),
    "Chtouka Aït Baha": ("chtouka", "Chtouka Aït Baha"),
    "Inezgane-Aït Melloul": ("inezgane", "Inezgane-Aït Melloul"),
    "Taroudant North": ("taroudant", "Taroudant"),
    "Taroudant South": ("taroudant", "Taroudant"),
    "Tata": ("tata", "Tata"),
    "Tiznit": ("tiznit", "Tiznit"),
    "Assa-Zag": ("assa-zag", "Assa-Zag"),
    "Guelmim": ("guelmim", "Guelmim"),
    "Sidi Ifni": ("sidi ifni", "Sidi Ifni"),
    "Tan-Tan": ("tan-tan", "Tan-Tan"),
    "Boujdour": ("boujdour", "Boujdour"),
    "Es-Semara": ("es-semara", "Es-Semara"),
    "Laâyoune": ("laayoune", "Laâyoune"),
    "Tarfaya": ("tarfaya", "Tarfaya"),
    "Aousserd": ("aousserd", "Aousserd"),
    "Oued Eddahab": ("oued ed-dahab", "Oued Ed-Dahab"),
}


def fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()


def slug(text: str) -> str:
    import re

    return re.sub(r"[^a-z0-9]+", "_", fold(text)).strip("_")


async def fetch_adm2_geojson() -> dict:
    async with httpx.AsyncClient(timeout=120.0, follow_redirects=True) as http_client:
        resp = await http_client.get(ADM2_GEOJSON_URL)
        resp.raise_for_status()
        return resp.json()


def build_constituencies_geojson(
    adm2: dict, constituencies: dict[str, list[client.ConstituencyResult]],
) -> dict:
    """One feature per province/prefecture that hosts at least one
    constituency, carrying the ids/names of every constituency it hosts.
    Raises if a constituency has no polygon mapping, if a keyword matches
    zero or several province shapes, or if one polygon spans two regions
    -- a failed build leaves the last good file in place rather than
    shipping a wrong map."""
    from shapely.geometry import mapping, shape
    from shapely.geometry.polygon import orient
    from shapely.ops import unary_union

    shapes = [(fold(f["properties"]["shapeName"]), shape(f["geometry"])) for f in adm2["features"]]
    groups: dict[str, dict] = {}
    for region_id, results in constituencies.items():
        for c in results:
            if c.name not in CONSTITUENCY_POLYGON:
                raise RuntimeError(f"Constituency {c.name!r} has no polygon mapping in CONSTITUENCY_POLYGON")
            keyword, display = CONSTITUENCY_POLYGON[c.name]
            matches = [g for n, g in shapes if keyword in n]
            if len(matches) != 1:
                raise RuntimeError(f"Keyword {keyword!r} (for {c.name!r}) matched {len(matches)} province shapes, expected 1")
            group = groups.setdefault(keyword, {"display": display, "region_id": region_id, "geom": matches[0], "constituencies": []})
            if group["region_id"] != region_id:
                raise RuntimeError(f"Polygon {keyword!r} spans regions {group['region_id']} and {region_id}")
            group["constituencies"].append({"id": slug(c.name), "name": c.name})

    features = []
    for _keyword, g in sorted(groups.items(), key=lambda kv: kv[1]["display"]):
        geom = g["geom"].simplify(0.004, preserve_topology=True)
        if geom.geom_type == "Polygon":
            geom = orient(geom, sign=-1.0)
        else:
            geom = unary_union([orient(p, sign=-1.0) for p in geom.geoms])
        pid = slug(g["display"])
        features.append({
            "type": "Feature",
            "id": pid,
            "properties": {
                "id": pid,
                "name": g["display"],
                "regionId": g["region_id"],
                "constituencies": g["constituencies"],
            },
            "geometry": mapping(geom),
        })
    return {"type": "FeatureCollection", "features": features}


def build_constituency_results_json(
    constituencies: dict[str, list[client.ConstituencyResult]], party_abbrev: dict[str, str], party_colors: dict[str, str],
    default_color: str,
) -> dict:
    """{constituencyId: {name, regionId, polygonId, turnoutPct, electorate,
    seats, totalVotes, leadingParty, parties:[{name, abbrev, color, votes,
    seats}]}} -- parties sorted by seats, then votes."""
    out = {}
    for region_id, results in constituencies.items():
        for c in results:
            parties = [
                {
                    "name": p.name,
                    "abbrev": party_abbrev.get(p.name, p.name),
                    "color": party_colors.get(p.name, default_color),
                    "votes": p.votes,
                    "seats": p.seats,
                }
                for p in c.parties
            ]
            parties.sort(key=lambda p: (-(p["seats"] or 0), -(p["votes"] or 0)))
            out[slug(c.name)] = {
                "name": c.name,
                "regionId": region_id,
                "polygonId": slug(CONSTITUENCY_POLYGON[c.name][1]),
                "turnoutPct": c.turnout_pct,
                "electorate": c.electorate,
                "seats": sum(p["seats"] or 0 for p in parties),
                "totalVotes": sum(p["votes"] or 0 for p in parties),
                "leadingParty": parties[0]["name"] if parties else None,
                "parties": parties,
            }
    return out
