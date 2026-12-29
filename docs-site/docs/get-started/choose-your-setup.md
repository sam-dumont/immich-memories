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

Effects are the drawn parts of a film: today,
[groups of pictures](../make/photos-and-live-photos.md#groups-of-pictures) and
[joins made of the two pictures](../make/titles-maps-music.md#joins-made-of-the-two-pictures).
They are off until you turn them on with `effects.enabled: true`.
Some are light enough for a processor, others would need a graphics chip. The tier decides
which ones a film may use:

- **Basic** uses the ones a processor can draw.
- **GPU** and **Full** may use all of them.
- **Auto** goes by the machine that renders the film.
- With a [render worker](../better/gpu-render.md#effects), Auto goes by the worker. One from before
  1.3.0 draws none, whatever the tier.

| Effect | Small NAS, processor only | Mac or PC with a graphics chip | Render worker |
|---|---|---|---|
| Groups of pictures, every kind | Yes in full HD; in 4K only "one person through time" and "faces through time" | Yes | With a graphics chip as in the second column, without one as in the first |
| Joins made of the two pictures | Yes | Yes | Yes |

In 4K without a graphics chip, the photos of the other groups play as ordinary shots, and the film has
no [themed moments](../make/photos-and-live-photos.md#themed-moments). With `tier: gpu` it has them
anyway, and takes much longer to render.

This is the processor time for one second of film, in seconds, for a group drawn once. The film
usually draws a group twice, once to know its length and once on the beat of the song, so in a film
it costs double.

| | 1080p | 1080p HDR | 4K | 4K HDR |
|---|---|---|---|---|
| A photo | 1.2 | 1.6 | 2.8 to 2.9 | 3.9 to 4.0 |
| A wall, 12 or 20 pictures | 1.2 to 1.3 | 2.0 to 2.1 | 6.1 to 6.7 | 8.3 to 8.5 |
| A mosaic, 9 or 12 pictures | 1.0 | 1.7 to 1.8 | 3.6 to 3.9 | 5.4 to 5.8 |
| Memory for a photo | 720 MB | 910 MB | 1.3 GB | 2.3 GB |
| Memory for a wall or a mosaic | up to 950 MB | up to 1.2 GB | up to 2.7 GB | up to 4 GB |

The other kinds of groups are not in this table yet. Basic makes films up to 1080p, so a plain NAS never draws one at 4K.

A film only gets groups when there is memory to draw them beside the rest of the app: about 2.6 GB in
all at 1080p, and 5.3 GB at 4K. With less, its photos play on their own.

These numbers come from a Mac with its graphics chip left out. **They are not a small NAS:** its
processor can be several times slower, for the photos as well as for the groups. Which effects Basic
may use is provisional until they are measured on one. Run `make effects-bench` in a clone of the
repository to measure your own machine.

## Change services later

Use **Settings** for inference and caption URLs and the reader's URL, model and enabled switch.
A locked field names the [configuration source](../run/config-file.md#where-a-setting-comes-from)
that controls it. Compatible facts and review decisions survive a tier change.

After changing tiers, use **Download models** in Settings if it appears, then
[check the new configuration](../reference/installation-help.md#read-preflight). The resolved
tier and its required checks must agree with what you requested. Then [make a film](./first-film.mdx).
