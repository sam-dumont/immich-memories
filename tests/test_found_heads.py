"""Heads Immich has no face for are found from the film's own photos, and the crop keeps them.

The encoder here reads each patch's mean colour: the photos are painted, a head is orange, and
everything after the encoder is the real thing.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from immich_memories.analysis.facts.framing_target import picture_faces
from immich_memories.api.models import AssetFace
from immich_memories.config.loader import Config
from immich_memories.db import open_store
from immich_memories.generate import GenerationParams
from immich_memories.generate_heads import FilmHeads
from immich_memories.generate_photos import render_photo_as_clip
from immich_memories.generate_prepared_sources import _filled_framing
from immich_memories.photos import photo_pipeline
from immich_memories.photos.found_heads import Example, HeadFinder, PatchReading
from immich_memories.processing.screen_fill import FILLED
from immich_memories.triage.encoder import DinoEncoder
from tests.conftest import make_clip

WIDE, HIGH = 960, 640
LEFT, RIGHT = (0.10, 0.30, 0.20, 0.45), (0.80, 0.30, 0.90, 0.45)
MIDDLE = (0.45, 0.30, 0.55, 0.45)


class ColourSession:
    """An encoder whose patch feature is the patch's own colour, and a constant."""

    def __init__(self) -> None:
        self.squares = self.at_once = 0

    def get_inputs(self):
        return [type("Input", (), {"name": "pixels"})()]

    def run(self, _names, feed):
        batch = feed["pixels"]
        self.squares += len(batch)
        self.at_once = max(self.at_once, len(batch))
        tokens = np.zeros((len(batch), 257, 384), np.float32)
        patches = batch.reshape(len(batch), 3, 16, 14, 16, 14).mean(axis=(3, 5))
        tokens[:, 1:, :3] = patches.reshape(len(batch), 3, 256).transpose(0, 2, 1)
        tokens[:, 1:, 3] = 1
        return [tokens]


