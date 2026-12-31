---
title: Generate a film
description: CLI recipes for a month, a person, a trip and a saved cut.
---

# Generate a film

`generate` prepares pictures, selects a cut and renders it. For a first run, use a small
[album](../memory-types.mdx#album) of 20–50 pictures; a whole month can take much longer to prepare.
The month below is an example once your installation is ready.

Run `models fetch` only if you have not already used **Download models** in the browser:

```bash
immich-memories models fetch
immich-memories preflight
immich-memories generate --memory-type monthly_highlights --year 2025 --month 6
```

Generation connects to Immich before probing local encoding hardware and title rendering.
If the server cannot be reached, the run history records the failed attempt.

During a quiet step, the log repeats the latest progress about every 30 seconds.
Preparing clips includes both fetching sources and rendering photos.

In Docker, prefix every command with `docker compose exec immich-memories`.

## Review before rendering

```bash
immich-memories generate --memory-type monthly_highlights --year 2025 --month 6 --no-render
```

This selects and saves a real cut. Open it in the web UI, or inspect it and render later:

```bash
immich-memories runs story
immich-memories runs render
```

`--dry-run` is different: it previews inputs and required preparation without selecting a cut. Sentence requests also preview their translation.

## A period that is not over yet

A film covers a finished period. The year 2026 can be made from 3 January 2027: the last day of a
period plus 3 days, so the last pictures have reached Immich. Asking sooner stops before anything
is read:

```text
Error: Year 2026 is not over yet: its film can be made from 2027-01-03. To make it now anyway,
ending today, add --allow-unfinished-period.
```

The same goes for this month, this season, a holiday still ahead, a person's film with
`--year` for this year, an `--end` or `--period` past today, and a sentence whose dates run
past today. On This Day, trips, albums, special days and a person's film with no dates are not
periods and always run.

`--allow-unfinished-period` makes that one film anyway. It stops at today and is dated when it
was made, and the run records that it was made early. Nothing keeps it: no config key or
environment variable sets it, `runs render` asks for it again, and automation never uses it.

## Examples

A year in review:

```bash
immich-memories generate --year 2025
```

One person:

```bash
immich-memories generate --memory-type person_spotlight --person "Riley" --year 2025
```

A birthday window (set the birth date in Immich):

```bash
immich-memories generate --year 2025 --birthday --person "Riley"
```

A 30-second portrait short (`--short-form` sets the length and turns the film vertical):

```bash
immich-memories generate --year 2025 --month 8 --short-form 30
```

## Trips

Set [home coordinates](../../get-started/who-is-who.md). List the detected trips before choosing one:

```bash
immich-memories generate --memory-type trip --year 2025
```

Then use its index:

```bash
immich-memories generate --memory-type trip --year 2025 --trip-index 2
```

## A film from a sentence

[Sentence films](../free-text.md) are highly experimental and need Full preparation, captions and a reader. Preview first:

```bash
immich-memories generate --ask "our cat through the years" --dry-run
```

## Output

Each render writes a new folder under `output.directory`; reruns do not overwrite earlier films. `--output` changes the base name and location, but the actual file gains the recipe hash and run folder.

`--orientation` sets the shape for this film. If you usually make landscape films for a TV,
set `output.orientation: landscape` and use `--orientation auto` when you want the pictures
to decide. `--short-form` gives you portrait unless you pass `--orientation` too.

`--resolution` takes the config value; `auto` matches source clips. When `--resolution` is omitted, the command uses `output.resolution` (1080p by default). `--quality` takes `high`, `medium` or `low`: these map to config quality `high`, `balanced` and `fast`. The same names apply to `runs render`. Basic preparation can still limit source intermediates to 1080p.

Add `--create-album` to put the cut's pictures in an Immich album named after the film, with or without `--no-render`; videos go in as themselves, and `--photos-only` swaps each one for a still of the shot, stacked under its video in Immich. [Details](./runs.md#make-an-album-of-a-cut).

Use `--upload-to-immich --album "Memories"` to deliver the film to Immich. Without a flag, `generate` and `runs render` both follow `upload.enabled`; `--no-upload-to-immich` keeps one film local when it is on, and the flag always wins for that run; `upload.album_name` supplies the default album. Once delivery is confirmed, the app removes the local output and keeps the run record and Immich link. Leave upload off to keep the file locally.

The key must have the [read permissions](../../run/docker.md#the-api-key) before a cut starts. Upload permissions are optional. If the key cannot upload, tag or file the film into its album, generation still completes and prints the retained local path with the reason. The run page offers **Download film**. Missing `asset.delete` only keeps the previous version in Immich.

The [generated CLI reference](../../reference/cli-reference.md#generate) lists every flag. The [generation contract](../../reference/generation-contract.md) covers person expressions, accounts, title precedence, sharing, recipe hashes and timelines.
