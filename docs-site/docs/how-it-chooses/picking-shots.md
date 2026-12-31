---
title: Picking a shot
---

# Picking a shot

Within a moment, your favourite comes first. A big event is several moments: one shot for every five distinct pictures of it, or one every five minutes, so a month with one real afternoon still makes a film. Without one, the editor looks for motion, recognisable people, good framing and a sharper picture. Near-identical frames compete for one place.

A selected video plays as video, usually up to six seconds. Clips shorter than two seconds are skipped.

The six seconds don't have to be the first six. Once the film's videos are picked, each one is read once for where to cut, and the answer is saved for every later film:

- **The picture.** Small frames of a minute at most show two things for every half second: what moves by itself, with the camera's own movement taken out, and the faces in view. The part that shows the most of both plays: the riders crossing the line, not the empty road before them. Somebody you named in Immich counts double, and a small face counts too. The part never starts or stops in the middle of the biggest movement, and doesn't open halfway through a sentence of somebody in view.
- **The sound.** Where no part shows clearly more than the others, the sound decides: the loudest moment (the cheer when the candles go out, a squeal) with a second and a half of build-up before it. Without one, the stretch with the most talking wins.

A clip with nothing that stands out keeps its opening. So does one that can't be read.

A short film lets a video play longer, up to twelve seconds, when it has content seconds unspent, for as long as something still shows. An empty road doesn't get the extra time. A clip whose action sits at its very end grows backwards from the last frame. When the finished film turns out a little too long and the video has to get shorter, it keeps the best of the part it had: whole sentences, with the loudest moment in them where that fits.

Detected speech can extend the cut to a pause, up to twelve seconds. A run of "speech" longer than twelve seconds (a crowd, a PA, music) is no sentence and never stretches a cut. A pause means a full second of quiet: the breath between two people trading lines doesn't count, so a joke keeps its punchline and the laugh after it.

A Live Photo plays as motion when its clip, stitched with nearby Live Photos or its own, lasts at least 2 seconds, moves and keeps its subject in view. Otherwise its still plays in that slot, and the same happens when its motion won't decode at render time. See [Photos and Live Photos](../make/photos-and-live-photos.md).

A bad file costs a shot, never the film. A video that won't decode at render time leaves the film, which runs that many seconds shorter, and a picture whose preview Immich no longer has is skipped. An Immich that is away for a few minutes is not a bad file: the run [waits for it](../make/automate.md#when-immich-restarts-during-a-film).

A finger over the edge of the lens (a skin-toned, out-of-focus blob touching the border) is a warning, never a drop. The check runs on photos and on videos while the period is prepared. A flagged picture loses to a clean shot of the same moment, a flagged favourite still wins its moment, and a moment with only a flagged picture to show still gets shown. On a video it moves the cut, never the clip: when the picture decides where to cut, of two equally busy stretches the one with fewer flagged seconds plays. When the whole clip is flagged, the cut lands where it would have without the check.

It catches about half of real finger-over-the-lens shots, which is why it ranks rather than drops. It was trained on public pictures only; the maintainer's library was the test set, never the training set. The counts are in [Measure your setup](../better/measured.md#finger-over-the-lens).

Screenshots, documents and unusable frames normally stay out. For a film about objects, give it a curated album and a written subject: a loaf belongs in a film about making bread. A written subject requires a configured text reader; an album without a subject works with the rules reader.

The app tries to keep readable personal documents out: ID cards, boarding passes, bank cards,
letters and forms. It uses Immich's text recognition on every tier, plus descriptions when
available. Those checks can miss a document, especially when Immich has not recognised its text,
so review the cut before sharing. A favourite star does not override this check.
[Document checks and explicit choices](../reference/selection-internals/picking-shots.md#personal-documents)
has the exact rules.

Every shot in the cut carries a one-line reason built from its own facts: who is on it, what it shows or where it was taken, and what made it beat the rest of its moment (a star, a video, the only frame with Kit in it, the sharpest of its run). The review page shows it, and `runs story` prints it for the whole cut.

If the wrong frame won, [swap or add it in the review](./overrule-it.md). The pool explains why each picture was kept or left out; the CLI has the same answer:

```bash
immich-memories runs story
immich-memories runs why ASSET_ID
```

The exact ranking, scoring table, spacing and duplicate thresholds are in the [shot-selection reference](../reference/selection-internals/picking-shots.md).
