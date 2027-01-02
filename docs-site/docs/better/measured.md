---
title: Measure your setup
---

# Measure your setup

Find the slow stage before adding a service: downloads, picture preparation, captions,
selection, rendering and music all cost differently. A faster picture model does not
guarantee a faster film.

Every number below is a single timed run on the hardware named next to it, not a statistical
benchmark. Library size, cache state and shared load all move these numbers. Treat them as
a range to expect, not a speed ranking between machines.

Each section names the release it measured. A section that names none was measured on the
development builds that became 1.0.0-rc.1. Rendering got faster in 1.0.0, mostly on a GPU:
[the GPU render path](#gpu-render-path) has the before and after numbers, so the older render
times below are an upper bound.

## Cold start time by hardware and tier {#cold-start-time-by-hardware-and-tier}

A first film, from an empty cache, requesting a 60-second month from a library of 700 to 2,000
pictures, default quality, 1080p SDR:

| Hardware | Tier | Cold time | Music |
| --- | --- | ---: | --- |
| Synology NAS, Celeron J4125 | Basic | 17 to 25 min | Bundled |
| Same NAS, with a Kubernetes GPU service | GPU | 17 min | Generated (ACE-Step service) |
| Kubernetes, NVIDIA T1000 8 GB | GPU | 9 to 13 min | Generated (ACE-Step service) |
| M2 Pro, 16 GB | Basic | 5 min | Generated (local ACE-Step) |
| M2 Pro, 16 GB | Full | 10 min | Generated (local ACE-Step) |
| M5 Max, 128 GB | Full | 3.5 to 4 min | Generated (local ACE-Step) |

A from-scratch Docker install on the same NAS, model download included, takes about 29 minutes
end to end on top of the cold time above. Captions and a text reader add the GPU/Full download
and preparation time once, on the first run; later runs reuse what they already prepared.

## Bounded candidate runs

The v1.0.0-rc.8 candidate made an album film and a month film on five platforms against Immich
3.3.0. The month contains 248 inputs and produces about one minute of 1080p video with bundled
music. These are command wall times, including selection and rendering:

| Hardware | Tier | Month time | Cache state |
|---|---|---:|---|
| M5 Max, 128 GB | Basic | 48 s | Warm |
| M2 Pro, 16 GB | Basic | 1 min 6 s | Warm |
| Xeon E3-1240 v6, 4 GiB app | Basic | 5 min 56 s | 39 inputs reused, 209 new; includes a 15-second network interruption |
| DS423+, J4125, 4 GiB app | Basic | 15 min 43 s | 39 inputs reused, 209 new |
| T1000 8 GB, shared GPU | GPU | 7 min 48 s | Album facts reused; captions and family checks included |

Package/image acquisition and model download are outside these times. The Macs used warm upgrades;
the containers used fresh app volumes with unpublished candidate artifacts. Shared load differs,
and GPU preparation does more work than Basic. See [tested deployments](../run/tested-deployments.md)
for the install routes and evidence.

## What effects add to a film {#effect-times}

Faces through time took 126.93 seconds to render on a small NAS. The plain film took 79.70
seconds. Both play for 34.2 seconds, so the faces cost **47.23 seconds**. On a Mac the same
effect added **5.97 seconds**. Both machines drew the film on the processor alone.

These are extra seconds you wait for one effect in a film, compared with plain shots of the
same total length. The 1.3.0 development build rendered 1080p SDR in software (H.264).
The Celeron J4125 NAS had two cores and 4 GiB available. The M5 Max had 18 cores.

| Effect | Film length (s) | J4125 extra (s) | M5 Max extra (s) | Full HD | 4K |
|---|---:|---:|---:|---|---|
| Whip | 24 | 2.42 | -0.08 | Light | Light |
| Crossing | 24 | 3.76 | 0.42 | Light | Light |
| Colour | 24 | 3.87 | 0.46 | Light | Light |
| Punch | 24 | 5.41 | 0.22 | Light | Light |
| Inset | 24 | 7.63 | 0.84 | Light | Light |
| Carry on | 24 | 12.49 | 0.47 | Medium | Medium |
| Opening | 24 | 33.94 | 2.24 | Medium | Heavy |
| One person through time | 29.4 | 12.68 | 2.48 | Medium | Medium |
| Large and small | 31.8 | 18.17 | 2.98 | Light | Heavy |
| Mosaic | 31.8 | 19.70 | 2.68 | Light | Heavy |
| Quick stills | 30.6 | 24.86 | 2.52 | Light | Heavy |
| Wall | 30.6 | 25.84 | 3.38 | Light | Heavy |
| Cloud | 33 | 29.36 | 3.81 | Light | Heavy |
| Faces through time | 34.2 | 47.23 | 5.97 | Medium | Heavy |
| Inset run | 32.4 | 47.72 | 3.73 | Medium | Heavy |
| Carousel | 35.4 | 49.48 | 5.02 | Medium | Heavy |
| Speed ramp | 24 | 28.19 | 2.75 | Light | Heavy |
| Map from above | 39 | 13.27 | 3.41 | Light | Light |
| Tilted map | 39 | 17.97 | 5.72 | Heavy | Heavy |
| Stack | | not measured | not measured | Medium | Heavy |
| Burst | | not measured | not measured | Light | Heavy |
| Inset burst | | not measured | not measured | Medium | Heavy |
| Split screen | | not measured | not measured | Light | Heavy |
| Live Photo hold | | not measured | not measured | Light | Heavy |
| Parallax | | not measured | not measured | Light | Heavy |
| Chain of sounds | | not measured | not measured | Light | Heavy |

The level goes by the full time one effect adds on the NAS. At 1080p, up to 30 seconds
is Light and anything over that is Medium. In 4K anything over 15 seconds is Heavy.
Faces through time, one person through time and carry on start at Medium because the
search can take hundreds of photos. A tilted map always needs Heavy and a working GPU.

The unmeasured rows use provisional estimates. A stack counts as a carousel, a burst
as quick stills, an inset burst as an inset run and a split screen as large and small.
Parallax, a Live Photo hold and a chain of sounds each count as a speed ramp.

Take a wall of nine photos, one already in the cut. That's eight extra photos.
At the reference cost of 25.84 seconds for a wall, that works out to 3.23 seconds per
extra photo. A speed ramp costs 28.19 seconds and adds no new clip.

Each measured effect ran once. Carry on and opening are benchmark samples only. The app leaves
both out of films. Each sample starts with four stills and four moving shots, all synthetic.
A join changes one of the seven cuts. A group or map adds footage, so the plain film gets
extra shots to match. The groups use 5 to 12 pictures each, except faces through time,
which uses 25. Both maps have a fixed camera over flat ground.

The clock covers drawing each effect once and assembling the film. It leaves
out downloads, selection, model searches, terrain preparation, titles, music and fitting the
pictures to the beat. A second drawing to fit the beat costs extra. The whip on the Mac
came out 0.08 seconds ahead. Running the plain film twice varied by more than that.

You can get a rough idea by adding the times. A wall, a whip and an inset add up to 35.89
seconds on the NAS. In a separate 60.6-second film they added 42.07 seconds. Quick stills,
a punch, a colour join and a speed ramp added 64.36 seconds to the same length of film.
On the Mac the two combinations added 3.91 and 5.39 seconds.

With `effects.level: auto`, the estimated extra time for all effects together stays **under
20%** of the time the app estimates for generating the same film with effects off. Route maps
count separately. A map that comes back four times costs all four pieces, but takes nothing
from the other effects' allowance.

The estimate starts with two one-minute Basic films at 1080p, including selection and rendering.
The [prepared NAS run](#longer-films-memory-and-duration) took 420 seconds, the warm M5 Max
run 48 seconds. That's under 84 seconds for effects on the NAS and under 9.6 on the Mac.
The app scales those times to the original cut including title cards. Extra footage costs time
at the same rate. It never increases the allowance.

Each join and speed ramp counts once. Groups and maps count for the time they're on screen.
When the lot won't fit, the app favours the most new photos or clips per extra second of work.
It counts each one once and spends what's left on ramps and joins.
Title backgrounds move even with effects off, so they cost nothing out of that allowance.
On the NAS, moving the background added 9.30 seconds to the render for a 3.5-second title
and 3.18 seconds for a 2-second month card.

The app estimates the time from the cores it can use, including container limits. It uses
the two columns above, scaling with the inverse of the core count up to 18.
Above 1080p it scales the effect costs by pixel count and keeps the 1080p allowance.
For a [render worker](gpu-render.md#effects) it uses the two-core figures for both estimates.
Two processors with the same number of cores can run at very different speeds. There's no stopwatch that
cuts an effect short.

## 4K/HDR render cost vs 1080p {#4k-hdr-render-cost}

Same cut, same machine, rendered again at 3840×2160 60 fps HEVC 10-bit HDR instead of 1080p60 SDR:

| Hardware | 1080p render | 4K HDR render | File size growth |
| --- | ---: | ---: | ---: |
| M5 Max | 37 s | 91 s | +82% |
| M2 Pro | 70 s | 180 s | +87% |
| NAS + GPU render worker | adds about 13 min | | |
| Kubernetes GPU | adds about 9 to 10 min | | |

4K HDR gives you four times the pixels and 10-bit HDR; this test cut rendered at 60 fps both
times. A film renders at 30 fps unless most of its video is 50 or 60 fps footage. An SDR or
lower-resolution source does not gain native HDR detail from this step. Music is generated
separately for each export, so its time is not part of this render cost. The shared-GPU numbers
move with other load on that card, more than the Mac numbers do.

## Render worker and generated music sharing one GPU {#render-worker-and-music-sharing-one-gpu}

A render worker and ACE-Step can share one small GPU card: tested with both running serially on
a single NVIDIA T1000 8 GB, including generated music and four-stem separation, with no manual
unload or restart needed between films.

ACE-Step on that same card can recover cleanly from memory pressure: after an injected
out-of-memory failure, a rebuilt service (with the model-loading cleanup fix, see
[the pinned image](../reference/local-audio.md#in-a-container)) generated an 88-second track in
about 148 seconds, with no restart. GPU time-slicing gives access to the card, not separate VRAM
pools: run one film at a time on a shared card, and check an actual generated track rather than
trusting a passing health check.

Render-worker assembly time by hardware, for two film lengths (titles, maps, transitions and
audio; excludes media download, selection and generated music):

| Hardware | 14.5 s film | 68.5 s film |
| --- | ---: | ---: |
| M2 | 75 s | 166 s |
| M5 | 49 s | 99 s |
| GTX 1070 | 198 s | 468 s |
| NVIDIA T1000 | 217 s | 575 s |

## GPU render path {#gpu-render-path}

Measured on the 1.0.0 code. In 1.0.0 a clip stays on the GPU from decode to encode, and HDR/SDR
conversions, photo moves and Live Photo merges moved to the card too. CPU time is what the render
costs the machine; wall time is what you wait.

A 21-second 4K HLG cut (two 4K HEVC 10-bit phone clips, one portrait, a 1080p H.264 SDR clip and a
Dolby Vision clip), same command before and after:

| Hardware | Before | 1.0.0 |
| --- | ---: | ---: |
| Render worker, i9-13900T (12 CPUs) + T1000, `hevc_nvenc`, 4K HLG film | 241 CPU-s, 39.7 s wall | 72 CPU-s, 26.4 s wall |
| Same worker, SDR film | 265 CPU-s, 37.5 s wall | 196 CPU-s, 31.8 s wall |
| Apple Silicon Mac, `hevc_videotoolbox`, 4K HLG film | 76 CPU-s, 9.1 s wall | 22 CPU-s, 6.5 s wall |

Per step, on the same worker and Mac:

| Step | Before | 1.0.0 |
| --- | ---: | ---: |
| 6 s of 4K HLG converted to SDR, worker | 107 CPU-s | 2.7 CPU-s |
| 6 s of 4K HLG converted to SDR, Mac (FFmpeg with libplacebo) | 16.6 CPU-s | 0.4 CPU-s |
| One 4K photo-move frame, worker | 61 to 136 ms | 13 to 40 ms |
| One 4K photo-move frame, Mac | 19 to 25 ms | 3 to 7 ms |
| Three-part Live Photo merge, worker | 18.7 CPU-s | 9.3 CPU-s |

The GPU frames land within a few 10-bit code values of the CPU result.

From 1.0 to 1.1, generated music started while a render worker rendered, when the music server was
on another machine: a three-minute, 47-clip film went from 376 and 433 seconds to 289 and 345 (two
runs each). From 1.2.0 the music comes first again, so the cuts can land on its beat, and that
saving is gone.

## Hosted reader: time and cost per provider {#hosted-reader-time-and-cost}

A hosted reader costs a few cents per request; it does not remove the time spent reading the
library, checking pictures or rendering locally. Measured on Full tier, M5 Max, local picture
models, for the same monthly request:

| Provider | Whole run | Film produced | Estimated cost |
| --- | ---: | --- | ---: |
| OpenAI | 78 s | 61 s, 15 pictures | $0.01 |
| z.ai | 120 s | 61 s, 15 pictures | $0.01 |
| Melious | 180 s | 61 s, 15 pictures | €0.07 |

A longer request costs proportionally more: a 5-minute film ran z.ai at about $0.05 and Melious
at about €0.42. On a 34-case feature suite (titles, free-text, captions, music mood, editorial
choices), every provider passed 33 or 34 out of 34, in 2 to 9 minutes of combined request time,
for $0.01 to €0.03.

**Motion direction is the weak spot.** Across every hosted provider tested (OpenAI, z.ai,
Melious) and the local Gemma reader, direction-of-motion questions (left/right/up/down/still)
passed 1 to 3 out of 5 controls. Treat a hosted or local reader's motion description as a bonus,
not a fact to rely on. Other feature checks (captions, story comparisons, titles) passed
consistently.

## Local reader time and accuracy {#local-reader-time-and-accuracy}

Ollama and oMLX, both running Gemma 4 E4B on an M5 Max with 128 GB, against the same 34-case
feature suite used for hosted providers above:

| Reader | Passed | Combined request time |
| --- | ---: | ---: |
| oMLX, thinking off | 33/34 | 53 s |
| Ollama native API, thinking off | 33/34 | 53 s |
| Ollama OpenAI-compatible API | 25 to 32/34 | 45 to 345 s |

A local reader has no per-request fee; hardware and electricity were not priced here. Turn
thinking off explicitly on both APIs: leaving it on lets reasoning consume part of a large
request's token budget and can truncate the answer. See
[Ollama settings](../reference/llm-providers.md#ollama) for the exact recipe.

## Longer films: memory and duration {#longer-films-memory-and-duration}

| Setup | Film | End-to-end time | Output |
| --- | --- | ---: | --- |
| NAS, Basic | One-minute month | 7 min | 1080p SDR |
| NAS, Basic | Ten-minute person film | 79 min | 1080p SDR |
| M2 Pro, Full | One-minute month | 15 min | 4K HDR10 |
| M5 Max, Full | One-minute month | 6 min | 4K HDR10 |
| M5 Max, Full | Ten-minute person film | 40 min | 4K HDR10 |

Picture facts were already prepared for these; preparing a new library adds time on top. A
30-minute NAS film completed in 4h 21m at 1080p SDR, inside a 4 GiB container limit, peaking
around 2.9 GiB RAM (3.7 GiB with swap). That is one tested workload, not a guarantee that every
library or length fits the same container limit.

Maps can dominate a trip film: nine smooth 4K maps took 15 minutes on an M2 Full trip, about 43%
of the whole run. Use `preset: fast` for cheaper maps; see
[titles and maps](../make/titles-maps-music.md).

Process memory for a Full-tier month on M2 Pro ran about 12 GB RSS; a ten-minute Full film on
M5 Max ran about 17 GB RSS. RSS can count shared memory more than once and is not a minimum RAM
requirement.

## Caption service memory {#caption-service-memory}

Switching the Mac caption server from mlxcel to llama.cpp, same SmolVLM2 model, same requests:
resident memory dropped from about 2.3 GiB to about 507 MiB on a 16 GiB Mac. See
[the caption service reference](../reference/caption-service.md#apple-silicon-with-llamacpp) for
the setup.

## Finger over the lens {#finger-over-the-lens}

The finger check is a small head trained only on public images (Commons pictures and synthetic
fingers pasted on them). It was then run against the maintainer's library, which it never saw in
training.

| Set | Flagged |
| --- | --- |
| Real finger-over-the-lens photos | 26 of 49 |
| Real finger-over-the-lens video previews | 11 of 20 |
| Look-alike photos with no finger | 32 of 440 |
| Random photos | 4 of 2,000 |
| Look-alike video previews with no finger | 6 of 69 |
| Random video previews | 9 of 384 |
| Whole library | 240 of 56,372 (0.4%) |

It catches about half of the real ones. That's why a flagged picture only loses to a clean shot of
the same moment and is never dropped: see [picking a shot](../how-it-chooses/picking-shots.md).

## Trip maps without a graphics card {#trip-maps-without-a-graphics-card}

One map of about 7 seconds at 1080p, measured with 1.3.0 on an Apple M2 Pro without its graphics chip,
with the `balanced` preset and an H.264 film. Other jobs were running (load 10 to 19), so an idle machine
is quicker.

| | Processor time | Wait on one thread |
|---|---|---|
| Flight, the default | 54 to 61 s | 38 to 43 s |
| Three still views | 8 to 9 s | about 7 s |

Processor time is drawing and encoding together: on one core of this chip, that is about how long a map
takes. NAS cores are slower, and no NAS was timed. More threads hardly shorten a flight, because the
drawing runs on one. The first map of a new area took 8 to 10 seconds longer, to fetch its heights and
land cover.

A trip film has an opening map and one for each longer move, so a week on the road can have eight.
`title_screens.animated_background: false` swaps every flight for the still views.

## Read your own run

```bash
immich-memories runs show RUN_ID
immich-memories report RUN_ID
```

The report breaks down phase timings, memory and delivery for a run you actually made. Review
it before sharing; it sends nothing on its own. Assembly includes titles, maps, composition and
encoding, so its time is not an encoder-only number.

```bash
immich-memories capabilities
```

`capabilities` separates configuration and installation checks from generation evidence; it
does not prove that every selected picture or finished film is right. Run
[preflight](../run/maintenance/health-logs-cache.md) after changing services.

## Compare fairly

Render the same saved cut twice: the first run may acquire media, the second reuses compatible
work. Keep cold and warm results separate. When testing an add-on, keep the scope and output
format fixed, note the hardware, and watch both films rather than trusting the numbers alone.

Measure the app and each service separately. A local reader and local audio can share machine
memory when the app owns their runtimes; external servers keep memory resident on their own
schedule, even while idle. See [benchmarking your own setup](../reference/performance-evidence.md)
for what to record, and [one month, three tiers](./tier-example.md) for the same month cut on
Basic, GPU and Full.
