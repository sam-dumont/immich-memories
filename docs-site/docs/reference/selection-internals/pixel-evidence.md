---
title: Pixel evidence and preparation
sidebar_position: 7
---

# Pixel evidence and preparation

This page lists what preparation reads, which pictures it covers, and when each producer runs.

## Scope and timing

A film acquires cheap facts for its **reach**: the pictures it could select (for a person film,
exactly the pictures Immich recognised that person on, strict per picture), the other stills of
their Live Photo bursts, and every picture of the same five-minute capture run, because the exposure
rule reads the whole run. The rest of the window is read as Immich metadata only, since moments and
episodes are cut from all of it. A cut that selects a picture it never prepared stops rather than ship
it. A picture whose preview Immich no longer has (HTTP 404) is dropped from the cut; the film goes on
without it. Captions and clip checks wait until after
the rules draft, for selected shots and actual candidates. A reader may use the selected shot's
whole episode for context without captioning every neighbour. `immich-memories prepare` reads a
whole scope ahead of time when you ask for it.

In order: resolve the reach, acquire the required pixel facts, build the rules draft, caption and
inspect the selected candidates, then bank the complete evidence.

Admission refuses a few things before anything is read: a video over five minutes
(`advanced.analysis.max_source_video_seconds`, 300 s), the video half of a Live Photo (it plays
inside its still), anything tagged `immich-memories/generated` or listed in this install's upload
receipts (a film this app made isn't footage), and files that look forwarded rather than shot on
your camera ([which ones](#files-without-a-camera)).

Forwarded copies and saved images can come back with `advanced.analysis.forwarded_copies_when_short`, off
by default (`corpus/forwarded_fallback.py`). With it on, a copy may fill a gap in the film's camera
timeline, and only there: an occurrence (a holiday's year, an earlier birthday), else a week, month
or year with no camera picture, taking about as many days as a stretch with camera pictures gets.
A collage, or a copy of a picture the library already holds, stays out, and every later check reads
the copy like any picture. A copy is dated when it was received, so a re-shared old photo can land
in the wrong year; that is why the key is off.

After the heads
run, screenshots and photos of screens go too: a phone-screen pixel size, the `screen` head, or the
document detector, enabled on GPU and Full, calling it a screenshot, a table or a QR code.

The eight heads are small classifiers over one pinned DINOv2 encoder: `location`, `people`,
`children`, `activity`, `venue`, `frame_kind`, `screen` and `uncovered_person`. The two detectors are
`nsfw_marqo` (exposure) and `doc_docling` (documents), enabled on GPU and Full only. Basic keeps
the eight heads, including the screen, frame-kind and uncovered-person checks. Every fact is banked
in the store under its producer's version, so the next cut asks nothing twice.

Preparation follows the resolved product tier (`tier: auto` by default):

| Tier | What reads the pixels | When you get it |
|---|---|---|
| `basic` | previews, pixel facts, face boxes, the eight heads | no usable local GPU or GPU inference service |
| `gpu` | Basic facts, Marqo and Docling, plus missing captions and clip evidence for selected shots and candidates; Laya reads their captions | GPU inference without a configured prose LLM |
| `full` | the same pixel producers as GPU; a prose LLM reads annotation text to refine selection | GPU inference and a configured prose LLM |

Basic needs `immich-memories models fetch` once. A configured LLM alone does not change selection
from Basic, but can still write titles and music mood. GPU and Full enable captions by default;
Basic can use a vision-capable LLM only with explicit caption-provider opt-in. Captions are an add-on:
[Add captions](../../better/captions.md).


## Files without a camera

A photo or video with no camera make or model in its metadata reads as forwarded, and is refused, when
either is true (`corpus/quality.py`):

- its short side is under 1080 px;
- it is a JPEG named by a bare UUID, at most 2048 px on its long side: what a chat app's HD export looks
  like.

Everything else without a camera is admitted and goes through the same checks as a camera picture. That
keeps the full-size photos other people send, and it lets a large saved poster or meme in too when no
later check names it a screen or a document. A file whose size Immich doesn't report is admitted.

The file names in `advanced.analysis.exclude_filename_patterns` (WhatsApp's `IMG-…-WA…`, screenshots,
doorbells) are refused at any size, camera or not. A star, a date before 2008 or
`generate --accept-any-provenance` lifts both refusals.

`advanced.analysis.exclude_stills_without_camera_exif` has no part in this: only the special-day scan
reads it.

[All selection internals](./overview.md).
