---
title: Photos, Live Photos and HDR
description: See how stills, Live Photos and videos play together in a memory film.
---

import Video from '@site/src/components/Video';

# Photos, Live Photos and HDR

Photos and videos share one cut. A selected still gets a gentle zoom and pan; a video plays the interval the cut chose. You can remove either or swap it during review.

## Ken Burns, and where the pan lands

A still with people in it moves between the whole picture and a close-up, so you see the full photo at one end and the point of it at the other. A still with nobody in it drifts instead.

- **A film about one person** opens on the whole picture and pushes in on that person, 25 to 35 %. Other faces stay if they still fit; the person always does.
- **A film about several people, or several faces in any other film**, closes on the tightest crop that keeps every face, with some air around each head, up to 50 %. When the faces already span the picture, it pans across them at a 20 % zoom instead, so everyone is on screen at some point.
- **Any other film** zooms in or out (each photo always the same way) toward its one face.
- **A picture with nobody in it** (a landscape, a building, a plate), in any film, mostly pans gently along its long side at a 12 to 15 % zoom: sideways for a wide picture, up or down for a tall one. Now and then it zooms softly instead, by the same small amount.

The face boxes come from Immich. Rendering does not run another face detector.

If you crop, rotate or mirror a photo in Immich's own editor, the film uses that edited version, not the untouched original. An edited HDR photo comes out in SDR: Immich's editor does not carry the gain map over. Selection judges the edited version too, so a crop that cut someone out is read without them. Videos and Live Photos always play from their original: Immich's editor doesn't touch them.

## Portrait shots share the screen

In a landscape film, two or three neighbouring portrait shots of one occasion play side by side, instead of one narrow strip after the other between blurred bands. In a portrait film, landscape shots stack the same way.

<Video title="Two portrait photos of one bridge slide in side by side in a landscape film, hold still, then slide out" src="/demo/examples/two-portraits.mp4" poster="/img/examples/two-portraits.jpg" controls playsInline width="100%" />

Here the film had one photo of the bridge and found the other in the period's unused pictures.

**What counts as one occasion:** the same day, and taken within 10 minutes of each other, within 2 km, or with someone in common. Three go together when they can, since a third of a landscape frame is close to a phone's shape; otherwise it's two. The film stays in the order the pictures were taken, and two takes of the same picture never share a screen.

**How often:** at most one screen in six. A pair lets one more shot into the film and a trio two, picked by the same rules as every other shot, so the film shows more in about the same time.

**Fit with bars** turns it off, since that look asks for the plain frame. There is no grid of four.

### A portrait photo with no neighbour

A portrait photo alone in the film gets a partner too. Once the film is finished, it looks through the period's other photos for one of the same occasion: starred ones first, then the better picture. When several photos could share and only one screen is left, the one that brings a starred photo gets it.

The film never loses a shot to this: its shots, their order and their times are settled by then. The second photo passes the same checks as any shot, and is never blurry, dark, blown out, on its side or a repeat. Blurry is judged on the largest face, so a portrait in front of a blurred background can still join; a photo with no face has to be sharp all over. This only happens between two photos. Videos and Live Photos pair with their neighbours or play alone.

### What you see and hear

Each shot fills its own cell: a photo is cropped around its faces, a video around its centre. A video whose centre crop would cut a face plays alone. Around the cells is a soft wash of the shots' own colours, never black.

The cells fade, slide or drift in while the join plays, hold still, then leave the same way. The photos in them make the same slow move a single photo makes. The place and date captions sit together in the bottom corner, one label for the pair.

You hear one sound: the longest video's.

### How long it stays

Two or three photos stay for the longest one's own time plus a quarter of each other's. With photos of 4 seconds, that's 5 seconds for a pair and 6 for a trio. The extra comes on top of the film's length, and no other shot gets shorter for it.

A video adds nothing: the screen lasts as long as its longest shot, and a shorter video holds its last frame. So two videos only pair when the shorter one runs at least three quarters of the longer, and a video next to a photo at most twice the photo's time.

When the film is cut to the music, a shared screen of photos can move by up to a beat so that it leaves on one, and never stays shorter than one of its photos would alone. With a video in it, it only gets longer, by 0.15 seconds at most.

## Shots that don't fill the frame

