"""Build the 39 official NH floterial shapes and all 203 statutory seat counts.

Inputs are archived NH GRANIT layer 9 and RSA 662:5, not inferred boundaries
or seats. Base Census shapes remain unchanged; floterials are a separate layer.
"""
import json
from pathlib import Path
import re

from bs4 import BeautifulSoup
from shapely.geometry import shape,mapping,MultiPolygon
from shapely.geometry.polygon import orient

ROOT=Path(__file__).resolve().parents[1]
AUDIT=ROOT/'output/audits/us_readiness_2026-11-03'
DATA=ROOT/'app/static/data/legislative'
COUNTIES={'Belknap':'BE','Carroll':'CA','Cheshire':'CH','Coos':'CO','Grafton':'GR',
          'Hillsborough':'HI','Merrimack':'ME','Rockingham':'RO','Strafford':'ST','Sullivan':'SU'}


def build():
    soup=BeautifulSoup((AUDIT/'NH_RSA_662_5.html').read_text(encoding='utf-8'),'html.parser')
    seats={}
    for prefix,table in zip(COUNTIES.values(),soup.find_all('table'),strict=True):
        blocks={};current=None
        for row in table.find_all('tr'):
            cells=[c.get_text(' ',strip=True) for c in row.find_all('td')]
            if len(cells)==2:cells.append('')
            if len(cells)!=3:raise ValueError('unexpected statutory table layout')
            if cells[0]:current=int(re.search(r'\d+',cells[0])[0]);blocks[current]=[]
            blocks[current].append(cells)
        for number,rows in blocks.items():
            last=rows[-1]
            value=last[2] if last[2].isdigit() else re.search(r'\b(\d+)$',last[1])[1]
            seats[prefix+str(number)]=int(value)
    if len(seats)!=203 or sum(seats.values())!=400:
        raise ValueError('NH statutory seats do not reconcile to 203 districts / 400 members')
    raw=json.loads((AUDIT/'NH_layer_9.geojson').read_text())
    floats=[]
    for feature in raw['features']:
        code=feature['properties']['FloatHse22'].strip()
        if not code:continue
        if code not in seats:raise ValueError('unrecognized floterial district')
        county=next(k for k,v in COUNTIES.items() if code.startswith(v))
        geometry=shape(feature['geometry'])
        if not geometry.is_valid:geometry=geometry.buffer(0)
        geometry=geometry.simplify(.0001,preserve_topology=True)
        geometry=orient(geometry,sign=-1) if geometry.geom_type=='Polygon' else MultiPolygon([orient(p,sign=-1) for p in geometry.geoms])
        floats.append(dict(type='Feature',id=code,properties=dict(id=code,name=f'State House District {county} {int(code[2:])} (Floterial)',
            floterial=True,seats=seats[code]),geometry=mapping(geometry)))
    base=json.loads((DATA/'33_lower.geojson').read_text())
    base_codes={}
    for feature in base['features']:
        match=re.fullmatch(r'State House District (.+) (\d+)',feature['properties']['name'])
        if not match:raise ValueError('unrecognized base district name')
        base_codes[str(feature['id'])]=COUNTIES[match[1]]+str(int(match[2]))
    if len(floats)!=39 or set(base_codes.values())|{f['id'] for f in floats}!=set(seats):
        raise ValueError('official base/floterial district identities do not reconcile')
    sources=dict(apportionment='https://gc.nh.gov/rsa/html/LXIII/662/662-5.htm',
        geometry='https://nhgeodata.unh.edu/nhgeodata/rest/services/APB/ElectoralDistricts/MapServer/9')
    (DATA/'33_lower_floterial.geojson').write_text(json.dumps(dict(type='FeatureCollection',features=floats,sources=sources),separators=(',',':')),encoding='utf-8')
    result=dict(sources=sources,districts={**{native:seats[code] for native,code in base_codes.items()},**{f['id']:seats[f['id']] for f in floats}},
        base_codes=base_codes,floterial_codes=[f['id'] for f in floats],base_seats=sum(seats[c] for c in base_codes.values()),
        floterial_seats=sum(seats[f['id']] for f in floats),county_codes=COUNTIES)
    (DATA/'33_lower_seats.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(f"NH: {len(base_codes)} base districts / {result['base_seats']} seats; {len(floats)} floterials / {result['floterial_seats']} seats")


if __name__=='__main__':build()
