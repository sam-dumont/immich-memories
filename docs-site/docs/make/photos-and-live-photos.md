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

Portrait shots in a landscape film share the screen. Two or three neighbouring portrait shots of the same occasion (the same day, and taken within 10 minutes of each other, within 2 km, or with someone in common) play side by side, each filling its own cell, instead of one narrow strip between two blurred bands. Three go together when they can, since a third of a landscape frame is close to a phone's shape; otherwise it's two. In a portrait film, landscape shots stack the same way. Pairing never moves a shot, so the film stays in the order the pictures were taken. Two takes of the same picture never share the screen: a shot the duplicate check reads as a repeat of its neighbour plays alone.

Shared screens stay an accent: at most one screen in six is a pair or a trio. The time they free goes to more of the period. A pair lets one more shot into the film and a trio two, picked by the same rules as every other shot (in order, one per moment, no near-duplicates), so the film shows more in about the same time.

A portrait photo alone in the film doesn't have to wait for a neighbour. Once the film is finished, it looks through the period's other photos for one of the same occasion to put on that screen: starred ones first, then the better picture. When several photos could share and only one screen is left, the one that brings a starred photo gets it. The film never loses a shot to this, because everything else is settled by then: its shots, their order and their times. The second photo passes the same checks as any shot and is never blurry, dark, blown out or on its side. Blurry is judged on the largest face, so a portrait in front of a blurred background can still join. A photo with no face has to be sharp all over. It never repeats one already in the film, and the limits above hold (one screen in six, faces whole). It only happens between two photos; videos and Live Photos still pair only with their neighbours.