Clips keep their whole frame. For a landscape clip in a portrait film, choose **Blurred background** or **Fit with bars** under **Scaling Mode**. Neither crops your subject.

Photos can fill the frame instead. **Crop photos around faces** cuts a portrait's long side in a landscape film (or the reverse) around the faces the move frames, so a person is big on screen. **Crop photos with faces, blur the rest** does that only for photos with faces. Videos keep the blurred background under both, and a photo whose faces can't all fit in the crop keeps it too. The config key is `defaults.scale_mode` (`crop` or `auto`).

To make a video-only film, untick **Include photos** under **Length and pictures**, pass `--no-photos` on the CLI, or set `photos.enabled: false` in YAML.

## Live Photos

A Live Photo enters the cut as one photograph. Nearby Live Photos are stitched into one clip, and that clip plays as motion when it lasts at least 2.5 seconds and really moves. A lone Live Photo plays its own clip by the same rule. Anything shorter plays as its still, with the same zoom and pan as any photo: a 1.2-second clip is half a sentence, while a 2.9-second one carries a moment.

The app verifies selected motion companions before sealing the cut: a malformed video keeps the photograph as a still, while unavailable sources or tools stop the check. When a burst cannot be stitched, the kept picture's own clip gets the same 2.5-second test, and the still otherwise. `runs story` and `runs why` say when a Live Photo was held as its still, and why. A Live Photo you add during review is stitched with its neighbours and decided the same way. If the motion still gives no frame when the film is assembled, the still takes its slot, so the timeline and music don't move.

Album films use the same Live Photo handling as date, people and event films. Add the
photographs to your album; the app reads their linked videos automatically. Those videos support
the photographs and do not appear as separate clips. A companion that Immich reports as missing
leaves a still and a warning; a failed connection stops the run.

Three overlapping Live Photos can become this continuous 4.5-second shot:

<Video title="Three overlapping Live Photos of a hilltop, merged into one shot" poster="/img/live-photo-preview.jpg" src="/demos/live-photos/italian_hilltop/merged.mp4" width={480} controls />

Six Live Photos at a bike race become 8.1 seconds:

<Video title="Six Live Photos at a bike race, merged into one shot" src="/demos/live-photos/bike_race/merged.mp4" width={480} controls />

These examples are the author's own footage, published with permission.

```mermaid
flowchart TD
  A[Selected Live Photo] --> N{Stitched or own clip<br/>at least 2.5 s?}
  N -- No --> D[Animate the still]
  N -- Yes --> B{Useful motion and<br/>playable originals?}
  B -- Yes --> C[Play the clip]
  B -- No --> D
```

Untick **Include Live Photos**, pass `--no-live-photos`, or set `advanced.analysis.include_live_photos: false` to use the stills only. A person-filtered film does not add untagged pictures just to extend a burst.

## HDR, end to end

Plain photos use an SDR H.264 clip during preparation, with hardware encoding when available. Gain-mapped HDR photos keep HDR only when the film uses HDR H.265; an SDR film tone-maps them during preparation. In an HDR film whose videos already decide its transfer (HLG for iPhone footage), every still is prepared in that transfer, so the film plays it without converting each frame. Without a hardware encoder these clips are fast, near-lossless x264 (CRF 12, ultrafast).

Live Photo merges and their final-frame holds are lossless (NVENC's lossless mode on NVIDIA, x264 everywhere else), so the film's own encode is the only lossy step a Live Photo goes through. The film doesn't cut the chosen moment out of the merge into another file: it decodes that stretch of the merge directly, on the GPU when the machine has one. Lossless merges are big: allow tens of megabytes of scratch space per Live Photo while the film renders.

On the Basic tier, Live Photo merges are limited to 1080p. With automatic HDR output, a device with hardware H.264 but no hardware HEVC tone-maps HDR photos and companions to SDR during preparation. An explicit HDR output keeps photo HDR through software HEVC.

Two things still come out too dark: fades between pictures in an HDR film, and HDR photos in a standard one. [What to do about them](../reference/troubleshooting.md#the-film-looks-or-picks-wrong).

Use [hardware encoding](../run/hardware.md) to check what your machine supports. The [media processing reference](../reference/media-processing.md) covers frame verification, audio alignment, supported devices, HDR formats and gain maps.
