---
title: Photos, Live Photos and HDR processing
---

import Video from '@site/src/components/Video';

# Photos, Live Photos and HDR processing

Photos compete in the same pool as videos, on every tier. There is no separate photo pipeline: a
still that wins a slot is animated at render time and holds the screen for the seconds the editor
gave it. Every image in range comes back from Immich, Live Photo stills included.

`--no-photos` takes stills out for one run; `photos.enabled` is the lasting switch.

A photo edited in Immich's own editor (crop, rotate, mirror; `isEdited` on the asset) is read as
Immich renders the edit: the previews preparation and selection read ask for `edited=true`, and so
does the download the renderer animates. Its size check is skipped, since the edited render's size
has nothing to do with the original's. A picture whose edit state changed since it was last prepared
gets its preview, pixel facts, heads, caption and face reading again on the next run. An edited HDR
photo plays as SDR, because Immich's edited render carries no gain map. Videos and Live Photo clips
always come from the original: the editor does not touch them. A server older than Immich 2.5 sends
no `isEdited`, and every picture reads as unedited.

## Ken Burns, and where the pan lands

One renderer for every photo. A move on a picture with faces has the whole picture at one end
(zoom 1.0) and its closest frame at the other. Every choice is seeded from the asset ID, so a
re-render moves the same way:

| Film | Closest frame | Direction |
|---|---|---|
| About one person | That person, 25-35 % in; other faces only if they still fit | In |
| About several people, or several faces in any film | The tightest crop holding every face plus half a face of air on each side, 15-50 % in; a 20 % pan across the group when that crop would zoom less than 15 % | In for a film about several people; in or out per photo otherwise |
| Anything else | The lone face, 25-35 % in | In or out, per photo |
| Nobody in the picture, any film | Three times in four, a pan from one end of the long side to the other at 12-15 %, with at most a 3 % zoom drift; otherwise a soft zoom from the whole picture to the centre at 12-15 % | Pan either way; a soft zoom goes in for a film about people, in or out otherwise |

The move is one continuous glide, size and position together. Each still draws one of four easings
(in, out, in-out or linear) from the same seed, blended with linear so no move stalls at either end.
It animates at the film's own frame rate, so a 24 fps film doesn't drop frames out of every pan.

A film is 30 fps. It goes to 60 (or 50) only when more than half of its video seconds are 60 (or
50) fps footage; one fast clip among slower ones doesn't count. Slow motion, recorded at 100 fps or
more and played slowed, counts as 30. A film made only of 24 or 25 fps footage keeps that rate.
Photos follow the film.

The ceiling is 50 % because the photo is prepared at 1.5 times the canvas; closer would upscale it.
The face boxes come from Immich's faces endpoint, one request per still; framing runs no face
detector of its own, and a still whose boxes can't be read moves toward its centre.

A photo move is encoded with the hardware encoder the app has verified (NVIDIA, VAAPI and the
others), or as fast near-lossless x264 in software; the film's own encode does the real
compression. In an HDR film, a still is rendered in the film's transfer. On Basic, a device with
hardware H.264 but no hardware HEVC prepares photos as SDR H.264, from the standard picture inside an HDR photo.
With hardware encoding off, preparation runs in software.

