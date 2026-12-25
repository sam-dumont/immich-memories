"""A real WordNet reader over a synthetic corpus holding only the words these tests use."""

from __future__ import annotations

from pathlib import Path

import pytest

from immich_memories.free_text.lexicon import WordNetLexicon, load_wordnet
from tests.free_text.wordnet_corpus import Sense, write_corpus

# Each word's senses as WordNet 3.0 orders them, first sense first.
VOCABULARY: dict[str, tuple[str | Sense, ...]] = {
    "snowy": (Sense("adj.all", formed=("snow.n.01",)),),
    "snow": ("noun.phenomenon",),
    "day": ("noun.time",),
    "rainy": (Sense("adj.all", formed=("rain.n.01",)),),
    "rain": ("noun.phenomenon",),
    "sunny": (Sense("adj.all", formed=("sunniness.n.01",)),),
    "sunniness": ("noun.attribute",),
    "foggy": (Sense("adj.all", formed=("fog.n.01",)),),
    "fog": ("noun.phenomenon",),
    "weekend": (Sense("noun.time", kind_of="time_period.n.01"),),
    "morning": (Sense("noun.time", kind_of="time_period.n.01"),),
    "walk": ("noun.act",),
    "cat": (Sense("noun.animal", also=("puss",)), "noun.person"),
    "kitten": ("noun.animal",),
    "ride": ("noun.act",),
    "woman": (Sense("noun.person", kind_of="person.n.01"),),
    "dog": ("noun.animal",),
    "car": ("noun.artifact",),
    "bread": ("noun.food",),
    "park": ("noun.location", "noun.artifact"),
    "race": ("noun.event",),
    "party": ("noun.event", Sense("verb.social", formed=("party.n.01", "partier.n.01"))),
    "partier": (Sense("noun.person", kind_of="person.n.01"),),
    "hiking": ("noun.act",),
    "hike": ("noun.act", Sense("verb.motion", formed=("hiker.n.01", "hike.n.01", "hiking.n.01"))),
    "hiker": (Sense("noun.person", kind_of="person.n.01"),),
    "making": ("noun.act",),
    "make": (Sense("verb.creation", formed=("making.n.01", "maker.n.01")),),
    "maker": (Sense("noun.person", kind_of="person.n.01"),),
    "meadow": ("noun.location",),
    "Northvale": ("noun.location",),
    "person": ("noun.person",),
    "human": (Sense("noun.person", kind_of="person.n.01"),),
    "juvenile": (Sense("noun.person", kind_of="person.n.01"),),
    "child": (
        Sense("noun.person", kind_of="juvenile.n.01", also=("kid",)),
        Sense("noun.person", kind_of="person.n.01"),
    ),
    # As WordNet files them: a son is a male offspring, and that is a child.
    "male_offspring": (Sense("noun.person", kind_of="child.n.02"),),
    "female_offspring": (Sense("noun.person", kind_of="child.n.02"),),
    "son": (Sense("noun.person", kind_of="male_offspring.n.01"),),
    "daughter": (Sense("noun.person", kind_of="female_offspring.n.01"),),
    "grandfather": (Sense("noun.person", kind_of="person.n.01", also=("grandpa",)),),
    "grandpa": (Sense("noun.person", kind_of="grandfather.n.01"),),
    "friend": (Sense("noun.person", kind_of="person.n.01"),),
    "spouse": (Sense("noun.person", kind_of="person.n.01", also=("partner",)),),
    "wife": (Sense("noun.person", kind_of="spouse.n.01"),),
    "time_period": ("noun.time",),
    "year": (Sense("noun.time", kind_of="time_period.n.01"),),
    "beach": ("noun.location",),
    # A resort beach in WordNet, and French for a beach: a word captions never write.
    "plage": (Sense("noun.location", kind_of="beach.n.01"),),
    "landscape": ("noun.location",),
    "scenery": ("noun.artifact",),
    "toy": ("noun.artifact",),
    "bucket": ("noun.artifact",),
    "cake": ("noun.food",),
    "calendar_day": (Sense("noun.time", kind_of="time_period.n.01"),),
    "birthday": (Sense("noun.time", kind_of="calendar_day.n.01"),),
    "holiday": ("noun.time",),
    "pool": ("noun.artifact",),
    "home": ("noun.location",),
    "eye": ("noun.body",),
    "closed": ("adj.all",),
    "blurry": ("adj.all",),
    "video": ("noun.artifact",),
    "motorcycle": ("noun.artifact",),
    "swing": ("noun.artifact",),
    "rose": ("noun.plant",),
    "black": ("adj.all",),
    "best": ("adj.all",),
    "live": ("adj.all",),
    "concert": ("noun.event",),
    "sport": ("noun.act",),
    "building": (Sense("noun.artifact", parts=("wall.n.01",)),),
    "house": (Sense("noun.artifact", kind_of="building.n.01", parts=("kitchen.n.01",)),),
    "cottage": (Sense("noun.artifact", kind_of="house.n.01"),),
    "kitchen": ("noun.artifact",),
    "wall": ("noun.artifact",),
    "wheeled_vehicle": (Sense("noun.artifact", parts=("wheel.n.01",)),),
    "bicycle": (Sense("noun.artifact", kind_of="wheeled_vehicle.n.01"),),
    "wheel": ("noun.artifact",),
    "team": (Sense("noun.artifact", parts=("player.n.01",)),),
    "player": (Sense("noun.person", kind_of="person.n.01"),),
    # A head noun before its prepositional phrase, and time words that only say when.
    "harbour": ("noun.location",),
    "lake": ("noun.location",),
    "skyline": ("noun.location",),
    "bridge": ("noun.artifact",),
    "forest": ("noun.location",),
    "lighthouse": ("noun.artifact",),
    "dusk": (Sense("noun.time", kind_of="time_period.n.01"),),
    "autumn": (Sense("noun.time", kind_of="time_period.n.01"),),
    "winter": (Sense("noun.time", kind_of="time_period.n.01"),),
    # What a photo shows beside the head noun: a time of day, a place, a building.
    "night": (Sense("noun.time", kind_of="time_period.n.01"),),
    "hour": ("noun.time", "noun.time"),
    "sunrise": (Sense("noun.time", kind_of="hour.n.02"),),
    "mountain": ("noun.object",),
    "city": ("noun.location",),
    "horse": ("noun.animal",),
    "market": ("noun.act",),
    "flower": ("noun.plant",),
    "sofa": ("noun.artifact",),
    "colour": ("noun.attribute",),
    "trip": ("noun.act",),
    "vacation": ("noun.time",),
    "social_group": ("noun.group",),
    "church": (
        Sense("noun.group", kind_of="social_group.n.01"),
        Sense("noun.artifact", kind_of="building.n.01"),
    ),
    "choir": (Sense("noun.group", kind_of="social_group.n.01"),),
}
# Irregular plurals, as WordNet's noun.exc lists them.
EXCEPTIONS = {"children": "child"}


@pytest.fixture
def lexicon(tmp_path: Path) -> WordNetLexicon:
    corpus = tmp_path / "wordnet" / "wordnet.zip"
    return load_wordnet(corpus, sha256=write_corpus(corpus, VOCABULARY, EXCEPTIONS))
