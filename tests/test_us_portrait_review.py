import numpy as np
import pytest
from PIL import Image

from ingestion.us_portrait_review import nbc_image_url, pixel_hash, translate_portrait
from ingestion.us_studio_portraits import studio_crop_box, head_center_x


def test_centering_uses_head_outline_instead_of_a_turned_faces_eye_midpoint():
    from PIL import ImageDraw
    photo = Image.new('RGBA', (512, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(photo)
    draw.rectangle((208, 30, 288, 155), fill=(110, 80, 60, 255))
    draw.rectangle((110, 155, 370, 255), fill=(30, 40, 70, 255))
    draw.rectangle((335, 35, 350, 90), fill=(150, 150, 160, 255))
    assert head_center_x(photo, (215, 35, 80, 120)) == 248
    moved = translate_portrait(photo, 8)
    assert head_center_x(moved, (223, 35, 80, 120)) == 256
    assert np.array_equal(np.asarray(moved)[:, 8:], np.asarray(photo)[:, :-8])


def test_centering_does_not_invent_head_positions_when_foreground_is_missing():
    assert head_center_x(Image.new('RGBA', (512, 256)), (210, 30, 80, 110)) is None
    assert head_center_x(Image.new('RGBA', (512, 256)), (0, 0, 0, 0)) is None


@pytest.mark.parametrize('shift',[-50,-1,1,50])
def test_centering_moves_original_pixels_without_wrapping_or_resampling(shift):
    values=np.arange(512*256*4,dtype=np.uint8).reshape(256,512,4)
    image=Image.fromarray(values,'RGBA');image.info['icc_profile']=b'existing profile'
    result=translate_portrait(image,shift)
    if shift>0:
        assert np.array_equal(np.asarray(result)[:,shift:],values[:,:-shift])
        assert not np.asarray(result)[:,:shift].any()
    else:
        assert np.array_equal(np.asarray(result)[:,:shift],values[:,-shift:])
        assert not np.asarray(result)[:,shift:].any()
    assert result.info['icc_profile']==b'existing profile'


def test_future_portraits_center_on_eyes_instead_of_asymmetric_shoulders():
    left,top,right,bottom=studio_crop_box((100,100,180,230),(600,800),20,center_x=170)
    assert (left+right)/2==170
    assert top<=20 and bottom>=330


def test_only_real_nbc_feed_host_is_accepted_as_a_provenance_lead():
    assert nbc_image_url('https://media-cldnry.s-nbcnews.com/image/upload/v7/firecracker/headshots/2026/TX_S00_D_J_TALARICO.png')
    for url in ['https://media-cldnry.s-nbcnews.com.evil.example/firecracker/headshots/a.png',
                'https://example.com/firecracker/headshots/a.png',
                'https://media-cldnry.s-nbcnews.com/image/upload/fallback.png',
                '/static/images/candidates/27.png']:
        assert not nbc_image_url(url)


def test_hash_confirmation_includes_size_and_alpha_not_just_color():
    a=Image.new('RGBA',(16,16),(100,80,40,255));b=a.copy();b.putalpha(128)
    assert pixel_hash(a)!=pixel_hash(b)
    assert pixel_hash(a)!=pixel_hash(a.resize((32,8)))
