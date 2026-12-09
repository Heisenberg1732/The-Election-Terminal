"""Portrait framing by head size (owner, 2026-12-09): a figure whose head cannot be found is never reframed; a loose one with a found head is cut down to the head and shoulders."""
from PIL import Image, ImageDraw

from ingestion import portrait_framing as pf
from ingestion import portrait_pipeline as pp


def _figure(height: int = 240) -> Image.Image:
    im = Image.new("RGBA", (512, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((226, 8, 286, 70), fill=(200, 160, 130, 255))          # a head
    d.rectangle((150, 72, 362, height), fill=(30, 40, 90, 255))      # a long torso
    return im


def test_a_head_that_cannot_be_found_is_never_reframed():
    image = _figure()
    geom = pf.geometry(image)
    assert geom is not None and not geom.found_face
    assert pf.reframe(image, geom) is None


def test_a_loose_portrait_with_a_found_head_is_cut_down_and_stays_on_the_canvas():
    image = _figure()
    geom = pf.geometry(image)
    geom.found_face, geom.head_h, geom.share = True, 85, 85 / 232
    out = pf.reframe(image, geom)
    assert out is not None and out.size == pf.CANVAS
    after = pf.geometry(out)
    assert after.top > 0 and after.bottom <= pf.CANVAS[1]
    # the head now takes about HEAD_SHARE of the figure instead of a third
    assert abs(after.head_h / (after.bottom - after.top) - pf.HEAD_SHARE) < 0.08 or after.share > geom.share


def test_pipeline_recipe_names_the_head_based_framing():
    assert pp.RECIPE_VERSION == "portrait-v2"
