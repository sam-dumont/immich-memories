---
title: Choose your setup
description: Choose Basic, GPU or Full and follow its installation path.
---

# Choose your setup

Every tier makes a complete film with titles and music. Pick the one your hardware can run.
**Start with Basic if you are unsure**: you can switch tiers later and keep your work.

| Tier | What changes in the film | Install |
|---|---|---|
| **Basic** | Dates, favourites, people and places guide the edit; small CPU classifiers read the pictures. Output is up to 1080p. | [Docker Compose](./quick-start.md), [NAS](../run/nas.md) or [native Mac/Linux](../run/uv-pip.md) (an Intel Mac gets a [reduced install](../run/uv-pip.md#intel-mac)) |
| **GPU** | Adds picture descriptions, document/sensitive-content checks and a family-viewing pre-screen. | Choose **GPU** in [Quick start](./quick-start.md) or the [setup builder](/setup); on Apple Silicon use [native Mac](../run/uv-pip.md#apple-silicon) |
| **Full** | Adds a text reader that refines the draft. | Choose **Full** in [Quick start](./quick-start.md) or the [setup builder](/setup); on Apple Silicon use [native Mac](../run/uv-pip.md#apple-silicon) |

For an existing cluster, [Kubernetes](../run/kubernetes.md) covers all three tiers.
[Compare the same source material](../better/tier-example.md) to see what the tiers can change.

## Basic: start with the film {#basic-start-with-the-film}

Basic runs on the app's CPU without a separate model server. Allow two cores, 4 GiB for the app,
and about 25 GB of app data plus 0.35 GB per 1,000 pictures, plus the images and finished films.
A plain NAS does the whole job.

The first cut prepares the pictures it needs; later cuts reuse that work. Rendering still runs
each time. Start with a small album to get a film before preparing a large period.

## GPU: understand more of the pictures {#gpu-understand-more-of-the-pictures}

GPU adds inference, a caption service and the Laya family-viewing check. On NVIDIA, the Compose
route starts the inference and caption containers together. On Apple Silicon, the native app
uses Metal and a local caption server. A NAS can use services on a separate NVIDIA machine.

Allow room for the models as well as the app: the GPU Compose app limit is 8 GiB, with separate
limits for its model services. Check [hardware and memory requirements](../run/requirements.md).
Review the cut before sharing; model checks can miss things.

## Full: refine the draft {#full-refine-the-draft}

Full needs the GPU setup and an explicitly enabled reader with a 32k context window. Native
installs can run the app-owned reader; Docker and Kubernetes connect to a reader server.
[Reader setup](../better/reader.md) covers local and hosted choices.

The reader receives annotation text, including people and places. Each proposed edit must pass
the selection checks. If refinement fails, the app keeps the rules draft and reports why.

## What each tier includes {#what-you-give-up-with-basic}

| Feature | Basic | GPU | Full |
|---|---|---|---|
| Dates, favourites, people, trips, titles and bundled music | Yes | Yes | Yes |
| Captions and additional sharing checks | No | Yes | Yes |
| Text-reader refinement | No | No | Yes |
| Maximum resolution | 1080p | 4K when the renderer supports it | 4K when the renderer supports it |
| Generated music | Optional | Optional | Optional |
| Groups of pictures | Yes | Yes | Yes |

Hardware video encoding speeds up rendering and does not select the GPU tier.
[Encoding](../run/hardware.md), [remote rendering](../better/gpu-render.md) and
[generated music](../better/music.md) can be configured separately.
A reader on Basic picks the music mood (and names special days when model titles are on); it
does not turn on Full selection by itself.

## What each effect needs {#effects-by-machine}

Effects are the drawn parts of a film: joins, groups of pictures, speed ramps and route maps.
They are off until you set [`effects.level`](../reference/config-reference.md#effects): `auto` goes by
your machine, `light`, `medium` and `heavy` are yours to choose.

| Effect | Needs | Full HD | 4K | Below that level |
|---|---|---|---|---|
| [Joins made of the two pictures](../make/titles-maps-music.md#joins-made-of-the-two-pictures) | Nothing | light | light | |
| [Route map](../make/track-files.md#the-route-in-a-film), seen from above | A recorded route | light | light | |
| [Route map](../make/track-files.md#the-route-in-a-film), tilted | A recorded route | heavy | heavy | The map from above |
| [Groups of pictures](../make/photos-and-live-photos.md#groups-of-pictures) | Memory, see below | medium | heavy | Its photo plays on its own |
| One person through time | An outline model, 38 MB | medium | medium | Another group, or none |
| Faces through time | The face detector that comes with the app | medium | medium | No run |
| [Speed ramps](../make/titles-maps-music.md#speed-ramps) | The same face detector | medium | heavy | The video at its own speed |

On the machine running the app, `auto` allows up to **one extra minute per minute of film**.
For a 30-second clip, that leaves 30 seconds for effects, including moving title backgrounds
drawn on the processor. A tilted map for 15 seconds fits that on a small NAS. Ten seconds of
faces through time cost nearly 47 seconds. The app [estimates the time](../better/measured.md#effect-times)
before it picks the effects.

If you chose **Basic**, `auto` also stops at medium. With **GPU** or **Full** it can pick from
all three levels. If you left the tier on automatic, 4K without a graphics chip stops at medium.
A [render worker](../better/gpu-render.md#effects) reports its graphics chip but no processor
count, so the app uses the level alone there. With the tier on automatic that's heavy with a
graphics chip, medium without one. A worker from before 1.3.0 draws none.

This is the processor time for one second of film, in seconds, for a group drawn once. The film
usually draws a group twice, once to know its length and once on the beat of the song, so in a film
it costs double.

| | 1080p | 1080p HDR | 4K | 4K HDR |
|---|---|---|---|---|
| A photo | 1.4 | 1.8 | 3.5 | 5.1 |
| A wall of 12 pictures | 1.8 | 4.9 | 7.8 | 21 |
| A mosaic of 12 pictures | 1.3 | 4.0 | 4.8 | 16 |
| The other groups, 12 pictures | 1.1 to 2.2 | 2.9 to 6.9 | 3.7 to 12 | 9 to 27 |
| A join, for the second it lasts | 1.7 to 3.7 | 3.0 to 7.1 | 5.9 to 14 | 12 to 30 |
| A route map from above | 0.8 | 4.0 | 3.1 | 15 |
| A tilted route map | 4.1 | 7.3 | 15 | 27 |
| Memory for a photo | 830 MB | 830 MB | 1.3 GB | 1.9 GB |
| Memory for a group | up to 1.6 GB | up to 2.6 GB | up to 2.3 GB | up to 4.3 GB |
| Memory for a join | up to 1.7 GB | up to 2.2 GB | up to 3.9 GB | up to 5.2 GB |

Basic makes films up to 1080p, so a plain NAS never draws one at 4K.

A film only gets groups when there is memory to draw them beside the rest of the app: about 2.6 GB in
all at 1080p, and 5.3 GB at 4K. With less, its photos play on their own.

The effect levels are provisional. The table counts processor time on an M2 Pro
with its graphics chip switched off.
For [how much longer a whole film takes](../better/measured.md#effect-times), a wall of
12 pictures added 25.84 seconds on a small NAS and 3.38 seconds on an M5 Max.
Run `make effects-bench` in a clone of the repository to measure your own machine.
For joins, `extra clock s` compares the whole sample film with plain cuts of the same length.
The benchmark times groups, maps and speed ramps separately.

## Change services later

Use **Settings** for inference and caption URLs and the reader's URL, model and enabled switch.
A locked field names the [configuration source](../run/config-file.md#where-a-setting-comes-from)
that controls it. Compatible facts and review decisions survive a tier change.

After changing tiers, use **Download models** in Settings if it appears, then
[check the new configuration](../reference/installation-help.md#read-preflight). The resolved
tier and its required checks must agree with what you requested. Then [make a film](./first-film.mdx).