Each shot is cropped to fill its cell: a photo around its faces, a video around its centre. A video whose centre crop would cut a face plays alone instead. The cells sit in a thin frame: around them and between them is a soft colour wash, each side made of its own shot blurred to colour and light, running together between the cells, so they never sit on black. The pair comes and goes with the film's usual joins: the cells fade, slide or drift in out of the wash, or slide in with their picture running the other way, picked per pair, all together. They start slowly while the join plays, speed up once it is over, land softly and hold still for nearly all of their time, then leave the same way reversed. That motion is added around the pair's time rather than taken from it. With [effects](titles-maps-music.md#joins-made-of-the-two-pictures) on, the join brings the pair on instead: its pictures are in place from the first frame to the last, and the pair lasts as long. With two or three photos to look at, they stay in place for the longest one's own time plus a quarter of each other's: with photos of 4 seconds, 5 seconds for a pair and 6 for a trio. That time comes on top of the film's length, a few seconds per shared screen, and no other shot gets shorter for it. A video adds nothing to it. When the film is cut to the music, a shared screen of photos stays up to a beat longer or shorter so that it leaves on one, and never for less than one of its photos would alone. With a video in it, it only gets longer, by 0.15 seconds at most. Each photo in a pair makes the same move a single photo makes, planned for its cell, all together, while the frame around them stays put; a video plays. The place and date captions sit together in the bottom corner, one label for the pair. Past that, the pair stays on screen as long as its longest shot. A shorter video holds its last frame for the rest, so two videos pair only when the shorter one runs at least three quarters of the longer, and a video next to a photo at most twice the photo's time. You hear one sound: the longest video's. A shot with no partner plays alone.

**Fit with bars** turns pairing off, since that look asks for the plain frame. There is no grid of four.

Clips keep their whole frame. For a landscape clip in a portrait film, choose **Blurred background** or **Fit with bars** under **Scaling Mode**. Neither crops your subject.

**Fill the screen around faces** cuts a photo around the people in it, so it fills the screen. A film with [effects](titles-maps-music.md) takes it when you choose no scaling mode; any mode you do choose stays, with or without effects. If filling the screen would lose somebody, or most of what the photo is about, it's shown a bit smaller instead, over a light background of its own colours. No face of somebody who matters in the photo is ever cut. A wall, a sky or a lawn is cheap to lose; a table laid for a party or the other runners in a race aren't. Someone in a helmet or with their back turned counts too, even when Immich found no face there. Finding all that reads each photo once with the picture model; a first film with new photos takes a little longer for that. The result is kept, so later films with the same photo don't pay for it again.

You can also ask for one rule for every photo. **Crop photos around faces** cuts a portrait's long side in a landscape film (or the reverse) around the faces the move frames, so a person is big on screen. **Crop photos with faces, blur the rest** does that only for photos with faces. Videos keep the blurred background under all three, and a photo whose faces can't all fit in the crop keeps it too. The config key is `defaults.scale_mode` (`faces`, `crop` or `auto`).

To make a video-only film, untick **Include photos** under **Length and pictures**, pass `--no-photos` on the CLI, or set `photos.enabled: false` in YAML.

## How long a photo stays

A photo stays 4 seconds, or what you set as `photos.duration`. With [effects on](../get-started/choose-your-setup.md#effects-by-machine), a lively film shows its photos for less time: 3.35 seconds in the liveliest, a concert or a match say. The film keeps its length, so it has room for more shots. Its walls, mosaics and other [groups of pictures](#groups-of-pictures) get their time first, so shorter photos don't cost it one. Your setting is the most a photo gets: a lively film only ever goes below it. A calm or ordinary film keeps it.

How lively a film is, the app reads from its own shots: people posing or an empty view are calm, a crowd or a race is lively. This runs on any processor, on every tier, and the pictures stay on your machine. Shots nobody could read count as ordinary. The app picks the shots of a lively film twice, the second time for the shorter photos, so its selection takes longer.

## Groups of pictures

A film leaves most pictures out. Some of them come back as a group, around a photo the film already has: many pictures on one screen, or a few in quick turns.

- **A wall** is a straight grid of 12, 16 or 20 pictures. On a landscape film, one with upright pictures around a wide photo has 9, 17 or 20. It opens on the film's photo, the view pulls back, and the others settle around it.
- **A mosaic** is three leaning columns, 9 or 12 pictures. On a landscape film it has more columns, 8 to 18 pictures, and covers the whole screen. The columns glide in one after another, then the film's photo comes forward and fills the screen.
- **A cloud**: the film's photo draws back to a print with a white edge, 6 to 8 others come up around it, nearer and further away, and the photo fills the screen again.
- **A carousel** is a row of 5 to 8 large cards, one after another. The last one is the film's photo, which opens to the full screen.
- **Large and small**: the film's photo moves back to the middle, and 3 or 4 small ones land around it.
- **One person through time** is 3 to 7 photos of the same person on days at least a week apart, in the same pose. They stand in the same place on the screen, at the same size, while everything around them changes. The first photo stays for two beats, each of the others for one, the last for two.
- **Faces through time** is up to 60 photos of the same person's face, about eight a second, with the eyes always in the same place on the screen. The last faces stay longer. The last one belongs to a photo of the film, which opens to the whole picture and stands still.
- **Quick stills** are 4 or 5 pictures full screen, about a second each, all of the same shape as the film. The film's photo comes first.
- **An inset run** keeps the film's photo full screen and shows 2 to 4 others over it, one after another. The photo is one without people, so nobody is covered.

A wall or a mosaic lasts about 6.5 to 7.8 seconds, and stands still for 2.5 to 3 of them. The others take 5 to 11, depending on how many pictures they show. Pictures come in on the beat of the music, and so does the photo that comes forward. While the film's photo has the screen to itself it moves as it would in a shot of its own, from the first frame to the last.

The other pictures belong with that photo: they are all from the same outing, all show the same person, or are all from the same town. A mix of unrelated pictures from the same days makes no group, and neither does a person or a town that most of the film shows. They never come from another part of the film: the order stays by date. They pass the same privacy and quality checks as any shot. Pictures of people come first: one without anybody on it, like a parked car or a page of a magazine, only shows when there aren't enough of those, or when you starred it. A group only has the places it can fill, so none is empty. With too few good ones, there is no group. A picture is cut to its place around the faces on it, and one whose faces don't fit is replaced by another. The background is a soft blur of the group's own photo.

A film with enough pictures gets about one group every 35 to 45 seconds, never two of the same kind in a row, and each one leans, moves and lands differently. It works for upright, landscape and square films. On the last two, a wall or a mosaic has wide or upright places, whichever suits its pictures. A square film has no quick stills and no inset run. A film about one event (a special day, or an album of one day or two in a row) gets two groups from about 70 seconds of pictures on (100 when most of its photos are starred), of different kinds, and one of them is a wall or a mosaic. A shorter one from about 50 seconds gets one, or two where they fit. There a group can also take in up to 4 of the film's own photos that follow each other, never one you starred beside its main photo. Its groups show pictures from the whole stretch since the last group, from as many places and times as there are, at most two taken within 20 seconds and three of the same kind of scene. Pictures of somebody who comes back in the film go before pictures of strangers. An event with few different pictures gets one group or none. The film can run up to 8 % longer to make room, and photos around a group may be a little shorter. A Live Photo that plays can be in a group too, and its photo is what the group shows. One in which somebody speaks keeps its own shot, and so does one whose sound couldn't be checked. Videos are never in a group. No picture of the cut is dropped for it. The same film made again has the same groups.

One person through time needs more than the other groups. It is about whoever is on most of the film's shots, if they have a name in Immich and at least 60 other photos in the film's period. It appears once at most, in an upright film, where the last of its photos was taken: just before a month's card, never just after one. It takes the place of another group, and none of its photos appears elsewhere in the film. The app looks for the person's outline on up to 300 photos, the most promising of each week first, and saves what it finds, so another film with the same photos skips that. On a processor alone that is one to two minutes on a recent computer, and longer on a small one. No graphics card and no language model are needed. It does need an outline model of 38 MB, which `immich-memories models fetch` downloads when [effects](../reference/config-reference.md) are on. It isn't in the Docker image. Without it, the log says `No run of one person` and the film has its other groups. Most films have no three photos that match, and then nothing changes either.

Faces through time only appear in two kinds of film about one person, both upright: their life so far (the film starts on or before the birth date Immich has for them), and [a year up to a birthday](memory-types.mdx). There is one run at most, and no one person through time beside it. The faces are spread evenly over the whole time, and carry no date or other text. The app uses photos where the person looks at the camera with open eyes. A hat or a grimace is fine, sunglasses are not. Only the last photo may show them looking down, at a cake for example. The app looks for the eyes on up to 450 photos and saves what it finds, so another film with the same photos skips that. It needs at least 25 clear faces that the film doesn't already show, some in each twelfth of the period. With 30 faces or more it skips an empty twelfth, but never two in a row. The run ends on a photo of the film, near the end of the period. If any of this is missing, the log says `No run of faces` and why, and the film is what it would have been. Immich decides who is on a photo: a wrong name there can put a wrong face in the run, so correct it in Immich. A small face detector comes with the app and needs no graphics card and no language model.

Every tier has them, and any processor that renders films can draw them in full HD. A 4K film made without a graphics chip has only "one person through time" and "faces through time": the photos of the other groups play as ordinary shots, and there are no [themed moments](#themed-moments), unless you set `tier: gpu`. See [what each effect needs](../get-started/choose-your-setup.md#effects-by-machine). They appear in films rendered by the app itself; a [render worker](../better/gpu-render.md) makes the film without them for now. If a group can't be drawn, its photo plays on its own as usual.

Groups are effects, and effects are off by default. To have them, tick **Enabled** under **Effects** in Settings, or set `effects.enabled: true`.

## Themed moments

A film runs by date. With effects on, a film with [groups of pictures](#groups-of-pictures) can also stop now and then at one subject: the beach days of a spring, or the same game played over and over. The film's own shots of it play together where the last of them stands, with a group of other pictures of it from the weeks before. Then the dates go on.

Nobody lists the subjects. The app counts what the captions of your own pictures keep saying, at three separate moments or more (days in a film of months, parts of the day in a film of one day), and takes only pictures it is sure of: a missing one costs less than a wrong one. It searches nothing and asks no model. So a film may have several themed moments, one, or none, and a library without captions (the `basic` tier) has none: the log then says that the film runs by date.

A shot never plays twice. One that shares its screen, or that comes right after a card or a map, stays where it is. A themed moment is at least half a minute from the next one, and its pictures pass the same checks as every group. Its pictures come from several days, so no date is written during it, and a place only when all its shots are from there. The dates come back with the next shot.

To have a film strictly by date, choose **Strictly by date** under **Length and pictures** when you make it, or run `generate --no-themes`. That film is kept beside the usual one. `effects.themes: false` does it for every film, and the other effects stay.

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

Plain photos use an SDR H.264 clip during preparation, with hardware encoding when available. Gain-mapped HDR photos keep HDR only when the film uses HDR H.265. An SDR film shows the standard picture your phone saved in the same file, the one you see on an ordinary screen. In an HDR film whose videos already decide its transfer (HLG for iPhone footage), every still is prepared in that transfer, so the film plays it without converting each frame. Without a hardware encoder these clips are fast, near-lossless x264 (CRF 12, ultrafast).

A crossfade, a photo wall or the ending mixes and darkens pictures. In an HDR film that happens with the values the same film would have in SDR, so the middle of a fade isn't darker than it should be.

Live Photo merges and their final-frame holds are lossless (NVENC's lossless mode on NVIDIA, x264 everywhere else), so the film's own encode is the only lossy step a Live Photo goes through. The film doesn't cut the chosen moment out of the merge into another file: it decodes that stretch of the merge directly, on the GPU when the machine has one. Lossless merges are big: allow tens of megabytes of scratch space per Live Photo while the film renders.

On the Basic tier, Live Photo merges are limited to 1080p. With automatic HDR output, a device with hardware H.264 but no hardware HEVC prepares everything in SDR: HDR photos as their own standard picture, companions tone-mapped. An explicit HDR output keeps photo HDR through software HEVC.

Use [hardware encoding](../run/hardware.md) to check what your machine supports. The [media processing reference](../reference/media-processing.md) covers frame verification, audio alignment, supported devices, HDR formats and gain maps.
