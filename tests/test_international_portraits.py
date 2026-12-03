"""Reviewed replacements stay consistent across names and legacy references."""
from app.services.portrait_display import resolve, PLACEHOLDER
from ingestion import portrait_tool
from ingestion.international_portraits import require_country_review


def test_campaign_salute_photo_is_not_mistaken_for_a_signature_image():
    from ingestion.portrait_sources import score
    photo={'title':'File:Candidate portrait.jpg','description':'Candidate giving his signature campaign salute',
           'width':1000,'height':1400,'mime':'image/jpeg','license':'CC0'}
    assert score(photo)['acceptable']
    assert not score({**photo,'title':'File:Candidate signature.png','description':'Handwritten signature'})['acceptable']
    assert not score({**photo,'license':'All rights reserved'})['acceptable']


def test_namesake_in_another_country_needs_explicit_identity_review():
    import pytest
    row={'qid':'Q123','expectedCountryItem':'Q792','verifiedCitizenships':['Q30']}
    with pytest.raises(ValueError,match='Country/identity review required'):
        require_country_review(row)
    require_country_review({**row,'verifiedCitizenships':['Q792']})


def test_rejected_pose_and_upgrade_chains_resolve_without_oscillation():
    old='/static/images/old.png';new='/static/images/new.png'
    manifest={'assets':{old:{'status':'approved'}},'people':{'Q1':{'names':['Person'],'canonical':old}},'upgrades':{}}
    review={'replacementQueue':[{'path':old,'decision':'replace'}]}
    result=resolve(manifest,{},review)
    assert result['names']['Person']==PLACEHOLDER
    assert result['upgrades'][old]==PLACEHOLDER
    manifest['upgrades']={old:new,new:'/static/images/final.png'}
    result=resolve(manifest,{},review)
    assert result['names']['Person']==PLACEHOLDER
    assert result['upgrades'][old]==PLACEHOLDER
    final='/static/images/final.png'
    manifest['people']['Q1']['canonical']=final
    manifest['assets'][final]={'status':'approved','sha256':'reviewed'}
    approved={'portraits':[{'qid':'Q1','approvedDerivativeSha256':'reviewed','previousPaths':[old]}]}
    result=resolve(manifest,{},review,approved)
    assert result['names']['Person']==final
    assert result['upgrades'][old]==final
    manifest['people']['Q1']['canonical']=old
    manifest['upgrades']={old:new,new:old}
    assert resolve(manifest,{},review)['names']['Person']==PLACEHOLDER


def test_explicit_official_portrait_can_differ_from_wikidata_p18(monkeypatch):
    info={'title':'File:Reviewed official portrait.jpg','width':2000,'height':2500,
          'mime':'image/jpeg','license':'CC BY 4.0','description':'Official portrait'}
    monkeypatch.setattr(portrait_tool.portrait_sources,'commons_info',lambda titles:{info['title']:info})
    monkeypatch.setattr(portrait_tool.portrait_sources,'shortlist',lambda qid:(_ for _ in ()).throw(AssertionError('Must use the reviewed file')))
    monkeypatch.setattr(portrait_tool.portrait_sources,'download',lambda url:(_ for _ in ()).throw(RuntimeError('reached verified download')))
    import pytest
    with pytest.raises(RuntimeError,match='reached verified download'):
        portrait_tool.publish_person(qid='Q123',names=['Person'],country='TEST',
            evidence='Verified official portrait source caption identifies this person.',
            file_title=info['title'],dry_run=True)
