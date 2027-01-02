---
title: Picking each shot
sidebar_position: 3
---

# Picking each shot

`generate --include` steers a new cut and goes through the checks on this page. A tick in the web UI's
pool saves an owner revision without scoring or choosing pictures again.

Once a story has its shots, each one has to be a moment and a frame. You shot 30 frames of the
agility run in four minutes: that is one moment, and it gets one frame. The one you starred wins.
Without a star, the one that moves wins (a video, or a Live Photo whose clip moves), then the frame
with more of the people Immich knows, then the frame where the runner you named fills the picture
over the one where they're a speck at the edge, then the sharp one over the blurry one. Only then
does the clock decide.

Every rule here runs on a plain NAS. With a model, the draft is picked exactly this way and the
model then polishes it ([What a model adds](./what-a-model-adds.md)).

## The chain

Five steps, in order: offer moments, rank their frames, check eligibility and standing, check
spacing and repetition, admit and deepen. The gates below run in that order; where a favourite
wins outright and where it still has to clear a gate is marked as it comes up.

<Diagram name="decide-keep-drop" headline="Favourites help pictures stay. Source, sharing and repeated-scene checks still apply." />
## Which frame carries a moment

`rule_representative_rank` (`stories/rule_quality.py`) sorts a moment's frames by these keys, in
order. Each key only breaks the ties of the one before it.

1. **Your favourite.**
2. **A frame an earlier model reading named** for its episode. Empty on a library no model has
   read; on one that has, the no-model draft reads it for free.