Two or three neighbouring shots of the canvas's other shape (portrait on a landscape canvas,
landscape on a portrait one) from one occasion (the same day, and within 10 minutes, within 2 km
or with a person in common) share the canvas, three before two, never under `scale_mode: fit`.
A frame of 2 % of the short side runs around the cells, and 4 % between two of them. Every cell is filled by
cropping: a photo is rendered at its cell's size with the `crop` look (around its faces) and no
move; a video cell is decoded at its cell's size, scaled past it and cropped about its centre (GPU
scaling included). A shot whose crop would cut one of its Immich faces is not paired, and neither
is a shot the final duplicate review reads as a repeat of its neighbour (preview hash within 6 bits,
or scene print similarity of 0.65 or more), even where the review kept both in the film. At most one
page in six (a shot alone or a shared slot) is a shared slot; when more could form, the ones kept
are spread across the film. Once the film is finished (after its summary, with its holds and length fixed), each lone still of the canvas's other shape may take a partner from the period's other stills (`partner_of` on the shot): taken between the shots either side of it, of one occasion, faces whole, no repeat of any shot of the film, and through the source, favourite, standing and audience checks; starred first, then the sharper and better exposed. With fewer shared screens left than lone stills, the pairs that bring a starred still go first, then film order. A partner changes no other shot's hold; its slot's extra time comes on top of the film (below). It never votes on an automatic orientation. `shared-partners.private.json` counts what was looked at and why the rest stayed out. Selection decides the slots, on the canvas the film will have (turned
the way the cut's pictures fill more of the screen when the orientation is automatic:
[`--orientation`](generation-contract.md)), and the render shows them as decided,
and selection counts each slot's hold and motion. Faces are read only for shots that
have a neighbour they could share with, once per run. When the render still shows the cut a little
longer than counted (a shot turned by hand since, a partner gone), the plain photos and videos around
a Live Photo's certified motion get shorter by one share, never under 2 s, and the Live Photo
keeps its exact interval. If that still doesn't fit, shots are left out, spread over the film and
starred ones last.
The frame and the space around a cell on its way in show the slot's wash: each cell's own picture
enlarged over its part of the frame (its cell, the frame around it and half of each gap), blurred
by 10 % of the frame's long side so no shape is left, only its colours and big light areas, the parts
running into each other only near the gaps. It is made again for every frame. The joins are the
film's own, predicted from the slot's neighbours when it is put together. Every cell moves on the
same frames with the same curve. Each slot comes in one of four ways, picked per slot from the
cut itself (the same cut always gets the same ones, and two slots in a row never share one): the
cells fade in where they stand; slide in across the layout, neighbours from opposite sides (side
by side: top, bottom, top; stacked: left, right, left); drift in the same ways from 5 % of their
own size away while fading in; or slide in while the picture inside runs the other way by up to
7 % of the cell (parallax), settling as they land. The way
in starts slowly under the incoming join, covering under a third of the way while it plays (0.3 to
0.5 s), then speeds up once the join is over and lands eased: 0.6 s more for the moving ones,
0.35 s for a fade. The way out is the same reversed, so two slots in a row both move slowly
through the join between them. The motion sits around the slot's budget, not inside it: the cells
hold still for the budget less at most 0.25 s at each end, and the slot is made longer by the rest
of its motion and joins (between two default fades, 1.7 s for a slide, drift or parallax, 1.2 s for a
fade). With two or three photos to look at, the cells hold still for at least the longest photo's
own time plus a quarter of each other photo's (5 s for two photos of 4 s, 6 s for three): a
shorter slot is made longer. A video adds nothing to it, since past its end it would only freeze. The
beat pass treats a slot of photos as a photo and draws all of it again at its new length, up to a
beat longer or shorter, with its cells in place for at least the longest photo's own time. A slot with
a video in it only grows, by at most the footage past that video's window (0.15 s). Selection doesn't count that extra time
and the render's fit doesn't take it back: it comes on top of the film's length, and the length check
allows for it. The frame and the cells never move: a photo cell makes the move a single
photo makes, planned for its cell's size and shape and made for the slot's whole length, so the
photos of a slot move together; a video cell plays. The slot's place and date captions are one block,
the place above the date in the bottom corner, as far from it as a caption is from the edge. The frame is encoded as an x264 intermediate
(8-bit SDR, 10-bit in the film's transfer for HDR), with the longest video's audio, and the film
joins it like any other shot. The slot's budget is its longest shot's, and it counts once, with
its added motion, against the length budget. Selection counts the cut the same way, with the render's canvas and look: a
slot is one page and its time counts once (its added motion too, rounded up to pages), so the pages and seconds it frees go to further moments
through the ordinary passes, depth fill and duplicate checks. Faces are read only at the render: a
slot they refuse there leaves the cut's holds slightly long, and the render trims them to fit.
A video clip playing alone is never cropped. A landscape clip in a portrait film keeps its whole frame and
[`scale_mode`](config-reference.md) fills the rest: `blur` (default) puts a blurred, zoomed
copy behind the sharp one, `fit` uses black bars. A photo that does not fill the canvas gets the
same bands, unless `scale_mode` is `crop` or `auto`: then the photo fills the frame, cut around its
faces (see [the table](config-reference.md#photos)), and videos keep the blur. Under `faces`,
which a film with effects takes when no `scale_mode` is chosen, photos fill the frame around the people in
them, or around the one thing on a photo without people, wherever that loses neither. Face-aware video cropping is not offered: a moving subject needs per-frame tracking,
not one face position.

## Live Photos

A merge and its short final-frame hold are encoded losslessly: NVENC's lossless mode on an
NVIDIA encoder, x264 at its fastest preset everywhere else. The certified interval is not cut into
a file of its own: the assembly opens the merge, seeks to the first frame of the interval and stops
at its end, on the same hardware or software decoder it picks for any clip. The film's own
encode is the only lossy step. The hold keeps the source cadence and records its encoder beside
the verified frame count.

A selected motion interval keeps its verified frame rate through encoding. When frame rounding
leaves a permitted shortfall, the renderer holds the final frame and checks the encoded duration
before assembly. This applies to software and hardware encoders.

Some MOV probes report a 4-tick sample duration even when successive pictures arrive every
20 ticks. The renderer checks those actual presentation timestamps before allowing one final
frame hold. Immich can also give a clip a length a little past its file. When the picture ends
within that measured interval of the stored length and every frame of the file decodes, the last
one is held. A larger missing tail needs sound that really plays on; without it, the Live Photo
shows its still.

### Original-source admission

Before sealing a cut, the app downloads only the Live Photo clips the cut keeps and checks
that each one plays in full. The check is tied to the source bytes, the video stream, the decoder
and the presentation rules, and a matching check is reused. Rejected candidates are never
downloaded for it.

A Live Photo whose clip fails plays as its still in the same slot; no other picture takes its
place, and the timing is worked out again before the cut is certified.

### Presentation and audio boundaries

The renderer checks both the compressed samples and the decoded frames, then cuts on the MOV
track's verified sample table and edit list. Reference samples count toward completeness but are
never shown. Each joined segment keeps its own video and audio boundaries, and audio keeps its
own clock.

A rounding gap within the allowance holds the last video frame. An audible audio tail is never
replaced with silence to fit, and a larger missing video tail is never invented. The encoded
segment is checked against the certified interval before assembly.

### Bursts become footage

An iPhone records about 3 seconds of video with every photo. Most libraries hold thousands of them,
and a rapid burst is several seconds of continuous footage nobody meant to shoot.

Three photos of an Italian hilltop, fired off in a row, each about 3 seconds and overlapping:

<div style={{display: 'flex', gap: '8px', flexWrap: 'wrap'}}>
  <Video title="Hilltop Live Photo 1 of 3" poster="/img/live-photo-preview.jpg" src="/demos/live-photos/italian_hilltop/source_1.mp4" width={240} controls muted />
  <Video title="Hilltop Live Photo 2 of 3" src="/demos/live-photos/italian_hilltop/source_2.mp4" width={240} controls muted />
  <Video title="Hilltop Live Photo 3 of 3" src="/demos/live-photos/italian_hilltop/source_3.mp4" width={240} controls muted />
</div>

Merged, 4.5 seconds of continuous footage:

<Video title="The three hilltop Live Photos, merged" src="/demos/live-photos/italian_hilltop/merged.mp4" width={240} controls />

A bike race, 6 Live Photos merged into 8.1 seconds:

<Video title="Six Live Photos at a bike race, merged into one shot" src="/demos/live-photos/bike_race/merged.mp4" width={480} controls />

These clips are the project author's own footage, published with permission.

**A Live Photo is a photograph.** Its still competes with the photographs and wins or loses as one.
Whether it plays as motion is a rendering question, asked afterwards, about a picture that has
already won its place. The answer is the same on every tier, model or not:

```mermaid
flowchart TD
  L[Live Photo kept in the cut] --> B{Other Live Photos<br/>within 10 s?}
  B -- no, lone --> O
  B -- yes, a burst --> J{Stitch measured and<br/>at least 2 s?}
  J -- no --> O{Kept picture's own clip<br/>at least 2 s?}
  O -- no --> S
  O -- yes --> R
  J -- yes --> R{Motion residual at least 1.5?}
  R -- no --> S[Plays as a still]
  R -- yes --> F{Clip shows the subject?}
  F -- often missing --> S
  F -- yes --> P{Original clip plays correctly?}
  P -- broken frames or timing --> S
  P -- yes --> M[Plays as motion, up to 6 s]
```

1. **The video half is not footage.** It leaves the video pool: it belongs to a photograph.
2. **Bursts.** Photos within 10 s of each other form a burst. A
   burst collapses to one unit before the editor chooses: the favourite carries it, otherwise the
   frame that shows [its people clearest](selection-internals/picking-shots.md#the-clearest-face), then the
   sharpest, best-exposed one, and the siblings are not separately selectable.
3. **Length.** The clip that would play must last 2 s, whether it is a stitch or one Live Photo's own clip. A lone clip
   runs 1.2 to 3.3 s; a 1.2 s clip is half a sentence, a 2 s one reads as a moment. When a
   burst's joins cannot be measured, or its stitch comes out short (shots a fraction of a second
   apart overlap so much that their stitch can be barely longer than one clip), the kept
   picture's own clip gets the same test. Under the floor, the picture is its still.
4. **Motion.** The residual is the optical flow left once the camera's own movement is removed,
   over 12 frames. At 1.5 or above something happened in every burst we measured; below it the
   answer is a coin flip, and a still always works where a dead clip does not.
5. **The subject.** Where the clip's frames were read and the subject is often out of frame (the
   phone already on its way to the pocket), the picture plays as its still.
6. **The original.** The selected clip must decode with valid frame timing. A damaged or
   truncated clip, or one that fails to download, uses the still for the same slot. If the still
   fails too, the picture leaves the film and the film is that much shorter: one picture never
   costs the whole film.

A clip only ever costs a picture its motion, never its place, favourite or not. A Live Photo that
plays is offered beside the videos, and a true video always plays whatever its residual.

The one setting that decides anything is `include_live_photos` (true); the 2.5 s floor is fixed.
`--include-live-photos` cannot turn the feature on when the config says false: both must
agree. With it off, a Live Photo is used as its still, never dropped.

A shared album can hold a downscaled copy of a Live Photo pointing at the same video. The video
belongs to both copies, so whichever the cut keeps plays it.

On Basic tier, Live Photo merges fit within 1920×1080 in landscape or 1080×1920 in portrait.
If the hardware encodes H.264 but cannot encode HEVC, HDR companions are tone-mapped to SDR
during preparation. Each companion's HLG or PQ transfer determines its color conversion.
Changing the tier or hardware settings rebuilds certified merges under the new policy.

:::note Person-filtered memories
The person tag is the boundary. An untagged Live Photo does not enter a person memory because it was
shot beside a tagged one. A tagged frame can then lack neighbours to render as motion; it stays a
photograph rather than widening the memory to pictures without that person.
:::

### Merging on audio, not timestamps

A clip's video does not start at exactly `shutter_time - 1.5 s`, and tens of milliseconds of drift
on a rapid burst means audible clicks and gaps. So the joins are measured, and only for the bursts
the film keeps: the draft plans every burst from its metadata, then a kept burst's clips are
downloaded once and lined up on their sound. The answer is banked per pair, so the next film over the
same pictures downloads nothing.

1. Extract 48 kHz mono audio from each clip
2. Compute an STFT spectrogram (1024-sample window, 256 hop, one fingerprint every 5 ms)
3. For each pair, correlate the first 20 frames of clip B (about 107 ms) against clip A
4. Cut at the midpoint between consecutive shutters; extend a clip to cover any hole
5. Normalize exposure, fade the audio 30 ms at each join, concatenate

Three photos at t = 0, 0.5 s and 2 s, each clip about 3 s:

| Clip | Plays from | Plays to | Duration |
|------|-----------|----------|----------|
| Photo 1 | -1.5 s | midpoint(0, 0.5) = 0.25 s | ~1.75 s |
| Photo 2 | 0.25 s | midpoint(0.5, 2.0) = 1.25 s | ~1.0 s |
| Photo 3 | 1.25 s | 3.5 s | ~2.25 s |

These times share the first shutter as zero. The span is 5.0 s in total.

Clips that do not overlap stay separate. With no shared content to line up on, nothing is stitched:
the kept picture plays its own clip if it lasts 2.5 s and moves, and its still otherwise. The merge
is lossless (see [Live Photos](#live-photos)), and an HDR burst keeps its 10-bit HLG or PQ
transfer unless Basic hardware needs SDR H.264; the final render decides the rest.

### Devices

Immich normalizes Live Photos and Motion Photos through `livePhotoVideoId`. The one device branch is
Google: a Pixel gets a 1.5 s assumed clip length instead of 3.0 s. A Pixel Motion Photo is 0.7 to
1.3 s with no audio track and does not overlap the next shot, so four rapid Pixel photos stay four
clips. Everything else, Samsung included, takes the Apple path.

## HDR, end to end

The default `output.codec: h264` produces SDR, and each HDR source gets there by its own standard's
rule:

- **An HDR photo** uses the standard picture your phone saved in the same file. No conversion.
- **HLG video** (iPhones, their Dolby Vision included) follows ITU-R BT.2100 for a 100-nit screen.
- **PQ video** (HDR10, HDR10+) is left alone up to about 100 nits, and the highlights roll off as in
  ITU-R BT.2390.

macOS shows the same files almost the same way on an ordinary screen, so a photo and a video of one
moment match in the film. Dolby Vision without an HLG base has not been tested.

To preserve HDR, choose `output.codec: h265` with `output.hdr_mode: auto` or `hdr`. The final
encoding plan decides whether HDR video (HLG or PQ) stays HDR. An HDR photograph can be rebuilt
from its gain map before that output conversion.

**Apple, iPhone 12 and later.** A HEIC carries an 8-bit Display P3 image and a grayscale gain map;
the headroom comes from two MakerNote tags read together, `0x0021` and `0x0030`. The renderer applies
`HDR = SDR x (1 + (headroom - 1) x gain)` and ships 10-bit PQ, BT.2020, which is Apple's own shape
and never darkens a pixel. When the MakerNote does not parse it falls back to `exiftool` if
installed; a photograph whose headroom cannot be read renders at the brightness of its base image.

**Android Ultra HDR.** A JPEG with an MPF gain map and `hdrgm` XMP metadata, rebuilt by the
[format's formula](https://developer.android.com/media/platform/hdr-image-format): the gain multiplies
linear light, with the range, gamma and offsets the file gives, for each colour when it has them.
Display P3 and sRGB pictures both keep their colours. A file whose fields are invalid shows its
standard picture.

`pi-heif` (libheif, decode only) reads HEIC, because FFmpeg only reads a HEIC's thumbnail tiles. In an HDR
film, the words of a title or month card over a picture are drawn at 300 nits, in PQ and HLG alike:
a touch lighter than the film's own white, at 203. Over a picture brighter than about 120 nits the
words get lighter with it, always two and a half times as light, up to 1,000 nits. One card keeps one
value from start to end. In a standard film the words are its white.

`output.hdr_mode` is `auto` (HDR when H.265 is selected and any selected source is HDR), `hdr` or `sdr`.
`auto` with H.264 still produces SDR. HDR output is H.265 only: `hdr` with H.264 or ProRes is refused, never silently flattened. Which encoders take 10-bit is on
[Hardware encoding](../run/hardware.md).
