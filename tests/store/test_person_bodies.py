"""The outline of a person on a photo, kept with what it was read with, on every backend."""

from __future__ import annotations

import sqlalchemy as sa

from immich_memories.db.tables import person_bodies
from immich_memories.photos.body_outlines import Body
from immich_memories.store.person_bodies import Asked, PersonBodies

BODY = Body(0.4, 0.2, 0.6, 0.8, False, b"\x0f\xf0")
PHOTO = Asked("photo", "a face", "picture")


def test_a_body_and_nobody_whole_are_both_known_the_next_time(store):
    small = Asked("photo", "another face", "picture")
    assert PersonBodies(store).keep({PHOTO: BODY, small: None}, "model")

    assert PersonBodies(store).known(["photo"], "model") == {PHOTO: BODY, small: None}


def test_another_model_knows_nothing_and_replaces_the_row(store):
    PersonBodies(store).keep({PHOTO: BODY}, "model")
    assert PersonBodies(store).known(["photo"], "newer") == {}

    PersonBodies(store).keep({PHOTO: None}, "newer")
    assert PersonBodies(store).known(["photo"], "model") == {}
    assert PersonBodies(store).known(["photo"], "newer") == {PHOTO: None}


def test_a_row_that_can_t_be_read_answers_nothing(store):
    PersonBodies(store).keep({PHOTO: BODY}, "model")
    with store.begin() as connection:
        connection.execute(sa.update(person_bodies).values(body='{"left": 1}'))

    assert PersonBodies(store).known(["photo"], "model") == {}


def test_a_store_that_fails_says_so_and_costs_only_the_saving(store):
    with store.begin() as connection:
        person_bodies.drop(connection)

    assert not PersonBodies(store).keep({PHOTO: BODY}, "model")
    assert PersonBodies(store).known(["photo"], "model") == {}
