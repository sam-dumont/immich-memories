---
title: A film from a sentence
description: Preview a sentence-based film before committing to its experimental selection.
---

# A film from a sentence

Type something like "at the park with kids" or "our cat through the years" and the app tries to turn it into a film.

| You type | The film's pool |
|---|---|
| "our cat along the years" | every picture whose caption shows a cat, in the whole library |
| "the lake in summer" | the lake, between 21 June and 22 September of any year |
| "sunset on the beach in 2024" | pictures that show a sunset and a beach, 1 January to 31 December 2024 |
| "Alex in the mountains" | the pictures where Immich recognised Alex and the caption shows mountains |
| "Christmas without the dog" | your Christmases, minus the captions with a dog |
| "landscapes, no humans" | landscapes with no face and nobody in the caption |
| "this year" | nothing yet: no film until 3 days after the year ends, unless you tick **Make it anyway** |

:::caution Highly experimental
This was tuned on one real library and tried on a handful of test households. It can and will
get your request wrong on yours. Preview the scope and the pictures before trusting the result.
:::

## Before you try it

You need the **Full** tier: GPU picture preparation, a caption service and a configured [text reader](../better/reader.md). Run `immich-memories models fetch` to install the pinned WordNet dictionary.

A text reader by itself on the Basic tier is enough for titles, but not for this feature.

## It prepares the period it asks about