def _painted(*heads, seed=0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    picture = np.full((HIGH, WIDE, 3), (90, 140, 60), np.uint8)
    picture = np.clip(picture + rng.integers(-20, 20, picture.shape), 0, 255).astype(np.uint8)
    for left, top, right, bottom in heads:
        picture[int(top * HIGH) : int(bottom * HIGH), int(left * WIDE) : int(right * WIDE)] = (
            40,
            120,
            250,
        )
    return picture


def _example(n: int, head, face) -> Example:
    return Example(f"known-{n}", lambda: _painted(head, seed=n), (face,))


def _finder(photos: int, session=None) -> HeadFinder:
    encoder = DinoEncoder(session=session or ColourSession(), key="painted")
    # Never in the same place: how patches fall on a head differs from photo to photo.
    heads = [tuple(side + 0.011 * n for side in MIDDLE) for n in range(photos)]
    return HeadFinder(
        encoder,
        lambda: [_example(n, head, head) for n, head in enumerate(heads)],
    )


def _heads(finder: HeadFinder, *asked) -> tuple | None:
    seen = finder.look(*asked)
    return None if seen is None else seen.heads


def _middle(box) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def test_a_head_without_a_face_is_found_where_it_is_and_about_as_large():
    found = _heads(_finder(6), "a", lambda: _painted(LEFT, RIGHT, seed=50), [RIGHT])

    assert found is not None and len(found) == 1
    box = found[0].box
    assert _middle(box) == pytest.approx(_middle(LEFT), abs=0.03)
    assert 0.4 < (box[2] - box[0]) / (LEFT[2] - LEFT[0]) < 1.6


def test_a_found_head_is_as_large_as_the_face_immich_would_box():
    """A helmet marks more than the face under it, so the film's own photos say how much more."""
    helmet = (0.40, 0.25, 0.60, 0.55)
    face = (0.45, 0.325, 0.55, 0.475)
    encoder = DinoEncoder(session=ColourSession(), key="painted")
    finder = HeadFinder(encoder, lambda: [_example(n, helmet, face) for n in range(6)])

    ((found, _),) = _heads(finder, "a", lambda: _painted((0.1, 0.25, 0.3, 0.55), seed=50), [])

    assert (found[2] - found[0]) == pytest.approx(face[2] - face[0], abs=0.03)


def test_a_head_smaller_than_a_patch_has_the_patch_for_its_place_and_not_for_its_size():
    """Far away, only its patch is known: the crop keeps that, and it weighs as little as it is."""
    patch = 1 / 48, 1 / 32  # as seen from close by
    far = (0.5, 0.5, 0.5 + patch[0], 0.5 + patch[1])

    ((box, area),) = _heads(_finder(6), "a", lambda: _painted(far, seed=53), [])

    assert box == pytest.approx(far, abs=1e-6)
    assert area < patch[0] * patch[1]


def test_a_small_head_across_the_border_of_patches_is_one_head():
    """From afar a quarter of it is in each of four patches, and none of them looks like a head."""
    corner = (12 / 24, 8 / 16)
    small = (corner[0] - 0.02, corner[1] - 0.03, corner[0] + 0.02, corner[1] + 0.03)

    (found,) = _heads(_finder(6), "a", lambda: _painted(small, seed=54), [])

    assert _middle(found.box) == pytest.approx(corner, abs=0.01)


def test_a_large_head_that_falls_into_pieces_from_close_by_is_one_head():
    whole = (0.25, 0.25, 0.50, 0.625)

    def striped() -> np.ndarray:
        picture, plain = _painted(whole, seed=55), _painted(seed=55)
        # Less than half of a patch as seen from afar, most of one as seen from close by.
        for left in range(int(whole[0] * WIDE), int(whole[2] * WIDE), WIDE // 24):
            picture[:, left : left + 16] = plain[:, left : left + 16]
        return picture

    (found,) = _heads(_finder(6), "a", striped, [])

    assert _middle(found.box) == pytest.approx(_middle(whole), abs=0.03)


def test_nothing_is_found_where_nobody_is():
    assert _heads(_finder(6), "a", lambda: _painted(seed=51), []) == ()


def test_two_heads_side_by_side_are_two():
    pair = (400 / WIDE, 200 / HIGH, 560 / WIDE, 280 / HIGH)  # four whole patches by two

    assert len(_heads(_finder(6), "a", lambda: _painted(pair, seed=52), [])) == 2


def test_a_film_with_few_faces_can_not_say():
    assert _heads(_finder(4), "a", lambda: _painted(LEFT), []) is None


def test_each_photo_is_looked_at_once():
    session = ColourSession()
    finder = _finder(6, session)
    _heads(finder, "a", lambda: _painted(LEFT), [])
    looked = session.squares

    _heads(finder, "a", lambda: _painted(LEFT), [LEFT])

    assert session.squares == looked


def test_a_photo_it_learned_from_is_not_read_again():
    session = ColourSession()
    finder = _finder(6, session)
    _heads(finder, "a", lambda: _painted(LEFT), [])
    looked = session.squares

    found = _heads(finder, "known-0", lambda: pytest.fail("read again"), [])

    assert session.squares == looked
    assert [_middle(head.box) for head in found] == [pytest.approx(_middle(MIDDLE), abs=0.03)]


@pytest.mark.parametrize("closer", [1, 2])
@pytest.mark.parametrize("size", [(640, 960), (960, 640), (500, 500), (1800, 600)])
def test_every_patch_of_a_photo_is_read_whatever_its_shape(size, closer):
    features = PatchReading(
        DinoEncoder(session=ColourSession(), key="painted"),
        np.full((size[1], size[0], 3), 120, np.uint8),
        closer,
    ).features

    assert min(features.shape[:2]) == 16 * closer and np.isfinite(features).all()
    assert np.allclose(np.linalg.norm(features, axis=2), 1)


def _read_for(*heads, faces=()) -> int:
    """The squares read for one more photo with these heads."""
    session = ColourSession()
    finder = _finder(6, session)
    _heads(finder, "first", _painted, [])
    before = session.squares
    _heads(finder, "a", lambda: _painted(*heads), faces)
    return session.squares - before


def test_only_a_head_nobody_knew_is_looked_at_again():
    """The squares meet in its middle, where each sees half a head."""
    nobody, known = _read_for(), _read_for(LEFT, faces=[LEFT])

    assert known == nobody
    assert nobody < _read_for(LEFT) <= 2 * nobody


def test_a_photo_is_read_a_few_squares_at_a_time():
    """A small machine has no memory for the two dozen squares of a photo at once."""
    session = ColourSession()

    _heads(_finder(6, session), "a", lambda: _painted(LEFT), [])

    assert session.at_once <= 4 < session.squares


class Library:
    """Photos with the middle face known; the last one has a second head Immich missed."""

    def __init__(self, *, fails=(), bad_previews=None) -> None:
        self.fails = fails
        self.bad_previews = bad_previews or {}

    def get_asset_faces(self, asset_id):
        if asset_id in self.fails:
            raise OSError("gone")
        left, top, right, bottom = RIGHT if asset_id == "photo-9" else MIDDLE
        box = {"x1": left * WIDE, "y1": top * HIGH, "x2": right * WIDE, "y2": bottom * HIGH}
        return [
            AssetFace(
                id="face",
                image_width=WIDE,
                image_height=HIGH,
                **{f"bounding_box_{at}": round(value) for at, value in box.items()},
            )
        ]

    def get_asset_thumbnail(self, asset_id, _size="preview", *, edited=False):
        if (bad := self.bad_previews.get(asset_id)) is not None:
            if isinstance(bad, Exception):
                raise bad
            return bad
        heads = (LEFT, RIGHT) if asset_id == "photo-9" else (MIDDLE,)
        picture = _painted(*heads, seed=int(asset_id[-1]))
        return cv2.imencode(".png", picture)[1].tobytes()

    def download_asset(self, *_args): ...


def _film(tmp_path, monkeypatch, library, *, encoder: bool) -> GenerationParams:
    config = Config()
    config.effects.level = "auto"
    config.cache.directory = str(tmp_path / "cache")
    config.triage.encoder = str(tmp_path / "encoder.onnx")
    if encoder:
        (tmp_path / "encoder.onnx").touch()
        # WHY: the real encoder is an 88 MB download; what it feeds is what is tested here.
        monkeypatch.setattr(
            DinoEncoder, "open", lambda *_a, **_k: DinoEncoder(ColourSession(), "painted")
        )
    # As the run has it, before anything is drawn.
    open_store(config)
    clips = [make_clip(f"photo-{n}") for n in range(2, 10)]
    for clip in clips:
        clip.asset.type = "IMAGE"
    return GenerationParams(
        clips=clips,
        output_path=tmp_path / "film.mp4",
        config=config,
        client=library,
        scale_mode=FILLED,
        output_resolution="1080p",
        output_orientation="portrait",
    )


def _asked(monkeypatch, params, tmp_path):
    seen = []
    # WHY: who the crop is told about is decided before anything is drawn.
    monkeypatch.setattr(photo_pipeline, "render_single_photo", lambda **asked: seen.append(asked))
    render_photo_as_clip(params.clips[-1], params, tmp_path)
    return seen[0]


@pytest.mark.parametrize(("encoder", "heads"), [(True, 2), (False, 1)])
def test_the_crop_is_told_about_the_head_immich_missed(tmp_path, monkeypatch, encoder, heads):
    params = _film(tmp_path, monkeypatch, Library(), encoder=encoder)

    asked = _asked(monkeypatch, params, tmp_path)

    assert asked["scale_mode"] == FILLED and len(asked["asset"].faces) == heads


def test_a_photo_whose_faces_could_not_be_read_is_looked_at_instead(tmp_path, monkeypatch):
    params = _film(tmp_path, monkeypatch, Library(fails={"photo-9"}), encoder=True)

    asked = _asked(monkeypatch, params, tmp_path)

    assert asked["scale_mode"] == FILLED and len(asked["asset"].faces) == 2


@pytest.mark.parametrize("bad", [OSError("gone"), b"", b"not a picture"])
def test_a_preview_that_cannot_be_read_costs_that_photo_alone(tmp_path, monkeypatch, bad):
    params = _film(tmp_path, monkeypatch, Library(bad_previews={"photo-2": bad}), encoder=True)

    asked = _asked(monkeypatch, params, tmp_path)

    assert len(asked["asset"].faces) == 2


def test_a_photo_the_encoder_cannot_read_costs_that_photo_alone(caplog):
    class Picky(ColourSession):
        def run(self, names, feed):
            if not self.squares:
                self.squares = 1
                raise ValueError("this one")
            return super().run(names, feed)

    finder = _finder(photos=9, session=Picky())

    assert len(_heads(finder, "photo", lambda: _painted(LEFT, seed=40), ())) == 1
    assert "1 photo" in caplog.text


def test_a_broken_encoder_costs_the_film_nothing(tmp_path, monkeypatch, caplog):
    params = _film(tmp_path, monkeypatch, Library(), encoder=True)

    def broken(*_args, **_kwargs):
        raise RuntimeError("not the pinned export")

    monkeypatch.setattr(DinoEncoder, "open", broken)

    asked = _asked(monkeypatch, params, tmp_path)

    assert asked["scale_mode"] == FILLED and len(asked["asset"].faces) == 1
    assert "can't be looked for" in caplog.text


def test_a_banked_photo_is_not_reused_once_somebody_else_is_known_on_it(tmp_path, monkeypatch):
    class Request:
        def __init__(self, params):
            self.params, self.clip = params, params.clips[-1]

    without = _filled_framing(Request(_film(tmp_path, monkeypatch, Library(), encoder=False)))
    found = _filled_framing(Request(_film(tmp_path, monkeypatch, Library(), encoder=True)))

    assert len(without["faces"]) == 1 and len(found["faces"]) == 2


def test_a_banked_photo_is_not_reused_once_the_film_goes_through_its_opening(tmp_path, monkeypatch):
    params = _film(tmp_path, monkeypatch, Library(), encoder=False)
    photo = params.clips[-1]
    arch = (0.2, 0.1, 0.8, 0.6)

    def framing(params):
        return _filled_framing(SimpleNamespace(params=params, clip=photo))

    assert framing(replace(params, openings={photo.asset.id: arch})) != framing(params)
    assert framing(replace(params, openings={"another": arch})) == framing(params)
    assert _asked(monkeypatch, params, tmp_path)["opening"] is None
    through = replace(params, openings={photo.asset.id: arch})
    assert _asked(monkeypatch, through, tmp_path)["opening"] == arch


def test_a_copy_of_the_render_s_settings_opens_its_own_finder():
    from copy import deepcopy

    heads = FilmHeads()

    assert deepcopy(heads) is not heads


def _found_on(params, session, monkeypatch, clips=None):
    """Every photo of a film, by a render that starts from nothing but the store."""
    monkeypatch.setattr(DinoEncoder, "open", lambda *_a, **_k: DinoEncoder(session, "painted"))
    heads = FilmHeads()
    return {
        clip.asset.id: len(heads.on(clip.asset, params).faces) for clip in clips or params.clips
    }


def test_the_same_film_again_searches_nothing(tmp_path, monkeypatch):
    params = _film(tmp_path, monkeypatch, Library(), encoder=True)
    first, again = ColourSession(), ColourSession()

    found = _found_on(params, first, monkeypatch)

    assert _found_on(params, again, monkeypatch) == found
    assert found["photo-9"] == 2
    assert first.squares > 0 and again.squares == 0


def _photos_read(session: ColourSession) -> int:
    """How many photos a session read; one with a new head takes a few squares more."""
    one = ColourSession()
    for closer in (1, 2):
        PatchReading(DinoEncoder(one, "painted"), _painted(), closer)
    return session.squares // one.squares


def _with_new_photos(params, count: int) -> None:
    new = [make_clip(f"new-{n}") for n in range(count)]
    for clip in new:
        clip.asset.type = "IMAGE"
    params.clips = [*params.clips, *new]


def test_another_film_learns_from_the_photos_it_has_to_search_anyway(tmp_path, monkeypatch):
    params = _film(tmp_path, monkeypatch, Library(), encoder=True)
    _found_on(params, ColourSession(), monkeypatch)
    _with_new_photos(params, 7)
    session = ColourSession()

    found = _found_on(params, session, monkeypatch)

    assert found["photo-9"] == 2
    assert _photos_read(session) == 7


def test_one_new_photo_is_searched_with_a_few_known_ones_to_learn_from(tmp_path, monkeypatch):
    params = _film(tmp_path, monkeypatch, Library(), encoder=True)
    _found_on(params, ColourSession(), monkeypatch)
    _with_new_photos(params, 1)
    session, again = ColourSession(), ColourSession()

    _found_on(params, session, monkeypatch)
    _found_on(params, again, monkeypatch)

    assert _photos_read(session) == 5
    assert again.squares == 0


@pytest.mark.parametrize("changed", ["encoder", "finder"])
def test_what_another_finder_found_does_not_count(tmp_path, monkeypatch, changed):
    params = _film(tmp_path, monkeypatch, Library(), encoder=True)
    _found_on(params, ColourSession(), monkeypatch)
    session, key = ColourSession(), "another" if changed == "encoder" else "painted"
    if changed == "finder":
        monkeypatch.setattr("immich_memories.photos.found_heads.FINDER", "another")
    monkeypatch.setattr(DinoEncoder, "open", lambda *_a, **_k: DinoEncoder(session, key))

    heads = FilmHeads()
    for clip in params.clips:
        heads.on(clip.asset, params)

    assert _photos_read(session) == len(params.clips)


def test_a_frame_of_a_video_is_searched_and_not_kept(tmp_path, monkeypatch):
    params = _film(tmp_path, monkeypatch, Library(), encoder=True)
    _found_on(params, ColourSession(), monkeypatch)
    video, frame = make_clip("video-1"), tmp_path / "frame.png"
    cv2.imwrite(str(frame), _painted(LEFT, seed=60))

    for _again in range(2):
        session = ColourSession()
        monkeypatch.setattr(
            DinoEncoder, "open", lambda *_a, _s=session, **_k: DinoEncoder(_s, "painted")
        )
        assert len(FilmHeads().on(video.asset, params, frame=frame).faces) == 1
        # Five known photos to learn from, and the frame.
        assert _photos_read(session) == 6


def test_a_photo_changed_in_immich_is_searched_again_and_no_other(tmp_path, monkeypatch):
    params = _film(tmp_path, monkeypatch, Library(), encoder=True)
    _found_on(params, ColourSession(), monkeypatch)
    edited = cv2.imencode(".png", _painted(LEFT, RIGHT, MIDDLE, seed=77))[1].tobytes()
    params.client.bad_previews["photo-9"] = edited
    session = ColourSession()

    found = _found_on(params, session, monkeypatch)

    assert found["photo-9"] == 3
    # The changed one, and five to learn from.
    assert _photos_read(session) == 6


class Statues(Library):
    """The last photo shows nobody: something on the left that isn't a head."""

    def get_asset_faces(self, asset_id):
        return [] if asset_id == "photo-9" else super().get_asset_faces(asset_id)

    def get_asset_thumbnail(self, asset_id, _size="preview", *, edited=False):
        if asset_id != "photo-9":
            return super().get_asset_thumbnail(asset_id)
        picture = _painted(seed=9)
        picture[int(0.3 * HIGH) : int(0.8 * HIGH), int(0.1 * WIDE) : int(0.4 * WIDE)] = (
            250,
            200,
            20,
        )
        return cv2.imencode(".png", picture)[1].tobytes()


def test_a_photo_without_people_comes_with_what_it_was_taken_of(tmp_path, monkeypatch):
    params = _film(tmp_path, monkeypatch, Statues(), encoder=True)

    asked = _asked(monkeypatch, params, tmp_path)

    thing = picture_faces(asked["asset"], ()).thing
    assert thing is not None and thing.outline == pytest.approx((0.1, 0.3, 0.4, 0.8), abs=0.07)


@pytest.mark.parametrize("looked", [False, True], ids=["a group's own", "seen by the film"])
def test_a_picture_of_a_group_is_read_for_its_subject_alone(tmp_path, monkeypatch, looked):
    params = _film(tmp_path, monkeypatch, Statues(), encoder=True)
    asset = params.clips[-1].asset
    if looked:
        params.heads.on(asset, params)

    found = params.heads.with_thing(asset, params)

    assert picture_faces(found, ()).thing is not None


class Told(ColourSession):
    """Writes down every square it is given."""

    def __init__(self) -> None:
        super().__init__()
        self.told: list[bytes] = []

    def run(self, names, feed):
        self.told += [square.tobytes() for square in feed["pixels"]]
        return super().run(names, feed)


def test_a_photo_a_group_asked_about_is_not_read_again_for_the_film(tmp_path, monkeypatch):
    params = _film(tmp_path, monkeypatch, Statues(), encoder=True)
    session = Told()
    monkeypatch.setattr(DinoEncoder, "open", lambda *_a, **_k: DinoEncoder(session, "painted"))
    asset = params.clips[-1].asset

    things = [picture_faces(params.heads.with_thing(asset, params), ()).thing for _ in range(2)]
    seen = params.heads.on(asset, params)

    assert session.told and len(session.told) == len(set(session.told))
    assert things == [picture_faces(seen, ()).thing] * 2


def test_a_photo_a_group_asked_about_is_not_read_for_the_next_film(tmp_path, monkeypatch):
    params = _film(tmp_path, monkeypatch, Statues(), encoder=True)
    asset = params.clips[-1].asset
    first, again = ColourSession(), ColourSession()

    def of(session: ColourSession, ask: str):
        monkeypatch.setattr(DinoEncoder, "open", lambda *_a, **_k: DinoEncoder(session, "painted"))
        params.heads = FilmHeads()
        return picture_faces(getattr(params.heads, ask)(asset, params), ()).thing

    thing = of(first, "with_thing")

    assert thing is not None and of(again, "with_thing") == thing
    assert first.squares > 0 and again.squares == 0
    # Only its subject is known: a film that shows it looks for its heads.
    assert of(again, "on") == thing and again.squares > 0


def test_without_a_model_nobody_can_tell_what_a_photo_is_of(tmp_path, monkeypatch):
    params = _film(tmp_path, monkeypatch, Statues(), encoder=False)
    asset = params.clips[-1].asset

    assert params.heads.with_thing(asset, params) is asset
