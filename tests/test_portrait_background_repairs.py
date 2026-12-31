"""Read-only checks for published background repairs and future roster refreshes.

data/portrait_background_publication.json is the record of 29 October 2026 and is not rewritten. Since then cutouts have been re-centred (the manifest holds their current
hashes), builders have downloaded some opaque originals again, and candidate lists have changed, so who is still listed is not checked."""
import hashlib
import json
from pathlib import Path

from PIL import Image

from ingestion import portrait_inventory as inventory
from ingestion import portrait_manifest as manifest
from ingestion import portrait_pipeline as pipeline

ROOT = Path(__file__).resolve().parents[1]
PUBLICATION = json.loads((ROOT / 'data/portrait_background_publication.json').read_text(encoding='utf-8'))


def test_published_repairs_preserve_originals_and_provide_framed_transparent_assets():
    registered = manifest.load()
    assert len(PUBLICATION['assets']) == 19
    for asset in PUBLICATION['assets']:
        original = inventory.local_path(asset['original'])
        replacement = inventory.local_path(asset['replacement'])
        assert original.is_file(), asset['name']
        assert hashlib.sha256(replacement.read_bytes()).hexdigest() == registered['assets'][asset['replacement']]['sha256'], asset['name']
        with Image.open(replacement) as image:
            assert image.mode == 'RGBA' and image.size == (512, 256), asset['name']
            assert pipeline.is_true_cutout(image), asset['name']
            assert pipeline.validate_framing(image) == [], asset['name']
        assert registered['assets'][asset['replacement']]['status'] == 'approved'
        assert registered['upgrades'][asset['original']] == asset['replacement']


def test_roster_refreshes_upgrade_old_portraits_without_changing_results_or_colours():
    upgrades = PUBLICATION['upgrades']
    for old, new in upgrades.items():
        roster = {'candidates': [{'name': 'Regression example', 'photo': old + '?v=1',
                                 'color': '#123456', 'votes': 1234, 'pct': 56.7}], 'totalVotes': 2345}
        manifest.upgrade_refs(roster)
        assert roster == {'candidates': [{'name': 'Regression example', 'photo': new + '?v=1',
                                         'color': '#123456', 'votes': 1234, 'pct': 56.7}], 'totalVotes': 2345}


def test_current_data_and_hardcoded_portraits_no_longer_use_the_old_ones():
    refs = inventory.collect_json_refs() + inventory.collect_js_refs()
    old = set(PUBLICATION['upgrades'])
    assert not [ref for ref in refs if ref['ref'].split('?')[0] in old]
