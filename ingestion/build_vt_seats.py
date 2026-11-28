"""Join Vermont's statutory multi-member seat counts to its existing native map IDs."""
import json
from pathlib import Path
import re
from bs4 import BeautifulSoup
from scripts.us_general_identity import legislative_lookup,key

ROOT=Path(__file__).resolve().parents[1]
AUDIT=ROOT/'output/audits/us_readiness_2026-11-03'
DATA=ROOT/'app/static/data/legislative'


def build():
    house=BeautifulSoup((AUDIT/'VT_house_statute.html').read_text(encoding='utf-8'),'html.parser')
    lookup=legislative_lookup('50','lower');lower={}
    native=None
    for row in house.select('table.SS_DataTable tbody tr'):
        cells=[c.get_text(' ',strip=True) for c in row.find_all('td')]
        if not any(cells):continue
        if len(cells)!=3:raise ValueError('unexpected statutory House table')
        if cells[0]:
            native=lookup.get(key(cells[0]))
            if native is None:raise ValueError(f'unmapped statutory district {cells[0]}')
        if not cells[2]:continue
        if native is None or not cells[2].isdigit():raise ValueError(f'unmapped statutory district {cells[0]}')
        lower[native]=int(cells[2])
    senate=BeautifulSoup((AUDIT/'VT_senate_statute.html').read_text(encoding='utf-8'),'html.parser')
    lookup=legislative_lookup('50','upper');upper={}
    for para in senate.find_all('p'):
        text=para.get_text(' ',strip=True)
        match=re.match(r'^\(\d+\) (.+?) Senatorial District',text)
        if not match:continue
        counts=re.findall(r'\.{2,}\s*(one|two|three)[;.]',text)
        native=lookup.get(key(match[1]))
        if native is None or len(counts)!=1:raise ValueError(f'unmapped Senate district {match[1]}')
        upper[native]={'one':1,'two':2,'three':3}[counts[0]]
    for chamber,counts,total in [('lower',lower,150),('upper',upper,30)]:
        geo=json.loads((DATA/f'50_{chamber}.geojson').read_text())
        if set(counts)!={str(f['id']) for f in geo['features']} or sum(counts.values())!=total:
            raise ValueError(f'VT {chamber} seats/boundaries do not reconcile')
        source='https://legislature.vermont.gov/statutes/section/17/'+('034/01893b' if chamber=='lower' else '033/01881')
        (DATA/f'50_{chamber}_seats.json').write_text(json.dumps(dict(source=source,districts=counts),indent=2),encoding='utf-8')
        print(f'VT {chamber}: {len(counts)} districts / {sum(counts.values())} seats')


if __name__=='__main__':build()
