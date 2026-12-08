"""Reviewed official ballot decisions, separate from announced-candidate feeds.

An empty decision list means no ballot admission has been verified here; it is
not a claim that nobody has filed. Editors add a named, election-specific
accepted decision and its authority URL after reading the official decision.
Party registration, fundraising registration and campaign announcements do not
qualify. Keep unconfirmed source records for research, but off results lists.

Exception (owner, 2026-12-07): a parliamentary election's party list marked `showExpectedParties` shows every party expected to field candidates,
with its leader and never the seats it holds now. Presidential and other candidate lists keep the rule above.
"""
import json
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / 'ingestion/ballot_rosters_2027.json'


def load_policy():
    try:
        value = json.loads(DATA.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) and value.get('year') == 2027 and isinstance(value.get('files'), dict) else {'year': 2027, 'files': {}}
    except (OSError, ValueError, TypeError):
        return {'year': 2027, 'files': {}}
