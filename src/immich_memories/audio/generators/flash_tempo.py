"""The tempo band Flash may keep for each mood.

ACE Music V1 Flash plans its own tempo. Left alone it wrote 167 bpm for a serene solo piano,
so the planned tempo is held to a band per mood. A band runs from the slowest to the fastest
tempo the app's own caption tables give that mood across their styles (`MOOD_PROFILES` energy
placed in each `StyleProfile.tempo_range`), rounded outward to 5 bpm, so every tempo those tables
give a mood sits inside its band. A tempo inside its band is kept as Flash wrote it; one outside
is moved to the nearest edge (`flash_worker.clamp`, which runs where Flash does and cannot import
this module), and the take is generated at that tempo.

Two styles own their genre's tempo, because a mood's band would put them outside the genre:
drum and bass runs 160-176 whatever the mood, trip hop 65-100.
"""

from __future__ import annotations

# Slowest and fastest bpm per mood. Calm sits at 50-100 and energetic at 90-170 because those are
# the app's own caption tempos for them (a still mood at ambient 50, a driving one at metal 170).
MOOD_TEMPO_BANDS: dict[str, tuple[int, int]] = {
    "calm": (50, 100),
    "peaceful": (50, 105),
    "sad": (50, 105),
    "melancholic": (55, 105),
    "nostalgic": (55, 110),
    "mysterious": (60, 115),
    "tender": (65, 120),
    "romantic": (65, 130),
    "playful": (70, 140),
    "happy": (75, 145),
    "inspiring": (80, 155),
    "uplifting": (80, 160),
    "exciting": (85, 165),
    "energetic": (90, 170),
    "dramatic": (85, 170),
}
STYLE_TEMPO_BANDS: dict[str, tuple[int, int]] = {
    "dnb": (160, 176),
    "triphop": (65, 100),
}
_FALLBACK_BAND = (60, 140)


def tempo_band(mood_key: str, style_key: str = "") -> tuple[int, int]:
    """The bpm band a take of this mood and style may play in."""
    return STYLE_TEMPO_BANDS.get(style_key) or MOOD_TEMPO_BANDS.get(mood_key, _FALLBACK_BAND)
