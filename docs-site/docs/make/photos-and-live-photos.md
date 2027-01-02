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

With [effects on](titles-maps-music.md#effect-levels), the person in a portrait can move a little against the background. The app reads the depth map your iPhone saved in the original HEIC. If it can't tell what's near and what's far, you get the usual pan or zoom. You get at most one such move every 40 seconds, with starred photos first in line. The photo stays on screen just as long.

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

The cells fade, slide or drift in while the join plays, hold still, then leave the same way. With [effects](titles-maps-music.md#joins-made-of-the-two-pictures) on, the join usually brings the pair on together. The photos in them make the same slow move a single photo makes. The place and date captions sit together in the bottom corner, one label for the pair.

With effects on, one pair of photos per film can get a **split screen**. The first photo has the screen to itself for 2 beats. Its partner slides in over 1 beat, stays for 4 and slides back out over 1. You get the first photo alone for another 2 beats. The app keeps the usual pair if there's too little time or the crop would cut a face or the subject. It skips the slide in square films.

You hear one sound: the longest video's.

### How long it stays

Two or three photos stay for the longest one's own time plus a quarter of each other's. With photos of 4 seconds, that's 5 seconds for a pair and 6 for a trio. The extra comes on top of the film's length, and no other shot gets shorter for it.

A video adds nothing: the screen lasts as long as its longest shot, and a shorter video holds its last frame. So two videos only pair when the shorter one runs at least three quarters of the longer, and a video next to a photo at most twice the photo's time.

When the film is cut to the music, a shared screen of photos can move by up to a beat so that it leaves on one, and never stays shorter than one of its photos would alone. With a video in it, it only gets longer, by 0.15 seconds at most.

## Shots that don't fill the frame

Clips keep their whole frame. For a landscape clip in a portrait film, choose **Blurred background** or **Fit with bars** under **Scaling Mode**. Neither crops your subject.

**Fill the screen around faces** cuts a photo around the people in it, so it fills the screen. A film with [effects](titles-maps-music.md) takes it when you choose no scaling mode; any mode you do choose stays, with or without effects. If filling the screen would lose somebody, or most of what the photo is about, it's shown a bit smaller instead, over a light background of its own colours. No face of somebody who matters in the photo is ever cut. A wall, a sky or a lawn is cheap to lose; a table laid for a party or the other runners in a race aren't. Someone in a helmet or with their back turned counts too, even when Immich found no face there. A hat, a helmet or tall hair stays on, too. A photo without people is cut around the thing in it: a horse, a boat or a cake stays whole, and where that leaves too little of the photo for the screen, it's shown smaller, like the others. A photo of nothing in particular, such as a beach, fills the screen. Finding all that reads each photo once with the picture model; a first film with new photos takes a little longer for that. The result is kept, so later films with the same photo don't pay for it again.

You can also ask for one rule for every photo. **Crop photos around faces** cuts a portrait's long side in a landscape film (or the reverse) around the faces the move frames, so a person is big on screen. **Crop photos with faces, blur the rest** does that only for photos with faces. Videos keep the blurred background under all three, and a photo whose faces can't all fit in the crop keeps it too. The config key is `defaults.scale_mode` (`faces`, `crop` or `auto`).

To make a video-only film, untick **Include photos** under **Length and pictures**, pass `--no-photos` on the CLI, or set `photos.enabled: false` in YAML.

## How long a photo stays

The starting point is 4 seconds per photo, or what you set as `photos.duration`. With [effects on](../get-started/choose-your-setup.md#effects-by-machine), a lively film starts lower, down to 3.35 seconds for a concert or a match. The shots stay the ones the film has without effects. The time this saves goes to its walls, mosaics and other [groups of pictures](#groups-of-pictures).

With effects on, the first photo and the last two can stay a bit longer. If you starred two shots in a row, the photos either side of the second one get a bit more time too. The longest run of 4 or more photos taken close together goes by faster. Say you took most of the day's photos an hour apart. Each gap in that run has to be under 30 minutes. Only photos on their own trade time this way. The film stays the same length.

With effects on, even at `light`, a starred video can break up a run of 5 or more photos. Say you filmed it between photos 3 and 4 and it missed the cut. You can see up to 2.5 seconds of it right there, with its own sound. This happens at most once per run and once a minute. If you asked for a length, the photos in that run give up the time. If they can't, the video stays out.

How lively a film is, the app reads from its own shots: people posing or an empty view are calm, a crowd or a race is lively. This runs on any processor, on every tier, and the pictures stay on your machine. Shots nobody could read count as ordinary. The app picks the shots of a lively film twice, the second time for the shorter photos, so its selection takes longer.

## Groups of pictures

A film leaves most pictures out. Some of them come back as a group, around a photo the film already has: many pictures on one screen, or a few in quick turns.

If you took 5 photos a second apart and the film picked one, the other 4 can count as a burst. The app looks for the same camera make and model, with at most 3 seconds between pictures. It keeps 3 to 5 extra photos per burst, skipping copies, blurry shots and anything the film's privacy checks rule out. In the [report](cli/report.md), `burst` counts those extra photos. A photo that also fits a wall counts once in `usable`.

With [effects on](../get-started/choose-your-setup.md#effects-by-machine), those 4 photos can play full screen in the order you took them, for 0.1 or 0.12 seconds each. Then the film holds on the photo it picked. You get at most one burst every 40 seconds, with starred photos first in line.

If your hand moved a bit, the app crops the edges to line up the background. If the pictures don't match, the camera moved more than 8% of the width or height, or the crop would cut into a face, the whole burst plays with the original crop.

- **A wall** is a straight grid of 12, 16 or 20 pictures. On a landscape film, one with upright pictures around a wide photo has 9, 17 or 20. It opens on the film's photo, the view pulls back, and the others settle around it. Once in a film, a wall can show the face of whoever is on most of its shots, one from every part of the film's time, around a late photo of them. They are alone on each photo, and a face too dark to know beside their others stays out. Where a part of the time has no face, the wall is smaller, or it isn't there.
- **A mosaic** is three leaning columns, 9 or 12 pictures. On a landscape film it has more columns, 8 to 18 pictures, and covers the whole screen. The columns glide in one after another, then the film's photo comes forward and fills the screen.
- **A cloud**: the film's photo draws back to a print with a white edge, 6 to 8 others come up around it, nearer and further away, and the photo fills the screen again.
- **A carousel** is a row of 5 to 8 large cards, one after another. The last one is the film's photo, which opens to the full screen.
- **A stack** turns slowly as 5 to 7 prints land in the middle, one per beat. The extras arrive in the order you took them. The film's photo lands last and fills the screen for 3 beats.
- **Large and small**: the film's photo moves back to the middle, and 3 or 4 small ones land around it.
- **One person through time** is 3 to 7 photos of the same person on days at least a week apart, in the same pose. They stand in the same place on the screen, at the same size, while everything around them changes. The first photo stays for two beats, each of the others for one, the last for two.
- **Faces through time** is up to 60 photos of the same person's face, about eight a second, with the eyes always in the same place on the screen. The last faces stay longer. The last one belongs to a photo of the film, which opens to the whole picture and stands still.
- **Quick stills** are 4 to 6 pictures full screen, about a second each, all of the same shape as the film. The film's photo usually comes first.
- **An inset run** keeps the film's photo full screen and shows 2 to 4 others over it, one after another. The small pictures go above, below or beside the faces, wherever there's room through the whole move.
- **An inset burst** shows 3 to 6 other photos you took at the same moment. One small window slides in over the full-screen photo, clear of the faces. It stays put while the picture changes on each beat, then slides out. The app skips it in square films or if it would cost you another group.

If the film covers at least 14 days, it can show 5 days in quick stills near the middle. The app picks one photo from each of 4 earlier days, starting with days the film missed. You see them in date order, 2 beats each, then the photo the film picked. This happens at most once per film.

You took a photo of your lunch and another of a sign by the road. A trip film, or any film that covers several days, can show 3 to 5 of those close shots in a row, once. They come from at least 2 days and play in order before a photo the film already chose. For these shots the app skips screens, documents and any picture with somebody in it.

Say you took a photo from the same spot on 5 mornings in a month. If the last photo there made the final third of the film, you can see those mornings in order, one photo per day. The app looks for 4 to 6 photos within 2 km of that last one, with the same people tagged in Immich or nobody tagged. It picks one spot, the one with the most days, then the most stars in a tie. A spot that turns up on a third of the days or more is probably home, so it skips it.

For **Large and small** and **An inset run**, a nearby photo of the film with a face in it gets first pick of the large spot. If only the small pictures have faces, the app tries a carousel so each gets a turn in the middle. It keeps the original layout if the carousel would need more time or the pictures don't fit.

A wall or a mosaic lasts about 6.5 to 7.8 seconds, and stands still for 2.5 to 3 of them. The others in this list take 5 to 11, depending on how many pictures they show. Pictures come in on the beat of the music, and so does the photo that comes forward. While the film's photo has the screen to itself it moves as it would in a shot of its own, from the first frame to the last.

The other pictures belong with that photo: they are all from the same outing, all show the same person, or are all from the same town. A picture from another moment also has to look as if it belongs there, at least as much as two shots of the film usually do: statues go with statues, the snowy street with the snowy roofs. A mix of unrelated pictures from the same days makes no group, and neither does a person or a town that most of the film shows. Two pictures that look the same are never both on offer, and a dark one comes last. They never come from another part of the film: the order stays by date. They pass the same privacy and quality checks as any shot. Next to each other they show what the film itself shows: mostly people in a film of your family, mostly the dog in a film of your dog. A kind of picture the film never shows only comes when there aren't enough others, or when you starred it. A group only has the places it can fill, so none is empty. With too few good ones, there is no group. A picture is cut to its place around the faces on it, and one whose faces don't fit is replaced by another. The background is a soft blur of the group's own photo.

A film with enough pictures gets about one group every 35 to 45 seconds, never two of the same kind in a row, and each one leans, moves and lands differently. It works for upright, landscape and square films. On the last two, a wall or a mosaic has wide or upright places, whichever suits its pictures. A square film has no quick stills and no inset run. A film about one event (a special day, or an album of one day or two in a row) gets two groups from about 70 seconds of pictures on (100 when most of its photos are starred), of different kinds, and one of them is a wall or a mosaic. A shorter one from about 50 seconds gets one, or two where they fit. Its groups show pictures from the whole stretch since the last group, from as many moments as there are, each as different from the others as possible. Pictures of somebody who comes back in the film go before pictures of strangers. An event with few different pictures gets one group or none. When the app chose the film's length, the film gets longer to make room: up to 8 %, or up to 16 % where one group needs that in a short film. A film the app sizes never goes past ten minutes this way. With `--duration` or `--short-form` the film stays as long as you asked. A group then gets its time from photos that can be a little shorter, and where that isn't enough there is no group. A Live Photo that plays can be in a group too, and its photo is what the group shows. One in which somebody speaks keeps its own shot, and so does one whose sound couldn't be checked. Only the closing wall can show videos. Each group stands around one shot of the film, and shows other pictures of the same story: the trip, the party, the afternoon that shot was chosen for. The ones you starred come first. A picture that no camera of your household took stays out, unless you starred it. The film keeps every shot it has without effects, in the same order. The same film made again has the same groups.

One person through time needs more than the other groups. It is about whoever is on most of the film's shots, if they have a name in Immich and at least 60 other photos in the film's period. It appears once at most, in an upright film, where the last of its photos was taken: just before a month's card, never just after one. It takes the place of another group, and none of its photos appears elsewhere in the film. The app looks for the person's outline on up to 300 photos, the most promising of each week first, and saves what it finds, so another film with the same photos skips that. On a processor alone that is one to two minutes on a recent computer, and longer on a small one. No graphics card and no language model are needed. It does need an outline model of 38 MB, which `immich-memories models fetch` downloads when [effects](../reference/config-reference.md) are on. It isn't in the Docker image. Without it, the log says `No run of one person` and the film has its other groups. Most films have no three photos that match, and then nothing changes either.

Faces through time only appear in two kinds of film about one person, both upright: their life so far (the film starts on or before the birth date Immich has for them), and [a year up to a birthday](memory-types.mdx). There is one run at most, and no one person through time beside it. The faces are spread evenly over the whole time, and carry no date or other text. The app uses photos where the person looks at the camera with open eyes. A hat or a grimace is fine, sunglasses are not. Only the last photo may show them looking down, at a cake for example. The app looks for the eyes on up to 450 photos and saves what it finds, so another film with the same photos skips that. It needs at least 25 clear faces that the film doesn't already show, some in each twelfth of the period. With 30 faces or more it skips an empty twelfth, but never two in a row. The run ends on a photo of the film, near the end of the period. If any of this is missing, the log says `No run of faces` and why, and the film is what it would have been. Immich decides who is on a photo: a wrong name there can put a wrong face in the run, so correct it in Immich. A small face detector comes with the app and needs no graphics card and no language model.

Every tier has them, and any processor that renders films can draw them in full HD. In 4K one person through time needs Medium. All the other groups need Heavy. See [what each effect needs](../get-started/choose-your-setup.md#effects-by-machine). A [render worker](../better/gpu-render.md#effects) draws them too, and then its graphics chip counts instead of the app's. If a picture can't be read when the film is made, another one takes its place, or the ones left make another kind of group. If a group still can't be drawn, its photo plays on its own as usual, and the last lines of the run say which effect is missing and why.

With effects on and at least 9 shots in the cut, the last shot can pull back to show a wall of pictures from the film. A Live Photo counts once. If the last shot is a video, it keeps playing as the wall comes into view. Videos and moving Live Photos in the other tiles play too, silently. You hear the same soundtrack and the last shot's own sound.

Groups are effects, and effects are off by default. To have them, choose a [level](titles-maps-music.md#effect-levels) under **Effects** in Settings, or set `effects.level: auto`. In full HD you can get a wall or a mosaic even on Light.

## Live Photos

A Live Photo enters the cut as one photograph. Nearby Live Photos are stitched into one clip, and that clip plays as motion when it lasts at least 2 seconds and really moves. A lone Live Photo plays its own clip by the same rule. Anything shorter plays as its still, with the same zoom and pan as any photo: a 1.2-second clip is half a sentence, while a 2-second one can carry a moment.

The app verifies selected motion companions before sealing the cut: a malformed video keeps the photograph as a still, while unavailable sources or tools stop the check. When a burst cannot be stitched, the kept picture's own clip gets the same 2-second test, and the still otherwise. `runs story` and `runs why` say when a Live Photo was held as its still, and why. A Live Photo you add during review is stitched with its neighbours and decided the same way. If the motion still gives no frame when the film is assembled, the still takes its slot, so the timeline and music don't move.

With [effects on](../get-started/choose-your-setup.md#effects-by-machine), a Live Photo can stand still for 1 to 1.4 seconds before it moves. The film holds the first frame of the clip so the framing and colour don't jump when it starts playing. You get the whole clip, sound included. This only happens when nobody speaks and the app chose the film's length. You get at most one per minute, with starred photos first in line.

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
  A[Selected Live Photo] --> N{Stitched or own clip<br/>at least 2 s?}
  N -- No --> D[Animate the still]
  N -- Yes --> B{Useful motion and<br/>playable originals?}
  B -- Yes --> C[Play the clip]
  B -- No --> D
```

Untick **Include Live Photos**, pass `--no-live-photos`, or set `advanced.analysis.include_live_photos: false` to use the stills only. A person-filtered film does not add untagged pictures just to extend a burst.

## HDR, end to end

Plain photos use an SDR H.264 clip during preparation, with hardware encoding when available. Gain-mapped HDR photos keep HDR only when the film uses HDR H.265. An SDR film shows the standard picture your phone saved in the same file, the one you see on an ordinary screen. In an HDR film whose videos already decide its transfer (HLG for iPhone footage), every still is prepared in that transfer, so the film plays it without converting each frame. Without a hardware encoder these clips are fast, near-lossless x264 (CRF 12, ultrafast).

A crossfade, a dip, the way out of a white title, a photo wall or the ending mixes and darkens pictures. In an HDR film that happens with the values the same film would have in SDR, so the middle of a fade isn't darker than it should be.

Live Photo merges and their final-frame holds are lossless (NVENC's lossless mode on NVIDIA, x264 everywhere else), so the film's own encode is the only lossy step a Live Photo goes through. The film doesn't cut the chosen moment out of the merge into another file: it decodes that stretch of the merge directly, on the GPU when the machine has one. Lossless merges are big: allow tens of megabytes of scratch space per Live Photo while the film renders.

On the Basic tier, Live Photo merges are limited to 1080p. With automatic HDR output, a device with hardware H.264 but no hardware HEVC prepares everything in SDR: HDR photos as their own standard picture, companions tone-mapped. An explicit HDR output keeps photo HDR through software HEVC.

Use [hardware encoding](../run/hardware.md) to check what your machine supports. The [media processing reference](../reference/media-processing.md) covers frame verification, audio alignment, supported devices, HDR formats and gain maps.
