"""Visual evidence of a photographed print, without relying on what it says."""

import cv2
import numpy as np
import pytest

from immich_memories.analysis.corpus.written_pages import page_of_writing


def _jpg(image):
    return cv2.imencode(".jpg", image)[1].tobytes()


def test_a_narrow_slip_of_paper_on_a_desk():
    photo = np.full((800, 640, 3), (40, 90, 150), np.uint8)
    photo[50:750, 200:440] = 235
    for y in range(90, 730, 45):
        cv2.putText(photo, "1  two   3", (216, y), 0, 0.7, (20, 20, 20), 2)
    assert page_of_writing(_jpg(photo))


def test_a_printed_grid_on_the_table_is_a_document_even_when_the_panels_are_dark():
    picture = np.full((800, 640, 3), (40, 100, 160), np.uint8)
    picture[180:620, 100:540] = 235
    for y in range(200, 600, 140):
        for x in range(120, 520, 140):
            picture[y : y + 120, x : x + 120] = (30, 65, 160)
    assert page_of_writing(_jpg(picture))


def test_short_notes_scattered_over_an_otherwise_blank_sheet():
    sheet = np.full((480, 880, 3), 218, np.uint8)
    for row in range(3):
        for col in range(5):
            at = (col * 158 + row * 22, 75 + 145 * row - col * 4)
            cv2.putText(sheet, "x + 2", at, cv2.FONT_HERSHEY_SCRIPT_SIMPLEX, 0.9, (50, 36, 10), 2)
    assert page_of_writing(_jpg(sheet))


def _scan(*, border=0, angle=True):
    photo = np.full((800, 960), border, dtype=np.uint8)
    vertices = [[140, 66], [822, 104], [854, 680], [102, 721]]
    if not angle:
        vertices = [[100, 100], [860, 100], [860, 700], [100, 700]]
    cv2.fillConvexPoly(photo, np.array(vertices), 150)
    cv2.circle(photo, (400, 400), 110, 75, -1)
    return _jpg(photo)


def test_an_untrimmed_scan_cannot_open_a_film_or_furnish_its_groups(tmp_path):
    from tests.test_extra_pictures import film, heads, library, shots, usable

    source = library(tmp_path)
    before = film(source)
    spare = next(key for key in usable(before) if not source.assets[key].is_favorite)
    opening = shots(before)[0][0]
    source.assets[opening].is_favorite = False
    heads(source, spare, frame_kind="place_or_scenery")
    heads(source, opening, frame_kind="people_moment", people="small-group")
    previews = {opening: _scan(), spare: _scan()}
    result = film(source, cached_preview=previews.get)
    assert not {spare, opening}.intersection(usable(result))
    assert not {spare, opening}.intersection(key for key, _ in shots(result))
    assert usable(result)


@pytest.mark.parametrize("border,angle", [(28, True), (0, False)])
def test_keep_a_dark_portrait_or_a_framed_print(border, angle):
    from immich_memories.analysis.corpus.written_pages import untrimmed_scan

    assert not untrimmed_scan(_scan(border=border, angle=angle))
