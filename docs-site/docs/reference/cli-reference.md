---
title: CLI Reference (Auto-Generated)
sidebar_label: Reference
---

# CLI Reference

This page is auto-generated from the Click command definitions.
Run `make docs-cli` to regenerate.

## Global options

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--version` | boolean | false | Show the version and exit. |
| `--config`, `-c` | path | - | Path to config file |
| `--preset` | choice: `fast` | - | Config preset for this run: fast = CPU-only/NAS profile (1080p h264, medium quality, fast encoder preset, static title backgrounds). It changes nothing about what the editor reads. Anything you set explicitly wins |
| `--verbose`, `-v` | boolean | false | Log at DEBUG level. Shorthand for --log-level DEBUG |
| `--log-level` | choice: `DEBUG` \| `INFO` \| `WARNING` \| `ERROR` | - | Log level for this run (default: IMMICH_MEMORIES_LOG_LEVEL or INFO) |

## `auth`

The web UI's sign-in.

```bash
immich-memories auth [OPTIONS] COMMAND [ARGS]...
```

### `auth reset-password`

Make a new sign-in password, print it once, and sign every browser out.

For the password the server generated because none is configured. Only its hash is
kept. A password you set in auth.password is changed there instead.

```bash
immich-memories auth reset-password [OPTIONS]
```

## `auto`

Automation -- detect and generate memory candidates.

```bash
immich-memories auto [OPTIONS] COMMAND [ARGS]...
```

### `auto history`

Show recent auto-generated memories.

```bash
immich-memories auto history [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--limit` | integer | 10 | Number of entries to show |

### `auto install`

Install system-level scheduler (launchd/systemd/cron).

```bash
immich-memories auto install [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--hour` | integer range | 9 | Hour to run (0-23) |
| `--minute` | integer range | 0 | Minute to run (0-59) |
| `--cooldown` | integer | - | Cooldown hours between runs; default: automation.cooldown_hours at each run |
| `--uninstall` | boolean | false | Remove installed scheduler |
| `--show` | boolean | false | Show config without installing |
| `--force` | boolean | false | Schedule this install even when its checkout is a worktree or behind its upstream |

### `auto run`

Generate the chosen eligible candidate, or the highest-scoring one.

```bash
immich-memories auto run [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--candidate` | text | - | Exact memory_key from auto suggest --json |
| `--dry-run` | boolean | false | Show what would be generated |
| `--force` | boolean | false | Skip cooldown check |
| `--cooldown` | integer | - | Min hours since last auto-run |
| `--upload` | boolean | false | Upload to Immich |
| `--quiet` | boolean | false | One machine-readable line per decision, no progress display; -v adds log detail |

### `auto status`

Show durable automation and external scheduler state.

```bash
immich-memories auto status [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--json` | boolean | false | Machine-readable output |

### `auto suggest`

Show prioritized memory candidates.

```bash
immich-memories auto suggest [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--json` | boolean | false | Machine-readable output |
| `--limit` | integer | 10 | Max candidates to show |
| `--type` | text | - | Filter by memory type |

### `auto test-notification`

Send a test notification to verify Apprise URL configuration.

```bash
immich-memories auto test-notification [OPTIONS]
```

## `capabilities`

Show what this setup supports, what is missing, and whether films can generate music.

Connection and installation checks are labelled separately from real generation.
Saved settings and running model servers are left alone. Use --test-music after
unloading idle models if you want to test music with their memory freed.

```bash
immich-memories capabilities [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--test-music` | boolean | false | Generate 15 seconds with the music model films load on this host (ACE Music V1 Flash, else ACE-Step). |
| `--verify-local` | boolean | false | Verify configured owned reader and cached local audio with synthetic inputs; no full-film certification |
| `--json` | boolean | false | Print the report as JSON |

## `config`

Configure the Immich connection, or inspect where each setting comes from.

Without a subcommand this sets the Immich URL and API key, prompting for
them when no option is given. Settings saved here go to the database, below
environment variables and config.yaml, which this never writes. The API key
is a secret: saving it needs IMMICH_MEMORIES_SECRET_KEY.

```bash
immich-memories config [OPTIONS] [COMMAND] [ARGS]...
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--url`, `-u` | text | - | Immich server URL |
| `--api-key`, `-k` | text | - | Immich API key |
| `--show`, `-s` | boolean | false | Same as `config show` |

### `config move-to-db`

Move settings out of config.yaml into the database.

KEYS are runtime paths such as `llm.model` (no `advanced.` prefix). Each
value is saved to the database, then its line is removed from config.yaml,
so the UI can edit it. The rest of the file keeps its values and `${VAR}`
references but loses its comments; the old file is kept as config.yaml.bak.
Nothing moves without this command.

```bash
immich-memories config move-to-db [OPTIONS] KEYS...
```

**Arguments:**
- `keys` (text; required, repeatable)

### `config show`

Every setting with its value and source: env, file, database or default.

Secrets are masked. An env or file source names the variable or the
config.yaml key that sets it. Give key prefixes (`llm`, `immich.url`) to
show only those.

```bash
immich-memories config show [OPTIONS] [PREFIXES]...
```

**Arguments:**
- `prefixes` (text; optional, repeatable)

### `config test`

Check the Immich connection and the API version it resolves (read-only).

Every extra account under immich.accounts is checked too, one line each.

```bash
immich-memories config test [OPTIONS]
```

## `days-due`

Show which discovered days have an anniversary about now.

```bash
immich-memories days-due [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--on` | datetime | - | The date to look around (default today) |

## `days-export`

Write the special-days catalogue as JSON, for a backup or a hand edit.

```bash
immich-memories days-export [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--to` | file | - | Write to this file instead of standard output |

## `days-import`

Replace the special-days catalogue with a JSON file's.

Every record is kept as written, so an edited export comes back exactly. A file
whose records do not read as a catalogue changes nothing.

```bash
immich-memories days-import [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--from` | file | - | A JSON catalogue, as days-export writes it (required) |

## `discover-days`

Find days something happened on, and remember them for later.

Meant to run occasionally rather than per generation: the point of a
catalogue is a memory nobody asked for (five years to the day since
the wedding), and that needs the days found in advance.

Days inside a trip and holidays are skipped, since the trip and holiday
memories already tell those stories. A day is kept only when the library
knows what it was the occasion of: a close family birth or birthday from
the people registry, with that person on the day's pictures, or an event
its pictures show (most of them at one place, or away from home). With a model reader, an event is titled from
its pictures; without one, only births and birthdays can be named, and
each year keeps its strongest few.

Resumes by default: years already in the catalogue are not scanned
again, which matters for a command that runs for hours. --rescan
starts over.

--replace re-scans the years between --since and --until and replaces
their catalogue rows with the newly qualifying days. It says how many rows it
will replace before it starts, and it never touches a year outside the
period. Without a text model it judges births and birthdays only, so it keeps
the period's other rows as they were and says how many.

The catalogue lives in the store; `days-export` writes it to a file.

```bash
immich-memories discover-days [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--since` | integer | 2007 | First year to scan |
| `--until` | integer | current year | Last year to scan |
| `--also-skip` | text | - | Another holiday name or MM-DD to keep out, as the holidays are (repeatable) |
| `--rescan` | boolean | false | Start over, ignoring and replacing the existing catalogue |
| `--replace` | boolean | false | Re-scan --since..--until and replace every row those years already hold, dropping days that no longer qualify. Rows outside the period are kept, and so are the period's events when no text model can judge them again. |

## `feedback`

Mark what was wrong, or nice, in a film. Defaults to the latest film.

Without options it lists the film's shots and your marks. `report --feedback` prints
the marks as a text to share: no pictures, names, places or dates. Nothing is sent.

```bash
immich-memories feedback [OPTIONS] [RUN_ID]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--at` | text | - | A shot's number (7) or a film time (1:23) |
| `--what` | choice: `picture` \| `join` \| `group` \| `ramp` \| `map` \| `title` \| `music` \| `missing` | picture | What the mark is about; `missing` is something the film should have shown |
| `--because` | choice: `badly-cut` \| `looks-like-another` \| `nice` \| `not-in-film` \| `other` \| `should-be-in` \| `too-busy` \| `too-fast` \| `wrong` \| `wrong-moment` | - | Why. A picture: not-in-film, looks-like-another, badly-cut, wrong-moment, nice, other. Anything else: wrong, too-busy, too-fast, nice, other |
| `--note` | text |  | In your own words; stays here unless you include it |
| `--undo` | integer | - | Take back mark N |

**Arguments:**
- `run_id` (text; optional)

## `generate`

Generate a video compilation.

```text
Memory type presets:
  --memory-type season --season summer --year 2024
  --memory-type person_spotlight --person "Riley" --year 2024
  --memory-type multi_person --person "Riley" --person "Bob" --year 2024
  --memory-type multi_person --person "Riley" --person "Bob"   (no dates: from
      the first day both could be in a picture, read off their birth dates)
  --memory-type monthly_highlights --month 7 --year 2024
  --memory-type on_this_day
```

```text
Manual time period options:
  --year 2024                    Calendar year
  --year 2024 --birthday 02-07   Birthday-based year
  --start 2024-01-01 --end 2024-06-30   Custom range
  --start 2024-01-01 --period 6m        Period from start
```

```bash
immich-memories generate [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--year`, `-y` | integer | - | Year to generate video for (calendar year by default) |
| `--start` | text | - | Start date (YYYY-MM-DD) |
| `--end` | text | - | End date (use with --start) |
| `--period` | text | - | Period from start date (e.g., 6m, 1y, 2w) |
| `--birthday`, `-b` | text | - | Run the year from one birthday to the next; with --years-back, only the birthdays (reads Immich's birth date, or override with MM-DD, e.g. 03-15) |
| `--from-album` | text | - | Generate from an Immich album (name or ID) instead of a date range |
| `--subject` | text | - | With --from-album: what the album was curated for, in your words. Every picture then stands on that subject, a loaf in a bread album included, and every year the album holds gets a shot. Needs a model reader |
| `--ask` | text | - | Highly experimental: the film in a sentence, e.g. "our cat along the years". Read by the configured model reader against your prepared library; the translation is printed first. Needs tier: full |
| `--ask-trace` | file | - | With --ask: keep the translation (the trace, the pool counts, the rule preview, the verdict) in this JSON file, for a watcher such as the web client |
| `--person`, `-p` | text | - | Person name, or a UUID for exactly one person (repeatable) (repeatable) |
| `--people-expression` | text | - | Grouped people condition, e.g. ("Person A" OR "Person B") AND "Person C". Use exact library names; read per picture: every named person must be recognised on the same picture, not just somewhere nearby. |
| `--group` | text | - | A label saved with `people group add`, resolved like --people-expression (mutually exclusive with it, --person and --person-match) |
| `--person-match` | choice: `and` \| `or` | and | With several --person values, require everyone recognised on the same picture (and) or accept any named person on it (or) |
| `--accounts` | text | - | Immich accounts the film reads, comma-separated: primary plus names under immich.accounts, e.g. primary,partner. Default: the primary alone |
| `--memory-type` | choice: `year_in_review` \| `season` \| `person_spotlight` \| `multi_person` \| `monthly_highlights` \| `on_this_day` \| `album` \| `trip` \| `holiday` \| `special_day` | - | Memory type preset (album takes its pool from --from-album) |
| `--holiday` | text | - | Holiday name or MM-DD (use with --memory-type holiday) |
| `--season` | choice: `spring` \| `summer` \| `fall` \| `autumn` \| `winter` | - | Season (use with --memory-type season) |
| `--month` | integer | - | Month 1-12 (with --year, generates that month; selects trip by month) |
| `--hemisphere` | choice: `north` \| `south` | north | Hemisphere for season calculation |
| `--duration`, `-d` | integer | - | Target duration in seconds (default: fitted to the material the period holds) |
| `--short-form` | choice: `15` \| `30` \| `60` \| `90` | - | Short-form preset: sets the duration and makes the video vertical |
| `--orientation` | choice: `landscape` \| `portrait` \| `square` \| `auto` | auto | Output orientation (default: output.orientation, auto follows the pictures) |
| `--scale-mode`, `-s` | choice: `blur` \| `fit` \| `faces` \| `crop` \| `auto` | - | How a picture of another shape fills the frame: blurred background, black bars, a photo that fills the screen around the people in it, a photo cropped around its faces, or crop when it has faces (default: from config; with nothing there, faces when effects are on, and blur when they are off) |
| `--fade-color` | choice: `blur` \| `white` \| `black` | - | What titles and cards fade through (default: title_screens.fade_color) |
| `--transition`, `-t` | choice: `smart` \| `cut` \| `crossfade` \| `dip` \| `none` | - | How shots join: smart cuts inside a moment, fades between moments and dips to the fade colour at chapters (default: config value; with nothing written there, straight cuts and a few drawn joins when effects are on, smart when they are off; none is deprecated, use cut) |
| `--resolution`, `-r` | choice: `auto` \| `4k` \| `1080p` \| `720p` | - | Output resolution (default: config value, 'auto' to match source clips) |
| `--music-volume` | float | 1.0 | Music volume 0.0-1.0 (default: 1.0); clips with sound lower it by themselves |
| `--format` | choice: `mp4` \| `h265` \| `prores` | - | Output format override (default: config value) |
| `--quality`, `-q` | choice: `high` \| `medium` \| `low` | - | Output quality: high, medium (balanced), low (fast); default: from config |
| `--output`, `-o`, `-O` | path | - | Output file path. The run writes it inside its own directory and adds a recipe hash to the name; each rerun gets a new run directory |
| `--music`, `-m` | text | - | Music: path to audio file, 'auto' to choose as configured, 'recordings' to play the music recorded in the videos all through (one song if there is too little of it), 'song' for one song, or omit for default behavior |
| `--no-music` | boolean | false | Disable all music (skip both provided files and AI generation) |
| `--original-audio`, `--no-original-audio` | boolean | true | Keep recordings from videos and Live Photos (default: on); off leaves only music |
| `--dry-run` | boolean | false | Discover inputs and show preparation needs without selection or generation |
| `--no-render` | boolean | false | Run story-first selection and its audience and media checks, then stop before encoding. Unlike --dry-run, this picks the clips it would actually ship |
| `--trace-selection` | file | - | Write a stage-by-stage report of how the clips were chosen |
| `--include` | text | - | Keep this picture in the cut even if the editor would drop it (repeatable) (repeatable) |
| `--exclude` | text | - | Leave this picture out of the cut (repeatable) (repeatable) |
| `--sharing` | choice: `just-us` \| `family` \| `shareable` | - | Who the film is for: just-us (the household), family (default: defaults.sharing) or shareable (anyone) |
| `--upload-to-immich`, `--no-upload-to-immich` | boolean | - | Upload the film to Immich, or keep it local for this run (default: upload.enabled) |
| `--album` | text | - | Immich album name for uploaded video |
| `--create-album` | boolean | false | Make an Immich album of the cut's pictures, with or without --no-render; an uploaded film goes in next to them |
| `--photos-only` | boolean | false | With --create-album: photos only, for frames that can't play video; each video goes in as a still, stacked under it in Immich |
| `--add-date`, `--no-add-date` | boolean | - | Caption each clip with its date (default: defaults.add_date, on) |
| `--add-place`, `--no-add-place` | boolean | - | Caption each clip with its place (default: defaults.add_place, on) |
| `--keep-intermediates` | boolean | false | Keep intermediate files for debugging |
| `--privacy-mode` | boolean | false | Demo mode: blur every clip frame, scramble the audio, fake the person names |
| `--title` | text | - | Override video title text |
| `--llm-title`, `--no-llm-title` | boolean | - | Experimental, off by default (title_screens.llm_titles): --llm-title lets the configured reader name a special day or a trip and write the film's summary for this run; --no-llm-title keeps the app's own title and no summary. Period, people, birthday, holiday and on-this-day films always get the app's title, an album film its album's name (--title still wins) |
| `--subtitle` | text | - | Override video subtitle text |
| `--themes`, `--no-themes` | boolean | - | Let this film stop now and then at a subject its pictures keep coming back to, or run by date from end to end (default: effects.themes). Needs effects.enabled |
| `--include-live-photos`, `--no-live-photos` | boolean | - | Include Live Photo clips: one plays as motion when its clip (merged when burst-captured) lasts at least 2.5 s and moves |
| `--include-photos`, `--no-photos` | boolean | - | Include photos as animated Ken Burns clips (blur background, face-aware pan) |
| `--allow-unfinished-period` | boolean | false | Make this one film of a period that is not over yet (this year, this month, an --end still ahead); it ends today. Without it such a film is refused until 3 days after the period ends. Never set by automation |
| `--accept-any-provenance` | boolean | false | Keep forwarded and re-encoded media for this memory; date, person, privacy, and Live Photo boundaries still apply |
| `--photo-duration` | float | - | Duration per photo clip in seconds (default: 4.0) |
| `--trip-index` | integer | - | Select a specific trip by index (use with --memory-type trip) |
| `--all-trips` | boolean | false | Generate a video for every detected trip (use with --memory-type trip) |
| `--years-back` | integer | - | Years before the film's year to look back for on_this_day or holiday; with --birthday, makes the birthdays film: each birthday ±1 day, not the year |
| `--near-date` | text | - | Select trip closest to this date (YYYY-MM-DD, use with --memory-type trip) |
| `--event-id` | text | - | Exact catalogue event ID (use with --memory-type special_day and --day) |
| `--day` | datetime | - | The day this memory is about (YYYY-MM-DD). With --memory-type special_day it names a catalogued day, whose title comes from the catalogue rather than from here (`immich-memories days-due` lists them). With --memory-type on_this_day it is the anniversary to look back from, so the cut is reproducible; without it, today |
| `--quiet` | boolean | false | Silence the live progress display and print log lines instead (cron, logs); -v sets the log level |

## `hardware`

Show hardware acceleration information.

```bash
immich-memories hardware [OPTIONS]
```

## `models`

Fetch the pinned model artifacts selection needs.

```bash
immich-memories models [OPTIONS] COMMAND [ARGS]...
```

### `models fetch`

Download every pinned model artifact a first cut needs, in one command.

```bash
immich-memories models fetch [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--force` | boolean | false | Re-download even when the file is already right |
| `--detectors`, `--no-detectors` | boolean | - | Fetch detector models (default: gpu/full only); --detectors also fetches on basic |
| `--laya` | boolean | false | Fetch the Laya audience checkpoint even on the basic tier (gpu and full fetch it anyway) |

## `music`

Music and audio commands.

```bash
immich-memories music [OPTIONS] COMMAND [ARGS]...
```

### `music add`

Add background music to a video with automatic ducking.

Without a music file, picks a track from your library by --mood (calm when
absent). No frame of the video is sent to any model.
Music volume is automatically lowered when speech/sounds are detected.

```bash
immich-memories music add [OPTIONS] VIDEO_PATH OUTPUT_PATH
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--music`, `-m` | path | - | Music file (auto-select if not provided) |
| `--mood` | text | - | Override mood for music selection |
| `--genre`, `-g` | text | - | Override genre for music selection |
| `--volume`, `-v` | float | -6.0 | Music volume in dB |
| `--fade-in` | float | 2.0 | Fade in duration in seconds |
| `--fade-out` | float | 3.0 | Fade out duration in seconds |

**Arguments:**
- `video_path` (path; required)
- `output_path` (path; required)

### `music preview`

Generate the music this cut would get, from its own timeline and mood, before rendering.

The track it prints renders with `runs render RUN --music PATH`.

```bash
immich-memories music preview [OPTIONS] [RUN_ID]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--out` | directory | - | Where to write the track (default: the cache, beside the run) |
| `--progress-file` | file | - | Keep generation progress in this JSON file, for a watcher such as the web client |

**Arguments:**
- `run_id` (text; optional)

### `music search`

Search for music in local library.

```bash
immich-memories music search [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--mood`, `-m` | text | - | Mood (happy, calm, energetic, etc.) |
| `--genre`, `-g` | text | - | Genre (acoustic, electronic, cinematic, etc.) |
| `--tempo`, `-t` | choice: `slow` \| `medium` \| `fast` | - | Tempo |
| `--min-duration` | float | 60 | Minimum duration in seconds |
| `--limit`, `-n` | integer | 10 | Number of results |

## `people`

Who is in this library, and who they are to each other.

Called on its own this still lists the people Immich knows, which is
what `immich-memories people` has always done.

```bash
immich-memories people [OPTIONS] [COMMAND] [ARGS]...
```

### `people bind`

Say that one person has this id in another Immich account.

PERSON is a store person id or a name exactly one person carries. The
binding only adds the id: the name, birth date and everything you
confirmed stay as they are. An id somebody else holds is refused,
never merged, and binding the same id again changes nothing.

```bash
immich-memories people bind [OPTIONS] PERSON
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--account` | text | - | The account that reads the id: primary, or an extra account's name (required) |
| `--id` | text | - | The person's id as that account's Immich knows them (required) |

**Arguments:**
- `person` (text; required)

### `people export`

Write the people registry out as YAML, in the shape people.yaml had.

The file holds names and birth dates, so it is created readable by you
alone. Edit it and bring it back with `people import`.

```bash
immich-memories people export [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--to` | file | - | Write the YAML here instead of to standard output |

### `people group`

Saved people expressions `generate --group` can reuse.

```bash
immich-memories people group [OPTIONS] COMMAND [ARGS]...
```

#### `people group add`

Save EXPRESSION under LABEL, in the --people-expression grammar.

EXPRESSION's leaves are canonical person ids : the ids `people show`
lists : not names, e.g. ("id-alex" OR "id-sam") AND "id-kit". LABEL
must not already be in use.

```bash
immich-memories people group add [OPTIONS] LABEL EXPRESSION
```

**Arguments:**
- `label` (text; required)
- `expression` (text; required)

#### `people group list`

List every saved group and its expression.

```bash
immich-memories people group list [OPTIONS]
```

#### `people group rm`

Remove a saved group. Never touches the people it names.

```bash
immich-memories people group rm [OPTIONS] LABEL
```

**Arguments:**
- `label` (text; required)

### `people import`

Replace the people registry with a YAML file, keeping every id as written.

The whole file is checked first; if any person in it is malformed,
nothing is written and every problem is listed. A registry that already
holds people is only overwritten with --replace.

```bash
immich-memories people import [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--from` | file | - | A YAML file written by `people export` (or an old people.yaml) (required) |
| `--replace` | boolean | false | Overwrite a registry that already holds people |

### `people owner`

Say whose library an Immich account is, or print the current answer.

PERSON is a store person id or a name exactly one person carries. A scan only
guesses the owner (you told it, the account's name matched, or the longest span);
what you say here beats every guess and no scan changes it. Roles the registry
derived from the old owner are cleared and worked out again from the new one.

```bash
immich-memories people owner [OPTIONS] [PERSON]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--account` | text | primary | The Immich account whose owner this is: primary, or an extra account's name |
| `--nobody` | boolean | false | Nobody in this library owns it, as with a shared family account |

**Arguments:**
- `person` (text; optional)

### `people scan`

Build or refresh the people registry from Immich.

Reads every named person's count and month curve, then asks about each
remaining pair to find who appears with whom. Nothing here looks at a
pixel and nothing here asks you a question: the library's own
distribution is the whole input.

Safe to re-run: everything you confirmed is copied through untouched,
and preferred to this pass's reading forever after.

```bash
immich-memories people scan [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--min-assets` | integer | - | Pictures a named person needs before the graph has an opinion [default: a tenth of the most-pictured person's, between 5 and 25] |
| `--owner` | text | - | The name of the person whose library this is, if the account does not say |

### `people show`

Print the people registry: what the last scan read and what you confirmed.

```bash
immich-memories people show [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--closeness` | choice: `inner` \| `recurring` \| `episodic` \| `event` | - | Show only the people at one closeness: inner, recurring, episodic or event |

## `pictures`

Your own word on a picture: clear its hold, or never use it.

Every tier reads it, in every later cut. Find the asset id at the end of the picture's Immich URL: /photos/ASSET_ID.

```bash
immich-memories pictures [OPTIONS] COMMAND [ARGS]...
```

### `pictures clear-hold`

Clear this one picture's hold for a level, after you've looked at it yourself.

```bash
immich-memories pictures clear-hold [OPTIONS] ASSET_ID
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--level` | choice: `anyone` \| `family` \| `just-us` | - | The widest film it may play in; asked when not given (--yes: family) |
| `--yes` | boolean | false | Clear it without asking |

**Arguments:**
- `asset_id` (text; required)

### `pictures list`

Every picture you cleared or will never use.

```bash
immich-memories pictures list [OPTIONS]
```

### `pictures never-use`

Keep this picture out of every film from now on.

```bash
immich-memories pictures never-use [OPTIONS] ASSET_ID
```

**Arguments:**
- `asset_id` (text; required)

### `pictures show`

What holds this picture, and what you decided.

```bash
immich-memories pictures show [OPTIONS] ASSET_ID
```

**Arguments:**
- `asset_id` (text; required)

### `pictures undo`

Forget what you decided about this picture: the app's own holds apply again.

```bash
immich-memories pictures undo [OPTIONS] ASSET_ID
```

**Arguments:**
- `asset_id` (text; required)

## `preflight`

Run preflight checks to validate all provider connections.

```text
Checks:
- Immich server connection and API key, and each extra account
- LLM availability (Ollama or OpenAI-compatible)
- Title rendering (GPU or PIL fallback)
- Pinned DINOv2 encoder export (presence and digest)
- Caption endpoint (advertises the accepted alias)
- Configured paths that are not on this host
- Notification delivery health
- Hardware acceleration
```

```bash
immich-memories preflight [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--verbose`, `-v` | boolean | false | Show detailed output |

## `prepare`

Prepare a scope's annotations, print what each producer cost, and stop.

```bash
# No selection and no render happen. Preparation is banked per picture, so
# a scope prepared today is free for every later cut:
  immich-memories prepare --year 2024 --month 6
  immich-memories prepare --start 2024-01-01 --period 1y
#
# --overviews goes one step further and banks what each month was about,
# which a cut of that month then reads instead of working it out again:
  immich-memories prepare --year 2024 --month 6 --overviews
#
# --library prepares what the daily run prepares after its film: every
# picture not prepared yet, newest first, until --hours run out, and each
# month's readings when a model reader is configured:
  immich-memories prepare --library --hours 2
```

```bash
immich-memories prepare [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--year`, `-y` | integer | - | Calendar year to prepare |
| `--month` | integer | - | Month 1-12, with --year: one month at a time |
| `--start` | text | - | Start date (YYYY-MM-DD) |
| `--end` | text | - | End date (use with --start) |
| `--period` | text | - | Period from the start date (e.g. 6m, 1y, 2w) |
| `--overviews` | boolean | false | Also bank each month's episode readings and the account the model polish reads |
| `--library` | boolean | false | The whole library, newest unprepared pictures first, until --hours run out |
| `--hours` | float range | - | With --library: stop after this many hours (default: automation.prepare_hours) |
| `--library-size` | integer | 1000 | Project the measured rate onto a library of this many pictures |

## `report`

Print a privacy-safe GitHub issue report. Defaults to the latest run.

Logs are included. Review the report before sharing it. Nothing is sent.

```bash
immich-memories report [OPTIONS] [RUN_ID]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--json` | boolean | false | Print the redacted report as JSON |
| `--bundle` | file | - | Write the full redacted report to a ZIP file |
| `--include-flagged-captions` | boolean | false | Include captions and reasons of flagged free-text photos; review before sharing |
| `--wrong` | text | - | Mark a photo of a free-text film as wrong (repeatable); kept on the run (repeatable) |
| `--missing` | text | - | Say what a free-text film is missing; kept on the run and checked against it |
| `--feedback` | boolean | false | Print only what you marked with `feedback`, short enough for a chat |
| `--include-notes` | boolean | false | Include the notes on your marks as you typed them; review before sharing |

**Arguments:**
- `run_id` (text; optional)

## `runs`

Browse and manage pipeline run history.

```bash
immich-memories runs [OPTIONS] COMMAND [ARGS]...
```

### `runs album`

Make an Immich album of RUN_ID's cut: the pictures it picked, and its film once uploaded.

`runs story RUN_ID` reads the cut first. The album is named after the film's title and
kept on the run: running this again adds to the same album, and only what is new goes
in. An album of your own with the same name is never touched, and the pictures stay
free for every later film and album. With --photos-only each video becomes one still,
uploaded once and stacked under its video.

```bash
immich-memories runs album [OPTIONS] RUN_ID
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--photos-only` | boolean | false | Photos only, for frames that can't play video: each video goes in as a still, stacked under it in Immich |

**Arguments:**
- `run_id` (text; required)

### `runs delete`

Delete a run and optionally its output files.

Examples:

```bash
# Delete run and its output
immich-memories runs delete 20260105_143052_a7b3
```

```bash
# Delete run but keep the video
immich-memories runs delete 20260105_143052_a7b3 --keep-output
```

```bash
immich-memories runs delete [OPTIONS] RUN_ID
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--keep-output` | boolean | false | Keep the output video file |
| `--yes` | boolean | false | Confirm the action without prompting. |

**Arguments:**
- `run_id` (text; required)

### `runs label`

Write RUN_ID's description and tags to its film in Immich again.

Nothing is rendered or uploaded: the label is rebuilt from the stored run and written to
the asset the run was delivered as, by the same write-and-settle steps as the upload. The
app's own tags the current label no longer has (version, generated-on, type, year, story)
are removed; a tag outside those kinds is never touched. A film whose label already
matches is left alone and reported as unchanged. A film gone from Immich, or a key without
the tag and asset-update rights, is reported and nothing is written.

Give a RUN_ID, or --all for every delivered run.

```bash
immich-memories runs label [OPTIONS] [RUN_ID]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--all` | boolean | false | Re-label every run delivered to Immich |

**Arguments:**
- `run_id` (text; optional)

### `runs list`

List recent pipeline runs.

Examples:

```bash
# List recent runs
immich-memories runs list
```

```bash
# Filter by person
immich-memories runs list --person "John"
```

```bash
# Show only failed runs
immich-memories runs list --status failed
```

```bash
immich-memories runs list [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--limit`, `-n` | integer | 20 | Number of runs to show |
| `--person`, `-p` | text | - | Filter by person name |
| `--status`, `-s` | choice: `completed` \| `failed` \| `running` \| `cancelled` \| `interrupted` | - | Filter by status |

### `runs render`

Render a finished cut, or one of its saved revisions, through the same engine as generate.

With no RUN_ID the most recent completed run is rendered. Revisions are the ones the web
client saved (`--revision 2`); without one, the cut renders as it was chosen.

```bash
immich-memories runs render [OPTIONS] [RUN_ID]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--revision` | integer | - | Render this saved revision of the cut |
| `--title` | text | - | Title card text (default: as generate decides) |
| `--subtitle` | text | - | Title card subtitle |
| `--llm-title`, `--no-llm-title` | boolean | - | Title the film again instead of keeping the cut's title: a period, people, birthday, holiday or on-this-day film from its facts, any other film by the model (experimental). --no-llm-title titles it again without the model |
| `--transition` | choice: `smart` \| `crossfade` \| `cut` \| `dip` \| `none` | - | How shots join (default: saved cut; none is deprecated, use cut) |
| `--fade-color` | choice: `blur` \| `white` \| `black` | - | What titles and cards fade through (default: title_screens.fade_color) |
| `--title-style` | choice: `auto` \| `random` \| `modern_warm` \| `elegant_minimal` \| `vintage_charm` \| `playful_bright` \| `soft_romantic` | - | Title style for this render (default: title_screens.style_mode) |
| `--resolution` | choice: `auto` \| `4k` \| `1080p` \| `720p` | - | Output resolution (default: from config) |
| `--orientation` | choice: `landscape` \| `portrait` \| `square` \| `auto` | - | Output orientation (default: auto, follows the saved cut) |
| `--scale-mode` | choice: `blur` \| `fit` \| `faces` \| `crop` \| `auto` | - | How a picture of another shape fills the frame: blurred background, black bars, a photo that fills the screen around the people in it, a photo cropped around its faces, or crop when it has faces (default: from config; with nothing there, as the cut was made) |
| `--format` | choice: `mp4` \| `h265` \| `prores` | - | Output format override, as generate takes it (default: config value) |
| `--quality` | choice: `high` \| `medium` \| `low` | - | Output quality: high, medium (balanced), low (fast); default: from config |
| `--music` | text | - | A track to use, 'auto' to choose as configured, 'recordings' for the music recorded there, or 'song' for one song |
| `--no-music` | boolean | false | Render without a music track |
| `--original-audio`, `--no-original-audio` | boolean | true | Keep recordings from videos and Live Photos (default: on); off leaves only music |
| `--music-volume` | float | 1.0 | Music volume from 0.0 to 1.0 |
| `--add-date`, `--no-add-date` | boolean | - | Caption each clip with its date (default: defaults.add_date, on) |
| `--add-place`, `--no-add-place` | boolean | - | Caption each clip with its place (default: defaults.add_place, on) |
| `--privacy-mode` | boolean | false | Demo mode: blur every clip frame, scramble the audio, fake the person names |
| `--upload-to-immich`, `--no-upload-to-immich` | boolean | - | Upload the film to Immich after rendering, or keep it local for this run (default: upload.enabled) |
| `--album` | text | - | Immich album for the upload |
| `--allow-unfinished-period` | boolean | false | Render this run although its period is not over yet; asked again on every render, never kept with the run |
| `--progress-file` | file | - | Keep the render's progress in this JSON file, for a watcher such as the web client |

**Arguments:**
- `run_id` (text; optional)

### `runs show`

Show detailed information about a specific run.

Example:
    immich-memories runs show 20260105_143052_a7b3

```bash
immich-memories runs show [OPTIONS] RUN_ID
```

**Arguments:**
- `run_id` (text; required)

### `runs stats`

Show aggregate statistics across all runs.

```bash
immich-memories runs stats [OPTIONS]
```

### `runs storage`

Report configured output and cache storage without changing it.

```bash
immich-memories runs storage [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--json` | boolean | false | Machine-readable output |

### `runs story`

Print the cut of a run in the order it plays: day, kind, length, story, reason.

With no RUN_ID the most recent completed run is read. A run id prefix
works, and so does the path of an attempt directory.

```bash
immich-memories runs story [OPTIONS] [RUN_ID]
```

**Arguments:**
- `run_id` (text; optional)

### `runs upload`

Upload RUN_ID's finished film to Immich, as it is on disk.

RUN_ID is the render run's id (`runs list` shows it; it ends the film's folder name):
the run that holds the film, not the cut it was rendered from. Nothing is rendered again. The key
needs the same upload scope the render-time option checks, and a cut never rendered
or a film removed from disk is refused. Once Immich confirms the upload, the local film
is removed, as automation does; a failed or incomplete upload keeps it.

```bash
immich-memories runs upload [OPTIONS] RUN_ID
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--album` | text | - | Immich album for the upload |

**Arguments:**
- `run_id` (text; required)

### `runs why`

Say what a run decided about one picture: where it passed, where it was dropped, and why.

```bash
immich-memories runs why [OPTIONS] ASSET_ID
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--run` | text | - | Run id or prefix (default: latest) |

**Arguments:**
- `asset_id` (text; required)

## `store`

The database that holds your decisions, model answers, run history and settings.

SQLite at ~/.immich-memories/store.db unless IMMICH_MEMORIES_DATABASE_URL (or
`database.url`) names another one. Stop the app before `restore`.

```bash
immich-memories store [OPTIONS] COMMAND [ARGS]...
```

### `store backup`

Write a consistent backup while the app runs, with a manifest beside it.

SQLite: VACUUM INTO. PostgreSQL: pg_dump of the schema in custom format, which needs
the PostgreSQL client tools on PATH.

```bash
immich-memories store backup [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--to` | file | - | The backup file (default: ~/.immich-memories/backups/store-UTCTIME.db, .dump on PostgreSQL) |

### `store copy`

Copy every table into another store: SQLite to PostgreSQL, or back.

The target is migrated first, and every table's row count and content digest are
compared afterwards. Point IMMICH_MEMORIES_DATABASE_URL at the target to switch.

```bash
immich-memories store copy [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--to` | text | - | The database URL to copy into (required) |
| `--schema` | text | - | The PostgreSQL schema to copy into (default: the configured one) |
| `--force` | boolean | false | Empty a target that already holds rows |

### `store facts`

Inspect detector compatibility and plan selective refreshes.

```bash
immich-memories store facts [OPTIONS] COMMAND [ARGS]...
```

#### `store facts migrate`

Carry compatible Marqo still facts forward without inference; keep old versions.

```bash
immich-memories store facts migrate [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--apply` | boolean | false | Apply the compatible migration; default only reports it |
| `--json` | boolean | false | Print the migration report as JSON |

#### `store facts refresh`

Plan a selective detector refresh; --apply removes only those facts, all versions.

Stop preparation workers first. Run prepare for the affected scope afterwards.
Captions, pixel measurements, other detectors and owner decisions stay banked.

```bash
immich-memories store facts refresh [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--head` | text | - | Detector to refresh; repeat for multiple heads (required, repeatable) |
| `--asset` | text | - | Asset ID to refresh; repeat for multiple assets (required, repeatable) |
| `--apply` | boolean | false | Forget the selected facts; default only reports them |
| `--json` | boolean | false | Print the selected refresh as JSON |

#### `store facts status`

Show banked producer versions; an app upgrade alone does not invalidate them.

```bash
immich-memories store facts status [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--json` | boolean | false | Print machine-readable compatibility counts |

### `store import`

Bring the files the app used before the store into it.

Safe to run again: a record the store holds is never replaced, and an importer
whose files have not changed since it last completed is skipped. An interrupted
import finishes where it stopped.

```bash
immich-memories store import [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--from` | directory | - | The directory holding the legacy files (default: IMMICH_MEMORIES_IMPORT_FROM, then database.import_from, then ~/.immich-memories). They are only read, never changed |
| `--verify` | boolean | false | Afterwards, check that every legacy record is in the store with equal values; exit 1 on any difference |

### `store migrate`

Upgrade the store to this app's schema without starting a film.

An unreleased build upgrades an existing store only with this command.

```bash
immich-memories store migrate [OPTIONS]
```

### `store restore`

Replace the store with a backup, migrate it to head and check its row counts.

Stop the app first: a restore cannot reach another process's connections.

```bash
immich-memories store restore [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--from` | file | - | A file `store backup` wrote; its manifest must sit beside it (required) |
| `--force` | boolean | false | Replace a store that already holds rows |

### `store status`

Backend, URL, schema, revision, import record, row counts and size.

```bash
immich-memories store status [OPTIONS]
```

## `survey`

The anonymous user survey: its link, and how to stop being invited.

Nothing is sent from here. The link is printed, and opened only with --open.

```bash
immich-memories survey [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--open` | boolean | false | Open the survey in your browser |
| `--never` | boolean | false | Never invite me to a survey again |
| `--status` | boolean | false | Say what this install did with the invitation |

## `titles`

Title screen generation and testing commands.

```bash
immich-memories titles [OPTIONS] COMMAND [ARGS]...
```

### `titles fonts`

Manage title screen fonts.

Five OFL-1.1 families and Noto Sans (Latin, Greek, Cyrillic, Vietnamese)
ship inside the wheel. `--install` adds the Noto faces for every other
script a title can hold (Arabic, Hebrew, Indic, Thai, CJK and more) from
raw.githubusercontent.com, or cdn.jsdelivr.net when that host is busy or
unreachable, each file checked against a pinned SHA-256.
It is the only step that downloads a font; a render never does. The
Docker image runs it at build time.

```bash
immich-memories titles fonts [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--install` | boolean | false | Download the pinned Noto script fonts (about 43 MB, most of it CJK) |
| `--clear` | boolean | false | Clear ~/.immich-memories/fonts |
| `--list` | boolean | false | List title fonts (the default) |

### `titles test`

Generate a test title screen to preview styles.

Examples:

```bash
# Simple year title
immich-memories titles test --year 2024
```

```bash
# Birthday title with person name
immich-memories titles test --birthday-age 1 --person "Emma"
```

```bash
# Month divider
immich-memories titles test --month 6 --year 2024 --type month
```

```bash
# Portrait orientation (for social media)
immich-memories titles test --year 2024 --orientation portrait
```

```bash
# French locale with specific style
immich-memories titles test --year 2024 --locale fr --style vintage_charm
```

```bash
immich-memories titles test [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--year`, `-y` | integer | - | Year for title screen (e.g., 2024) |
| `--birthday-age` | integer | - | Age for birthday title (e.g., 1 for '1st Year') |
| `--person`, `-p` | text | - | Person name for subtitle |
| `--month`, `-m` | integer | - | Month for month divider (1-12) |
| `--orientation` | choice: `landscape` \| `portrait` \| `square` | landscape | Output orientation |
| `--resolution`, `-r` | choice: `720p` \| `1080p` \| `4k` | 1080p | Output resolution |
| `--locale`, `-l` | choice: `en` \| `fr` \| `nl` \| `de` \| `es` \| `it` \| `pt-BR` \| `pt-PT` \| `pl` \| `cs` \| `sv` \| `ru` \| `ja` \| `zh-Hans` \| `ko` | en | Language |
| `--style`, `-s` | choice: `modern_warm` \| `elegant_minimal` \| `vintage_charm` \| `playful_bright` \| `soft_romantic` \| `random` | random | Visual style |
| `--output`, `-o`, `-O` | path | - | Output file path |
| `--type` | choice: `title` \| `month` \| `ending` | title | Screen type |
| `--no-animated-background` | boolean | false | Disable animated backgrounds (static gradient) |

## `tracks`

Recorded tracks (GPX, TCX, FIT) from a watch, a bike computer or a phone.

Files stay in the `tracks` folder beside your config, unchanged. Copying them there by hand does the same as `tracks add`. The setting `tracks.folders` names more folders, which the app only reads.

```bash
immich-memories tracks [OPTIONS] COMMAND [ARGS]...
```

### `tracks add`

Copy GPX, TCX or FIT files into the app's folder.

Give files, folders or zip files, as many as you like: one that can't be used never stops the others, and one already there is not added again. Exits 1 when some could not be used.

```bash
immich-memories tracks add [OPTIONS] FILES...
```

**Arguments:**
- `files` (path; required, repeatable)

### `tracks list`

List the track files of every folder, and the ones that can't be read.

New files are read first, for a few seconds at most.

```bash
immich-memories tracks list [OPTIONS]
```

### `tracks scan`

Look for new, changed and deleted track files now, and read them all.

The web app does this by itself every few minutes. Run it by hand, or on a schedule, where no web app runs. Exits 75 when another scan is running.

```bash
immich-memories tracks scan [OPTIONS]
```

## `ui`

Launch the web client: make, review, refine and render memories in the browser.

```bash
immich-memories ui [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--port`, `-p` | integer | - | Port to run the UI on (default: config or 8080) |
| `--host`, `-h` | text | - | Host to bind to (default: config or 127.0.0.1). -h is --host here; use --help for help |
| `--reload`, `--no-reload` | boolean | false | Enable hot reload (for development only) |

## `version`

Print the running version, and with --check say whether a newer release is out.

```bash
immich-memories version [OPTIONS]
```

| Flag | Type | Default | Description |
| --- | --- | --- | --- |
| `--check` | boolean | false | Ask GitHub whether a newer release is out. One anonymous request; nothing about this install is sent |

## `years`

List years with pictures or videos.

```bash
immich-memories years [OPTIONS]
```
