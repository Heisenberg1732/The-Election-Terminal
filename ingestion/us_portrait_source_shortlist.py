"""Make a review shortlist from saved source metadata; never publish name hits."""
from collections import defaultdict
import re

from ingestion import us_studio_portraits as u
from ingestion.us_portrait_review import WORK


def main():
    files={}
    for b in u.read(WORK/'remaining_commons_batches.json',[]):
        if b.get('query_version')==3:
            for f in b.get('files',[]):files[f['title']]=f
    for g in u.read(WORK/'state_official_commons.json',[]):
        for f in g.get('files',[]):files[f['title']]=f
    by_token=defaultdict(set)
    for title in files:
        for token in set(u.tokens(title)):by_token[token].add(title)
    people={}
    for asset in u.read(WORK/'inventory.json'):
        if asset['verified_studio']:continue
        for row in asset['rows']:
            key=(row['state'],u.clean_name(row['name']));people.setdefault(key,[]).append(row)
    output=[]
    for (state,name),rows in people.items():
        words=u.tokens(name)
        if len(words)<2:continue
        options=[]
        for title in by_token[words[0]]&by_token[words[-1]]:
            f=files[title];hint=title+' '+f.get('description','')
            if not f.get('url') or not f['url'].split('?')[0].lower().endswith(('.jpg','.jpeg','.png','.webp')):continue
            if f.get('license') not in {'Public domain','CC BY 4.0','CC BY-SA 4.0','CC BY 3.0','CC BY-SA 3.0','CC0'}:continue
            if max(f.get('width') or 0,f.get('height') or 0)<400:continue
            if not re.search(r'portrait|headshot|official photo',hint,re.I):continue
            if re.search(r'\b(rally|conference|testifying|meeting|visit|interview|campaign stop|signature|logo|speaks|march|parade)\b',title,re.I):continue
            options.append(f)
        if options:
            options.sort(key=lambda f:(u.photo_recency(f.get('date')) or (0,0,0),'cropped' not in f['title'].lower(),max(f.get('width') or 0,f.get('height') or 0)),reverse=True)
            output.append({'name':name,'state':state,'rows':rows,'files':options[:3],
                           'status':'identity_style_recency_and_rights_review_required'})
    u.write(WORK/'suitable_source_leads.json',output)
    print({'metadata_files':len(files),'people_with_portrait_leads':len(output)},flush=True)


if __name__=='__main__':main()
