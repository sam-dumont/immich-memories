---
title: What's new in 1.1
sidebar_label: '1.1'
description: What you can do in Immich Memories 1.1 that you couldn't in 1.0, one line per feature, with a link to each, plus the 1.1.1 and 1.1.2 fixes.
---

# What's new in 1.1

Coming from 1.0? Read [Upgrading from 1.0 to 1.1.0](../run/maintenance/upgrading.md#from-10-to-110)
first: special days work differently.

1.1 is about the words around the film: what the reader writes, which days count as special, and
the language all of it shows in.

## Films

- **The text says what happened.** On Full, the reader reads one episode at a time and writes a
  two-sentence thesis of the period, which the vote on weak shots reads. With
  `title_screens.llm_titles` on (experimental), it also writes a subtitle and a one-sentence
  summary for the Immich description. [What a model adds](../reference/selection-internals/what-a-model-adds.md)
- **A special day needs an occasion.** `discover-days` proposes births, birthdays and events its
  pictures show, never a busy ordinary day, and titles name only the people the day is about.
  [Special-day discovery](../reference/special-days.md)
- **Photos can fill the frame.** `defaults.scale_mode` (or `--scale-mode`) `crop` cuts a photo
  around its faces, `auto` does that for photos with faces and blurs the rest; `blur` stays the
  default. [Photos and Live Photos](../make/photos-and-live-photos.md)
- **The film's language, everywhere.** Notifications, run warnings, progress, settings,
  relationship labels and place names follow the film's or the interface's language, and so does
  the film's name in Immich (the file on disk keeps its English name). Czech (`cs`) joins the list.
  [Titles and language](../make/titles-maps-music.md#titles-and-language)
- **A cut becomes an Immich album.** `immich-memories runs album RUN_ID`, `generate --create-album`
  or **Make an album** on the run page; `--photos-only` turns each video into one still for frames
  that can't play video. [Make an album of a cut](../make/cli/runs.md#make-an-album-of-a-cut)
- **Re-label a film without rendering it again.** `immich-memories runs label RUN_ID` (`--all` for
  every delivered run) or **Update the Immich label** writes the description and tags again.
  [Re-label a film](../make/cli/runs.md#re-label-a-film-already-in-immich)

## Setup and platforms

- **One trace from the click to the film.** Set `OTEL_EXPORTER_OTLP_ENDPOINT` and each run is traced
  from the browser through the server, Immich, the store, FFmpeg and every LLM call. Prompts and
  names stay out unless you turn content capture on. [Traces](../run/maintenance/health-logs-cache.md#traces)

## Web app

- **Draw the family tree.** A button on the People page draws the household from the relationships
  you confirmed, and exports it as SVG or PNG. [The family tree](../get-started/who-is-who.md#the-family-tree)
- **Find an album in the picker.** The album film picker has a search box and sorts by most
  pictures or by name. [Album](../make/memory-types.mdx#album)

## Fixes worth knowing

- **Trims in the cut editor stick** through the pool and the render.
- **A clip with no sound track** plays as silence instead of failing.
- **Stills from HDR video** (an iPhone's HLG clips) are tone-mapped, not washed out.

## 1.1.1

- **The family tree draws as a family tree.** Children hang from their parents' shared line, lines
  don't cross on an ordinary family, and a wide tree shrinks to fit, then scrolls.
- **The install snippet on PyPI names its own release.**
- **Two runs never share an id**, even when started in the same second.
- **Native Macs need Apple Silicon.** 1.2 adds a [reduced install for Intel Macs](../run/uv-pip.md#intel-mac).

## 1.1.2

- **Immich 4.0 works.** It takes the same requests as 3.x. If you set `immich.api_version: v3` to get
  1.1.1 talking to it, set it back to `auto`. [Immich 3.4 and 4.0](../run/maintenance/upgrading.md#immich-34-and-40)