A caption-only subject ("our cat", "my knitting") reads captions, and a library nobody has run
`prepare` on has none yet. Rather than answer "not possible" on pictures nobody has looked at, a
request checks its own period first: the dates it parsed, or the whole library for "along the
years". It counts the facts a film's first pass needs (captions, model facts, pixel facts) and
prepares the pictures that still lack one. Video frames and Live Photo clips wait for the film, which
reads only the ones it picks; the nightly preparation reads the rest. A person film or a computed selection (a trip, someone's first or last picture) reads
faces and GPS, never a caption, so it is not affected by this unless it leaves out something only a
caption shows ("no cars").

Preview first, on the CLI or in the web UI: a preview only checks and warns, it never
prepares anything. **Make the film** stays on even when the window needs preparing; that
button is what pays the cost.

For a request covering years, [check cache capacity](../run/maintenance/storage-backups.md#caches)
before starting. Preparation keeps the period's previews for all its analysis stages; the
thumbnail retention budget does not cap that active working set.

```bash
immich-memories generate --ask "our cat along the years" --dry-run
```

```
1,234 pictures in this period aren't prepared yet; preparing them first takes about 8 min
```

Making the film says the same thing, then prepares:

```bash
immich-memories generate --ask "our cat along the years" --no-render
```

```
1,234 pictures in this period aren't prepared yet; preparing them first takes about 8 min
Preparing 1,234 pictures over 1 window
...
```

A second request over the same period prepares nothing new: its facts are already banked,
the same way `immich-memories prepare` banks them. It still checks the window first, though,
which on a large library can itself take a couple of minutes (Immich's own search, not a
model). The web client shows the same warning in its preview, before it starts.

<Diagram name="seq-ask" headline="Ask for a film in a sentence. Pictures that aren't prepared yet get prepared first." />

## Preview, then make the film

In the web UI, open **Describe the film in your own words** under the memory types on **New memory** and inspect the preview. Read
the translated people, dates, places and subject. Check the pool: a plausible sentence does not
guarantee the right pictures. The preview's verdict is one of five: **possible** (enough
pictures, the film is made), **thin** (fewer, a short film is made and the run says why),
**not possible** (the pool is empty, or it couldn't tell when you meant), **needs preparation** (the window above) or **not yet**.
A sentence about a period that is not over yet ("this year") is **not yet**: no film until 3 days
after it ends. Tick **Make it anyway** under the verdict to make that one film now, ending today
(`--allow-unfinished-period` on the command line). When it looks right:

```bash
immich-memories generate --ask "our cat along the years" --no-render
```

This saves an actual cut for review. Render it from **Runs**, or use [`runs render`](./cli/runs.md#runs-render).

## How it works

The sentence becomes filters over facts and captions already prepared from your library. Those filters build a pool; the normal editor chooses shots from it. An empty pool makes no film, unless your sentence dates one occasion to a single day that has pictures ("the birth of my son"): that day is the film.

A single occasion ("our wedding") is filmed as its [special day](./memory-types.mdx) when your library agrees it happened once. "A sunset over the sea" on 20 different days is a film of all of them.

The pool only holds pictures the run's accounts can see. In a [household setup](../run/multi-account.mdx), a plain ask reads your primary account only. Add `--accounts primary,partner`, or select both accounts in the web UI, to search both libraries.

The title comes from a model that reads your request as the occasion, written in the film's
configured language ([titles and languages](../reference/output-rendering.md#languages)); that
is not necessarily the language you typed the sentence in, and it is never the raw sentence
itself. With no model, or one that refuses, the title falls back to the dated template.

## Saying when

A year, a month, a season or someone's age all work. "This winter" and "last summer" are one
season; "the lake in summer" is every summer you have, and only the summers. A season here follows the
calendar (summer is 21 June to 22 September), while a season film keeps its three whole months. The
exact days are in [Seasons, months and years](../reference/sentence-parser.md#seasons-months-and-years).

If you name a time it can't date ("the day before the storm"), there is no film: the preview quotes
the words it didn't get. Write a year, a month or a season instead.

## Saying who

A name or a role from your people registry works in every supported language: "my son", "mon fils"
and "min son" are the same person. If nobody has that role or name, there is no film and the preview
says so ("nobody in your people has the role daughter"). Someone registered only as "child" answers
to "my son" and to "my daughter": with several children, use their names. Add the role in your people, or use a name
it knows.

## Saying what

Every word a photo can show counts: "the city at night" needs a city and a night in the caption,
"sunset on the beach" needs both. When no picture shows all of it, there is no film and the preview
says what it found instead ("none of the 14 pictures of horses also show beach"). With only a few,
you get a short film. It never fills up with pictures of half your sentence. A word your captions
can't tell is named in the preview, because it filtered nothing.

"Our trip in 2024" is the pictures you took away from home that year, and "our mountain trip" is
its mountains.

## Leaving things out

Whatever you leave out stays out of every kind of film a sentence can become. "No", "without" and their equivalent in your language exclude rather than require: "landscapes, no humans" drops any picture with a face or a person in its caption (faces nobody had read yet get read from Immich on the spot; a stranger no detector or caption caught can still slip through), "sans les enfants" drops children without requiring them. The word after a negation can take its case form: "без публики" and "bez publiczności" both leave the audience out. A named person works the same way: "without Alex" drops Alex's own pictures. Things work the same way: "Christmas without the dog", "der Flohmarkt ohne Autos". It goes by the caption, so a dog the caption doesn't mention can slip through. Mix a request freely: "with the kids, no rain" keeps the kids and drops the rain, since each clause of your sentence is read on its own.

"Only" narrows a company word to the kind you named: "only the performers" keeps musicians, singers, dancers and the rest of that cast, and drops shots of the audience alone. A stage shot with the crowd in it is still a performer shot, so it stays. The exclusion travels with the film all the way to the final cut, so a picture that slipped past the pool filter still gets caught and reported.

A request with no words in it is refused: `--ask ""` would mean your whole library.

The sentence supplies the scope, so do not combine `--ask` with `--year`, `--person` or an album scope. For a predictable date or person film, use [the normal film chooser](./memory-types.mdx).

## When a result is bad

Wrong-picture and missing-subject feedback is CLI-only: `immich-memories report RUN_ID --wrong ASSET_ID --missing "the red bike"`. [Create a report](./cli/report.md) and read its preview before sharing it. Reports do not include pictures; flagged captions are opt-in.

The [sentence parser reference](../reference/sentence-parser.md) has the translation trace, voting, WordNet matching, pool rules and known limits. [Privacy](../run/privacy.md) lists what the caption service and reader receive.