3. **It moves**: a video, or a Live Photo whose clip measured at least 1.5 (see below).
4. **It shows somebody Immich knows clearest**, then anybody ([below](#the-clearest-face)).
5. **No pixel warning**: `SOFT (blurry)`, `DARK`, `BLOWN OUT` or `OBSTRUCTED (edge)` lose.
6. **The `people` head saw somebody.**
7. **The middle of the burst** over its first and last frames.
8. **The clock.**

### The clearest face

One measure compares two frames of a moment (`facts/clearest_face.py`). Every face gets a value from
0 to 1, three things multiplied:

- its size: the square root of its length, so two people beat one of them twice as large;
- the room it has: half when the box touches the frame's edge, where it is most likely cut;
- how sharp that face is, not the whole photo, read from the preview at one size for near and far
  faces alike.

The known people's values are added up, so a group photo wins over a larger view of one of them. In a
person film only the people it is about are known. With nobody known in either frame, the best face
decides, and without any face nothing changes. A small face at the edge can't beat a large sharp one of
the same person, nor a large blurred one a sharp one of nearly its size.

Seconds apart, the same face already reads up to a fifth clearer or less clear. So frames within a
factor of 1.2 of the clearest count as equally clear, and then two older questions decide: whether the
named face has a face's width of air around it and is the largest one, and how much of the frame it is.

The store knows where the faces are in photos that name somebody. For people without a name, Immich is
asked, once per photo that is compared.

The same measure decides first which of several near-identical photos is kept, before light and
sharpness: a photo with somebody you named never goes for one without them that is better lit. A
starred photo still comes first. Previews are read only for photos that have another one to be
compared with, and what was measured is kept for the next film.

On a story with more moments than `max(6, 3 × its shots)`, the moments offered to it are also sorted
first: starred ones, then moving ones, then lively ones, and it reaches for a few more moving
moments if the list filled up with stills. Below that size every moment is offered.

**Unrecognised people come later.** A moment with no named, visible person in Immich (unnamed faces, hidden people, or people only the `people` head saw) is not "lively" for that sort, and when
the draft picks a story's moments without a model it takes them after every other moment of the
story: stars, then the rest spread over the story's span, then moments with unrecognised people. So a frame of the crowd
at a race loses its one slot to a frame of the same day with someone you named in it. A moment with
no people at all (a view, a place) is not demoted, and a library that names nobody keeps its order.

## What a frame must pass

Draft picks and replacements pass the same checks. A replacement, including one for a duplicate or
a family seat, gets its own story weight and purpose, then passes standing, audience, spacing and
repetition against the shots it would join, with any new caption or motion facts read first. Only the
depth pass may add a second view inside a moment already shown; a replacement can't. Every candidate
decision is kept with the run, and `runs why` reads it back for one picture.

**Free.** Not already a shot, and not a picture the carrier rules keep as evidence only
(`excluded_carrier_sources`): a document the detector names, a screen the `screen` head flags, a
still at an exact phone-screen size, and, where there is a caption, a caption about a screen, a face
close-up, medical care or a grid of identical items.
The detector was trained on documents, not photographs, so it calls streets and water seen from a
summit, a plane or a drone a map. A map label counts only when the `frame_kind` head isn't all but
certain (0.99) the frame is a place; when it is, the picture is a photograph.
It also calls a child under a sign or a driver behind a race number a logo or a screenshot. When
`frame_kind` is sure (0.90) that it sees people, the picture is a photograph too, unless it is as
long as a phone screen (twice as long as wide, or more): a post or a music player with a face on it
stays out.
The check covers every burst member and motion clip, before standing is scored. New evidence
from preparing a replacement runs through the same check; a refusal leaves its slot open for
another eligible candidate. A refused companion does not mark its clean lead as permanently bad.

**Spaced.** Two shots of the same moment must be at least five minutes apart in capture time.

**Standing.** Does it stand on its own? Objects and empty rooms out, people and animals in. No
model is asked, on any tier: `RuleStructureReader.standing` scores every picture 0, 1 or 2 from its
facts, and `StandingGate` refuses a score under 1.

- A favourite or a picture passed with `generate --include` scores 2. Sharing checks still apply; a score does not clear a hold. Other pictures with an uncleared exposure flag score 0 in a Shareable film.
- 0 for a body part with no face: legs, feet, shoes or hands alone. The frame head calls it a
  body-part close-up, or the caption names a body part or footwear and no animal, and Immich found
  no face on it. A face makes it a person, and a paw is never a body part. This rule sits on top of
  the points table and wasn't fitted with it: the public set's teacher keeps many of these shots.
- 0 when its video frames mostly miss the subject (`frames=subject_often_missing`: fewer than 6 of
  8 sampled frames show a moment), or when the points table below says it carries nothing.
- An album picture scores 2 after the zero rules, with or without a written subject. Otherwise the heads decide: people, an activity, or an outdoor or public place scores 2; nobody,
  no activity and a private interior scores 0; an indoor scene with nobody in it scores 1.

The points table (`facts/standing_facts.py`) comes in two versions, and the caption version in
two fits: one for a library where Immich reads faces, one for a library where it recognised nobody
at all (face recognition off, or only pets and places). Weights were fitted on a public CC BY corpus
against a hosted reader's answers and rounded to half points; nothing in it came from anyone's
library.

| | Heads only (Basic default) | Heads and caption, faces read | Heads and caption, no faces |
|---|---|---|---|
| Refuses at | 3.0 points | 4.5 points | 4.5 points |
| `frame_kind` | empty room 4, accidental frame 4, lone object 3.5, body part 2.5, record 2.5, screen or document 2 | the four "nothing" kinds 2, record or screen 1, scenery -1 | the four "nothing" kinds 2.5, record or screen 1.5, scenery -0.5 |
| People head | two -0.5, small group -1, crowd -1.5 | two -0.5, small group -1, crowd -1.5 | two -0.5, small group or crowd -1 |
| Flags | children -1, document +1, screen +1, `BLOWN OUT` +1.5, `DARK` +1.5, `SOFT` +0.5 | children -0.5, document +1, screen +1, `BLOWN OUT` +1.5, `DARK` +2, `SOFT` +1 | children -0.5, document +1, screen +1, `BLOWN OUT` +2, `DARK` +2, `SOFT` +1 |
| Face | people head saw somebody and Immich found a face -1 (a person at a table stands; an empty room or a blurred frame still does not) | people head saw somebody, Immich found no face +1 | |
| Caption | | nobody alive +1.5; objects +1, screens and devices +1; feet or hands, food, room or furniture, plants, text or signs +0.5 each; goods on display (a shelf, products, a showroom) make the frame a lone object | nobody alive +2; the same words; goods on display +1 |

A `SOFT (blurry)` or `DARK` picture never carries a moment alone: with no cleaner sibling to take
the frame, the moment goes unfunded. A starred one still ships.

`SOFT` is one number over the whole frame, set on the library's lowest tenth, so a sharp portrait before
a blurred background gets it too. A moment left out for that mark alone waits. Once the film is
finished, and only when it runs short of its length by more than 15 %, the waiting moments are looked at
again (`structure/waiting_moments.py`), the stories with no shot first:

- **The largest face decides,** when it is big enough to measure (16 pixels on the 400-pixel tile). It's
  blurred when its edges are under half the library's line and under 4 % of its own contrast.
- **A Live Photo that moves** may come in: the blur is the movement.
- **With no face to ask,** the picture may still carry its moment.

Each one passes every check of a normal shot, and no story goes past what its weight grants. The shots
already in the film stay, with their times. The plan's private record lists what was read under
`softness`.

`OBSTRUCTED (edge)` is rank-only. A patch-level probe over the DINOv2 tokens of the preview
(`public-obstruction-v1`, trained on public pictures and synthetic finger composites) flags a frame
when its largest above-threshold blob touches a border, covers at least 15 % of the frame, is at
least half skin tone and is not a shadow; a blob mostly covered by a face box is a face, not a
finger (`facts/obstruction.py`). The warning only sorts frames at key 7: it is never a refusal,
never part of the standing table, and a moment whose only frame is flagged still ships it. A picture
never measured for it reads as clean. Detection rates are on
[Measure your setup](../../better/measured.md#finger-over-the-lens).

The public `people` head almost never says "none" (0.66 % of the pictures in one real library, against about a third
on a hand-checked sample), so its word is checked first: a picture counts as having people only when
Immich found a face on it or its caption names a person. Anything else is read as `none`. A
person is read from the curated English person-word list the free-text matcher uses (`skier`,
`player`, `lady`, `crowd` and the rest), plus `dad`, `mom`, `bride` and `groom`. The check only runs
over a batch in which at least one picture carries a face box: in a library with face detection off
or never run, every face list is empty, so an empty one proves nothing and the head's word stands.

Two short cuts sit above the table. A frame the head calls a people moment is never refused when it
is sharp, not dark, and Immich found a face on it. A picture whose caption names a person is never
refused when Immich found a face on it, and one that names an animal never is (a stuffed dog or a
statue of one still counts as an object). With heads alone, `activity: animal-nature` also passes this refusal check. The frame head calls a pair of legs in a mirror a people
moment too; with no face in it, it is counted like anything else. A picture of your cat asleep on the
sofa stands; the sofa alone does not. In a library where Immich recognised nobody, an empty face list
says nothing, and the heads and the caption are taken at their word.

The same face rule decides whether a picture "shows life" for the gate: a picture with life in a
major or dominant story with more than two pictures is only ordered, never refused, and a person counts only when Immich supplies a recognised face.
A picture with nobody in it serves its story only when it is starred, or when the story is major,
dominant or minor and holds more than two pictures. Anywhere else it is refused as context
(kept with the run as `context_rejected`). A custom film about
something you wrote (a renovation, the works on a house) drops that rule: its pictures were chosen
for the subject, so a stripped wall or a room under construction can carry its story, as long as it
stands. A custom film of its window alone keeps the rule.

A written subject needs a configured text reader; the rules reader alone refuses one. An album handed over with a written subject (`generate --from-album "Bread" --subject "bread making
along the years"`) goes one step further. The album is a pool picked for that subject, so its
pictures stand on the subject even with a standing score of 0: a loaf on a counter scores 0
like any lone object, and stays. A video whose frames mostly miss its subject is still refused, and
every other gate still runs: sharing and the family-viewing holds, source eligibility, provenance,
look-alikes, duplicates and length. The allocation gives every year the album holds a shot, even a
year whose stories the reader weighed `none`. Each shot that got in this way is kept with the run
as `stood_on_subject`, with its score and why. `--subject` needs `--from-album`.

Once a moment's frames are through the gate, the ones that stand are sorted again: favourite first,
then the higher standing score, then the order above. A still that scores 2 can beat a video that
scores 1.

**New.** The story's next shot must not look like one it already holds: a preview hash within 10
bits, compared inside the same story or the same calendar day, against the shots of its own moment
and the kept shot just before and after it. A video or a moving Live Photo is never a repeat of a
still, and a favourite is never refused for looking like a picture you did not star. A refused frame
comes back when nothing else can fill its slot. No model compares pictures, on any tier.

## Personal documents

The document check runs on every tier. It excludes a photographed ID card, passport, bank card, letter, form or event voucher when its caption or recognised text identifies the personal document. A caption naming the document holds the shot outright, including a family holding boarding passes in an ordinary photo.

Without that caption evidence, it uses Immich's own OCR. The frame head matters: a personal-record field label (date of birth, national number, and their equivalents across a dozen languages and scripts), the document's own title word, a passport's machine-readable zone, a card or IBAN number that passes its own check digit, or a gift voucher naming who it's for, counts on a frame the head calls a document or a record, or hasn't read at all; it does not count on a frame the head already calls something else, like an ordinary scene or a person. A generic ski, bus or day pass is not a document; a boarding pass still is, since it carries the traveller's name. An ordinary scene with a sign or a programme in it stays in.

OCR comes from Immich's own server (2.2 and up). A cheap keyword search runs first, so the full
per-picture read only runs on the few pictures worth it, plus a direct read for any picture the frame
head already calls a document (a keyword search can't find an MRZ line or a card number). On an older
server, or when a read fails, that signal is off for the run and every other check still applies.

A favourite skips the part about screens and documents: a starred concert, sign or poster can play. A personal
document, medical care, a close-up of a face and a grid of identical portraits stay out, starred or not.
For a new cut, a picture asked for with `generate --include` skips this document check whole.
The sharing check still judges it. When it stays out, the run ends with a warning that names the picture and the reason. A saved owner revision can also include a picture from the pool.

## Videos and Live Photos

A video always plays, from 2 seconds long (shorter clips are stubs and never become shots) up to a
6-second hold. When someone is mid-sentence at the cut, the end stretches to the end of what they
say, never more than 12 seconds from the start.

The six seconds don't have to be the first six. Once a film's videos are picked, each one is read
once for where to cut, and the answer is banked for every later film. The picture decides first
(`clips/happening.py`). At most a minute of the clip, around its busiest spot, is read as small
frames, eight a second. Between two frames the shift, zoom and turn of the camera are fitted and
taken out (`clips/own_movement.py`). The bundled detector looks for faces twice a second. If the
outline model is installed, it also looks for people once a second. That catches people moving
with the camera, even when their faces point away.

Each half second gets a score for movement, faces and people in view. Each is measured against
its own peak in the clip. Faces count twice when the clip shows somebody named in Immich.
A second the finger check flagged counts half.

Of two videos of the same moment, the one that shows clearly more can take the other's place.
The comparison uses the peaks across both clips. A favourite, a named person, a picture requested
with `--include` or a cut you set yourself keeps its place. If only the first clip has speech
while a face is in view, it stays. The app can't tell who spoke.

The first read can be expensive on a NAS. On two Celeron J4125 cores, analysing a 12-second
720p test clip took about 53 seconds with the outline model and 2.8 seconds without it.
Those times include decoding. Later films reuse the measurements.

The part with the highest value plays when it's worth 1.25 times what would play otherwise, or when
that one starts or ends inside the clip's biggest movement. What plays otherwise is what the sound
picks: the loudest moment (the cheer when the candles go out, a squeal) with a second and a half of
build-up before it, or the stretch with the most talking, or the opening. Only a minute of sound is
fetched, so a five-minute clip costs about what a one-minute one does.

A short film's spare seconds go to its videos, up to 12 s each, but only while the next half second is
worth at least half of what the part shows.

A clip whose pictures can't be read falls back on its frame index: a predicted frame stores only what
changed since the one before it, so its size says roughly where something moves.

A Live Photo plays as motion on every tier, Basic included, when the clip it would play lasts at
least 2.5 seconds, moves and shows its subject. That clip is a stitch of nearby Live Photos, or its
own clip when it stands alone or the burst can't be stitched. The 2.5 s floor is fixed; anything shorter plays as its still, and no
fallback plays a shorter clip. The motion is measured during the cut, for the Live Photos the cut
kept, and banked per picture so the next cut reads it instead (`store/cut_measurements`). A Live
Photo you add in review is stitched with its neighbours and decided the same way, and `runs story`
says why one played as its still.

Immich reads faces on a Live Photo's still, never on its clip, so a Live Photo's people are its
still's: a person film keeps the Live Photo whose still shows them. The clip is only read for the
exposure check.

The residual is the optical flow left after the camera's own movement is taken out, over 12 frames
at 320x240. A clip only ever costs a Live Photo its motion, never its place: a starred Live Photo
whose clip is mostly pocket lining plays as its still. The burst and stitching rules are on
[Photos, Live Photos and HDR](../../make/photos-and-live-photos.md#live-photos).

A true video whose sampled frames mostly miss its subject scores 0 on standing and is refused,
unless you starred it: a starred video of a wall means something happened there.

### Edited exports and collages

A video with no camera make in its metadata and a file name no phone, camera, action camera or drone
writes is read as a suspected edited export: an app's render with a speedometer burnt in, a clip from
an editor, a download. It's demoted, never refused, on every tier. It ranks below every other picture
of its moment, holds 3.5 s at most, never opens the film, and gives its slot to other footage of the
story when the duplicate review finds some. `runs why` names the pass. A star or `generate --include` clears the suspicion.
A film that promises every year a shot only takes the replacement from the same year. A suspected
export is never a year's only shot: nothing the app reads tells a recorded video game from a clip a
relative sent. Any picture of that year that passes the usual checks takes its place, whatever its
month, day or place in a burst. In On This Day and holiday films that includes a story weighed
`none`, by the rule that [every year gets a shot](./moments-and-stories.md). When no picture passes,
the year is left out: the log, `runs why` and the finished-cut check (`left_out`) say so, and it
doesn't count as a broken promise. A star or `generate --include` keeps the clip.

A made still (no camera exposure) whose preview reads as a collage never opens a film, and leaves the
pool when its day holds pictures of the same people.

## With a model planning the whole film

On the model's own route (`thin_model_layer: false`), the model picks
the moments of each story from a shortlist of their captions, and reads each video's motion line: the
sentence the caption server wrote at ingest from three keyframes. A Live Photo's sentence reaches it
only once its residual measured at least 1.5, and a video whose frames measured under 1.5 has its
sentence withheld unless you starred it. Standing, spacing and the look-alike check are the same
facts as above. Missing motion sentences use plain clip facts; the cut does not contact the
motion-description server. Explicit `prepare` reports missing sentences. Normal film refinement
reuses its rules draft without consuming them, so that pass does not report them as missing.

## Why each shot is there

Every shot in a cut carries a reason, written from its own facts (`analysis/facts/shot_reason.py`): who is
on it, what its caption shows or else where it was taken, and what made it beat the rest of its
moment. That last part is at most two of: a star, you kept it, it moves (a video or a Live Photo),
the only frame with its people, better framing, the sharpest of its run. Better framing means a
face sits farther from the edge or stands out more among the faces in the picture. A reason stays
under 80 characters, never repeats the story's name, and names a place only when the story's name
doesn't already.

It never prints what the pipeline wrote for itself: timestamps, detector heads, framing
percentages, resolutions. The main pick, a refill, a replacement and a shot you required all get
one. `runs story` and the review page show it, and `runs why <asset-id>` shows it for one picture.

## Favourite guarantees


A favourite is the strongest signal you can give, and it costs nothing. What a star guarantees:

- it wins its moment over every other frame, and always stands on its own;
- its story counts as present, so it gets at least a `minor` weight; three favourites make it `major`;
- the duplicate review keeps it over a look-alike you didn't star. Two near-identical favourites
  taken within 2 days of each other are one moment: the best of them stays (a video, then more
  faces, then the sharper, then the earlier) and the other's slot is refilled;
- the model's vote never removes it, and a polish refill picks it first inside its moment;
- a shot nothing vouches for never takes its place: not when the place bound refuses it, not in the
  trim.

What it doesn't guarantee: a place in the film. The gate, the five-minute spacing and the length
still apply.
