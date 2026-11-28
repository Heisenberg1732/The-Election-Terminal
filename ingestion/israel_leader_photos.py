"""Party leader portraits for the Israel map and polling pages.

The 16 photos in app/static/images/israel_candidates/ are the lead images of
each leader's English Wikipedia article (Wikimedia Commons, free licences),
cropped square from the top. Keyed by the leader name exactly as it appears in
israel_election_results.json; a leader with no photo here gets no `photo` and
the UI shows its generic placeholder.
"""
from __future__ import annotations

_DIR = "/static/images/israel_candidates/"

LEADER_PHOTOS = {
    "Benjamin Netanyahu": _DIR + "benjamin_netanyahu.jpg",
    "Naftali Bennett": _DIR + "naftali_bennett.jpg",
    "Aryeh Deri": _DIR + "aryeh_deri.jpg",
    "Benny Gantz": _DIR + "benny_gantz.jpg",
    "Bezalel Smotrich": _DIR + "bezalel_smotrich.jpg",
    "Yitzhak Goldknopf": _DIR + "yitzhak_goldknopf.jpg",
    "Itamar Ben-Gvir": _DIR + "itamar_ben_gvir.jpg",
    "Avigdor Lieberman": _DIR + "avigdor_lieberman.jpg",
    "Mansour Abbas": _DIR + "mansour_abbas.jpg",
    "Yousef Jabareen": _DIR + "yousef_jabareen.jpg",
    "Yair Golan": _DIR + "yair_golan.jpg",
    "Gideon Sa'ar": _DIR + "gideon_sa_ar.jpg",
    "Avi Maoz": _DIR + "avi_maoz.jpg",
    "Gadi Eisenkot": _DIR + "gadi_eisenkot.jpg",
    "Ofer Winter": _DIR + "ofer_winter.jpg",
    "Yoaz Hendel": _DIR + "yoaz_hendel.jpg",
}


def photo_for(leader: str | None) -> str | None:
    """The leader's approved portrait from the portrait manifest (a processed transparent cutout, so the party colour shows behind it) when there is one, else the legacy photo above, else None
    (the UI's placeholder). The manifest wins so a routine rebuild never goes back to the opaque thumbnail."""
    if not leader:
        return None
    from ingestion import portrait_manifest

    return portrait_manifest.canonical_for(leader) or LEADER_PHOTOS.get(leader)
