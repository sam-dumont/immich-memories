---
title: runs
---

import ThemedScreenshot from '@site/src/components/ThemedScreenshot';

# runs

Find previous cuts and films, read their decisions, or render another version. CLI and browser runs share the same history.

In Docker, run these commands from the installation folder with
`docker compose exec immich-memories` before `immich-memories`.

## Find a run

```bash
immich-memories runs list
immich-memories runs list --status failed
immich-memories runs show RUN_ID
```

`show` gives status, scope, output, title source, timing and system details. For a film sent to Immich it adds the delivery state, the album and a link to the video; the output line says when the local copy was removed after delivery. A partial ID works when unambiguous among the 100 most recent runs; use the full ID for older runs.

A run whose process is gone (killed, crashed, machine restarted) reads `interrupted` in `list`, `show` and the browser. A run still going in another terminal stays `running`.

## Read the cut

```bash
immich-memories runs story RUN_ID
immich-memories runs why ASSET_ID --run RUN_ID
```

```text
Run 20261225_084024_d137: 22 pictures, 1:17 of pictures and video, about 1:06 of film

  July 2025
   0:03  2025-07-01  photo     3 s  Days at home, 1–6 July: Charlie
   0:05  2025-07-03  photo  7.57 s  Days at home, 1–6 July: Forest - Vorst
   0:05  2025-07-03  photo  7.57 s  Days at home, 1–6 July: Forest - Vorst
   0:12  2025-07-05  photo   3.5 s  Kit's birthday: Pentagon · starred
   0:15  2025-07-05  photo   3.5 s  Kit's birthday: Kit
   0:17  2025-07-06  photo   3.5 s  Days at home, 1–6 July: Pat · starred · the only one with Pat
```

The two shots at 0:05 share a screen. The run page in the browser shows the same list as pictures:

<ThemedScreenshot name="memory-story" alt="A finished cut of July 2025: how many pictures and seconds it holds, the numbered contact sheet with each shot's date, timecode and reason, and the first shot open on the right" />

`story` shows shots in playback order, with timecode, capture date and why each one plays: who is on it, what it shows or where it was taken, and what set it apart (a star, a video, the only frame with someone in it). A story that joins many places is named by its first two and a count of the rest. For a finished film the timecodes are the film's own, cuts moved onto the beat included; before a render, or for a film whose run holds no recorded times, they are what the render is expected to give, and the length reads "about".

`why` shows where one picture was kept or dropped and your current persistent decision about it.

Without an ID, `story` reads the most recent completed run; `why` uses that run unless `--run` selects another. The command reports when a decision log is unavailable.

## runs render

Render a saved cut without selecting pictures again:

```bash
immich-memories runs render RUN_ID
immich-memories runs render RUN_ID --revision 2 --no-music
```

A revision is the version saved from the browser editor. Output options such as resolution, title, music, orientation and upload can change, but the selected pictures stay fixed. Configured title or music services can still be used for the render.

For a film across accounts, the saved cut also keeps the exact file copy and the account that can read it. Moving a favourite to another copy does not change which file a replay uses.

Every render is a new run, with its own id: `runs render` and the browser's **Render** both make one. The finished film goes under `output.directory`. `runs upload` takes that render run's id, not the cut's; on a cut that was never rendered it says so and points back here. Once Immich confirms the upload, `runs upload` removes the local film and says so; a failed or incomplete upload keeps it. A saved cut needs its render inputs to replay; if they are unavailable, make a fresh cut.

To listen to generated music first (requires a generator):

```bash
immich-memories music preview RUN_ID
immich-memories runs render RUN_ID --music TRACK_PATH
```

## Re-label a film already in Immich

A film in Immich can lose its description (a slow metadata read took it back), or the label format can change between releases. Rendering it again for a few bytes of text costs about 30 minutes per 10-minute film and leaves a second copy in Immich. `runs label` writes the label again instead:

```bash
immich-memories runs label RUN_ID
immich-memories runs label --all
```

`RUN_ID` is the render run's id, the one `runs upload` or the delivery recorded the Immich asset on. The label is rebuilt from the stored run with the same code the upload uses, written to the asset it was delivered as, then read back after Immich settles. The settle window grows with the film's stored size, so a long film's slow re-read does not take the new label back.

What it does to tags:

- It adds the description, the `immich-memories/generated` tag, the release and day tags, and with `upload.film_tags: true` the type, year and story tags.
- It removes the app's own `version/`, `generated-on/`, `type/`, `year/` and `story/` tags under `immich-memories/` that the current label no longer has. With `upload.film_tags` off, a film's old type, year and story tags go too.
- It never touches a tag outside those: yours, or anything else under `immich-memories/`.

Each run is reported as one of: `written`, `unchanged` (the label already matches, nothing is sent), `asset gone from Immich`, or `rights missing` (the key needs `tag.create`, `tag.asset` and, for the description, `asset.update`). `--all` goes through every run with a recorded Immich asset and keeps going when one fails. The exit code is 1 when a run's key lacks the rights, a write failed or did not stay, or a single named run's film is gone.

The run page has the same action: **Update the Immich label**, for a delivered run.

## Make an album of a cut

A photo frame that can't play video still wants the pictures the app picked. `runs album` puts a cut's pictures in an Immich album:

```bash
immich-memories runs story RUN_ID
immich-memories runs album RUN_ID
immich-memories runs album RUN_ID --photos-only
```

Read the cut with `runs story` first, then make the album. It holds the cut's pictures in the order they were taken, plus the film when the run delivered one to Immich. A video goes in as itself, the original asset, so a frame that plays video shows the whole clip. A Live Photo always goes in as its photo.

`--photos-only` is for frames that can't play video. The film stays out, and each video in the cut becomes one still: the frame the film picked for that shot (the frame it holds when it shows the video as a still, otherwise the middle of the stretch it plays). The still goes up to Immich with the video's capture time and zone, and is stacked under its video, so the timeline shows one moment instead of a video plus a loose copy. A later film folds the still into its video like any other stack. Its id is kept with the run: running the command again reuses the same still and adds no second copy. A still you delete or trash in Immich is made again next time.

The album is named after the film's title, in the film's language, the same title its Immich description starts with. With `title_screens.llm_titles: true` the film's one-sentence summary becomes the album's description.

The album's id is kept on the run. Running `runs album` again adds to that album, and only what isn't there yet goes in: a second run on an unchanged cut adds 0 items. An album you made yourself with the same name is never joined or filled. If you delete the run's album in Immich, the next `runs album` makes a new one.

An album changes nothing else: its pictures stay available to every later film and album, and the memory still counts as not made until a film of it exists, so automation can still suggest it.

`generate --create-album` does the same at the end of a run, with or without `--no-render`. With a film uploaded in the same run (`--upload-to-immich` or `upload.enabled`), the film goes into the album next to its pictures; a film kept local stays out. `--photos-only` works there too.

The key needs `album.read`, `album.create` and `albumAsset.create`. A photos-only album of a cut with videos also needs `asset.download` (to read the video), `asset.upload` (for the still) and `stack.create`. When Immich refuses, the error names the album step, the run stays as it was, and running the command again picks up from there. The run page has the same action: **Make an album**.

## Storage and deletion

```bash
immich-memories runs storage --json
immich-memories runs stats
immich-memories runs delete RUN_ID
```

`storage` reports directories under output and cache; loose files directly in those roots are not counted. `stats` summarizes history. `delete` removes the run record and its output; add `--keep-output` to keep the file. Deletion asks for confirmation; use `--yes` for an intentional scripted deletion.

To investigate slowness or failures, use [report](./report.md). Every flag: [CLI reference](../../reference/cli-reference.md#runs).
