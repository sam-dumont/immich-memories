---
title: report
---

# report

Create a redacted report of one run for a GitHub issue. This command sends nothing; review the report before sharing it.

```bash
immich-memories report
immich-memories report RUN_ID
immich-memories report RUN_ID --bundle report.zip
```

In Docker, prefix commands with `docker compose exec immich-memories`. Save a ZIP through the
output mount so you can open it on the host:

```bash
docker compose exec immich-memories immich-memories report RUN_ID --bundle /app/output/report.zip
```

The host file is `./output/report.zip`. The browser's **Copy report** and **Download report**
buttons need no terminal.

Without an ID it uses the latest run. A supplied `RUN_ID` must be the full ID; unlike `runs` commands, `report` does not resolve prefixes. The ZIP includes the report and full redacted logs. `--json` gives the report as data.

## What it includes

Errors, warnings, logs and a table of time and memory by phase. When the film is slow, start with that table.

The report removes credentials, names, places, coordinates, network addresses and absolute paths. Asset IDs become report-local hashes. Pictures are never included. [Exact redaction rules](../../run/privacy.md#diagnostic-reports).

Sentence requests also include a redacted interpretation trace. Captions stay out unless you pass `--include-flagged-captions`. Review those captions before sharing.

For [Garmin Connect and Intervals.icu](../track-files.md#check-one-outing), open the report
of the run that made the cut. `tracks.sync` says what each service downloaded.
`tracks.used` and `tracks.not_used` tell you what the cut did with the files.
A later `runs render` has its own report and skips the download.

## Say what you thought of a film

After you watched a film, mark what was wrong in it, or nice. The marks stay on the run.

```bash
immich-memories feedback                                   # the latest film: its shots by number
immich-memories feedback --at 7 --because looks-like-another
immich-memories feedback --at 1:23 --what join --because too-fast
immich-memories feedback --what missing --at 20 --note "the birthday cake"
immich-memories feedback --undo 2
immich-memories report --feedback                          # the text to share
```

`--at` takes a shot's number or a time in the film. A mark is about a `picture` unless `--what`
says `join`, `group`, `ramp`, `map`, `title`, `music` or `missing`. Music, the title and something
missing don't need a place in the film.

- A picture: `not-in-film`, `looks-like-another`, `badly-cut`, `wrong-moment`, `nice` or `other`.
- Anything else: `wrong`, `too-busy`, `too-fast`, `nice` or `other`.

`report --feedback` prints a short text for an issue or a chat:

```text
Immich Memories film feedback, 1.3.0rc1
Film: trip, 2:31, 34 shots (21 photos, 13 videos), 9 starred
Machine: linux x86_64, Docker, graphics vaapi
Effects: medium; drawn: wall 1, whip 3; framing faces

1. Picture 7 of 34 at 0:31, photo: looks-like-another
   why: weight major, role central, worth 2 (film 2), starred no, picked from 6 of its moment
   film: 4.2 s (photos here 3.1 s), same moment as 6, gap 0.1x the usual
   drawn: alone, fade before, whip after
```

It says why the app chose the shot and what it drew, and compares both with the rest of the film.
Everything in it is a number or a word from the app's own lists: no pictures, names, places, dates,
captions, file names or IDs. A note stays on your machine. `--include-notes` puts your notes in the
text as you typed them, so read it before you share it. The full report has the same text, and the
ZIP holds it as `feedback.txt`. The app sends nothing.

A film made before 1.3, or drawn by a render worker older than that, didn't note its cards and joins. The text then
says `not recorded` for them.

## Mark a wrong result

For a sentence request, persist wrong-picture IDs and missing words on the run:

```bash
immich-memories report RUN_ID --wrong ASSET_ID --missing "the red bike"
```

The report then shows the filter that admitted the picture and checks how the missing words were interpreted. Later reports retain these marks.

In the web UI, open a run and use **Copy report** or **Download report**. Every flag: [CLI reference](../../reference/cli-reference.md#report).
