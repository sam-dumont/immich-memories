---
title: tracks
---

# tracks

List, add and scan the GPX, TCX and FIT files the app reads. [Track files](../track-files.md) explains
what is accepted and where they live.

For [Garmin Connect or Intervals.icu](../track-files.md#check-one-outing), make a new cut with
`generate --no-render`. The commands on this page only work with local files and mounted folders.

In Docker, run these commands from the installation folder with
`docker compose exec immich-memories` before `immich-memories`.

## Add files

```bash
immich-memories tracks add morning-run.fit rides/*.gpx
immich-memories tracks add my-history/ export.zip
```

Give files, folders or zip files. In a folder or a zip, every GPX, TCX and FIT file is taken,
subfolders included, and anything else is left alone. The files are copied; the originals stay
where they are.

The command names each file it can't use, counts along every 100 files, and ends with a summary:

```text
Error: notes.gpx: not a GPX, TCX or FIT file
✓ 412 added, 3 already there, 1 skipped
Skipped, not a GPX, TCX or FIT file: 1
```

It exits with 1 when at least one file could not be used. The others are still added. Run it
again with the same files and nothing is added twice.

## List them

```bash
immich-memories tracks list
```

The folders come first, with what is wrong with one if anything is, then each recording with its start, sport, distance and duration, then the
files that can't be used and why. Start times are in the time zone of the machine that runs the
command. To delete a file, use **Settings > Track files** or remove it from the folder.

The command takes a few seconds for new files. When more are waiting it says how many.

## Scan the folders

```bash
immich-memories tracks scan
```

Looks at the app's own folder and every folder in `tracks.folders`, reads all new and changed files,
and forgets deleted ones. You can stop it and run it again: it goes on where it was.

The web app does this [by itself](../track-files.md#when-new-files-are-found). Where no web app runs,
put the command on a schedule or run it after adding many files. It exits with 75 when another scan
is running, which is harmless: that scan reads the same files.
