---
title: Automatic films
description: Let the app choose and make one worthwhile memory film each day.
---

import ThemedScreenshot from '@site/src/components/ThemedScreenshot';

# Automatic films

`immich-memories auto run` is the single daily entry point. It chooses one memory worth making today: a recent trip, a birthday, last month's highlights or a year you have not cut yet. If nothing qualifies, it skips the day.

For a TV, pick **Landscape** under **Settings → Output → Orientation**. The daily run uses
that setting too. Leave it on **Auto** to let each film's pictures decide.

Make and review a few films manually first. Set [home and people](../get-started/who-is-who.md), then check **Suggestions** to see what it would choose.

<Diagram name="seq-scheduled-run" headline="Once a day it checks what's due and makes one film at most." />

## Docker: switch on the built-in timer

If your manual film completed, its required models are ready. Otherwise, finish
[the first-film walkthrough](../get-started/first-film.mdx) before enabling the timer.

In `docker-compose.yml`, add these two lines under the app's `environment:` block:

```yaml
IMMICH_MEMORIES_AUTOMATION__ENABLED: "true"
IMMICH_MEMORIES_AUTOMATION__DAILY_AT: "09:00"
```

Change the time there, then recreate the container:

```bash
docker compose up -d
```

The time uses the container's timezone (`TZ`). Upload is a separate choice: `upload.enabled: true` turns on delivery for manual and automatic films alike, and `upload.album_name` names the one destination album. An uploaded film carries its title as its Immich description and is tagged with the release that made it and the day; `upload.film_tags: true` also tags it with its type, years and stories. Leave `upload.enabled` false to keep films on disk. A key missing an upload permission still gets a completed film, kept locally with the reason named; [upload permissions and retries](../reference/automation-contract.md#docker-switch-on-the-built-in-timer) covers what happens next.

`upload.film_date` places an uploaded film in your timeline, by what it is about or by when it was made:

```yaml
upload:
  film_date: logical  # the default; created = the day the film was made
```

| Film, made on 3 January 2027 | `logical` | `created` |
|---|---|---|
| December 2026 | 31 December 2026 | 3 January 2027 |
| On This Day, 3 January | 3 January 2027 | 3 January 2027 |
| A trip from 12 to 31 July 2025 | 31 July 2025 | 3 January 2027 |

Or omit those Compose lines and save **Settings > Automation > enabled** and
**daily_at**. Settings also holds the other automation options; file and environment values win.

## Bare metal: auto install

```bash
immich-memories auto install --hour 9
```

This writes a user timer on macOS or Linux and prints its activation command. Run **Activate:** to start it; installation alone does not activate the schedule. On headless Linux, run `loginctl enable-linger "$USER"` so the timer survives logout. Run **Deactivate:** before `auto install --uninstall`, which only deletes files. Scheduled jobs do not inherit your interactive shell's credentials: keep them in the configuration. A scheduled run keeps its history and logs with the config it was installed with, [same as the store](../run/config-file.md#where-the-store-and-logs-live), so another `--config` keeps its own history. The managed timer is shared by that operating-system user: installing another config replaces the existing schedule. On macOS, `auto install` also re-enables the job's launchd label if an earlier `launchctl disable` left it off. [Scheduler details](../reference/automation-contract.md#bare-metal-auto-install) cover the launcher, environment and missed runs.

**On a Mac with Immich on your network, allow Local Network for the interpreter.** macOS blocks a program's connections to your LAN until it is allowed, and the permission belongs to the resolved Python the job runs, not to Terminal. A launchd job at 03:00 has nobody to answer a prompt, so the default is no and the run fails with `No route to host`. `auto install` checks it through launchd itself (a temporary agent that only pings Immich). Run it at the Mac so you can click **Allow** if macOS asks, then run `auto install` again. A failed check alone does not prove a permission denial: check the config, key and server connection too. `auto status` tells you when an upgrade moved the interpreter, which brings the question back. [macOS and an Immich on your network](../run/reference/python-install.md#macos-and-an-immich-on-your-network).

### Where a scheduled run's logs go

Every attempt that starts a film keeps its full output, credentials redacted, in
`~/.immich-memories/cache/automation-output/<attempt-id>.private.log`. It's your file (mode 0600):
no sudo, no journal access needed. **Runs** in the web UI has a download button for it too.

```bash
immich-memories auto status                  # scheduler in use, last attempt, outcome and reason
ls -t ~/.immich-memories/cache/automation-output/ | head -1   # newest transcript
```

That path moves with `cache.directory` if you changed it. A day skipped before any film starts (cooldown, every candidate rejected) leaves no
transcript: `auto status` says why. A period with nothing worth a film, or with no pictures at all, ends as a `skipped` attempt with that reason (`nothing worth a film: no pictures or videos in this period` for an empty one): no film is counted and the cooldown stays free.

The scheduler's own wrapper output goes elsewhere. On macOS it lands in
`~/.immich-memories/logs/auto.log` and `auto-error.log`. On Linux the systemd unit sends it to your
user journal: `journalctl --user -u immich-memories-auto.service` works only if your distribution
keeps per-user journals or you're in the `systemd-journal` group. On a stock Ubuntu account that
answers "insufficient permissions", so read the transcript above instead.

## After the film: preparing the rest of the library

A film prepares only the pictures it needs. Once the day's film is done (or the day was skipped because nothing was worth a film), the same run keeps preparing the rest of the library until 4 hours after it started: captions, model facts, Live Photo clips, face reads and, with a model reader, each month's readings. It starts with the newest pictures nothing has prepared yet and works back in time, so a request about last week rarely has to wait for captions.

It keeps no bookmark. At the deadline it finishes the picture in flight and stops; the next night reads the store, sees what is still unprepared and carries on from there. A film or a request you start in the meantime wins: preparation stops as soon as it sees it, and that film prepares what it needs itself. Preparation never counts toward the cooldown, and a model service that doesn't answer ends it for the night with a log line, never failing the film. A month or a picture that fails for another reason is logged and left for the next night, and the older ones go on.

Some pictures can't be read at all: Immich answers 404 for the preview or for a Live Photo's clip, or the file is damaged. They're counted apart ("3 can't be read") and the log names a few of them so you can look them up in Immich. Their month still gets its readings, without them. Every night tries them again, and once you've repaired one its month is read again with it.

`advanced.automation.prepare_hours` sets the window (`0` stops after the film). It counts from the start of the run, so a 2-hour film leaves 2 hours of preparation and the run is over 4 hours after `daily_at`, whatever time you chose:

```yaml
advanced:
  automation:
    prepare_hours: 2  # 4 by default
```

`auto run` prints what it prepared, what is left and what can't be read, and `auto status` shows the last night's numbers:

```text
Library preparation: 2,140 pictures prepared, 6,311 left, 3 can't be read; 3 month readings banked, 41 to go (stopped at the deadline, back to 2026-09)
```

To run it once by hand, with no film and no upload:

```bash
immich-memories prepare --library --hours 2
```

## How it picks one memory

What has its time now comes first: last month, a birthday, the season that just ended. Then a special day or a holiday, one a week at most, since it can't come later. On This Day comes once a week. Every other night goes to the fullest film still waiting, so an unfilmed trip from ten years ago counts as much as last summer's. A film that would run under 45 seconds only comes when nothing bigger waits, and one of 5 minutes or more once a week. A holiday film comes 5 to 10 days after the holiday or not at all. The same category or person doesn't come back too often, and the same trip isn't filmed twice under two album names.

That choice selects the subject; the normal editor still chooses the shots. Trips wait until after you are home and birthdays wait a little for phone uploads. A catalogued special day comes up within three days of its anniversary, and its reason names the date ("5 years ago on 14 June") unless the anniversary is today. When that date is a holiday that is still ahead, like Christmas, it waits for it. A person is only suggested when they have pictures in the period the film would read (last year for a spotlight), and the count shown is for that period, not their lifetime.

Besides those, it can propose the season that just ended, a holiday your pictures show you keep (the day stands out from the days around it in at least three years), across every year you photographed it, a new or grown album (as a trip, when [that is what it holds](../reference/film-types.mdx#an-album-that-is-a-trip)), and months that never got a film. It films the last month of each person close to you, and weighs birthdays and spotlights by how close each person is, so a trip outranks the birthday of someone who isn't close to you. Each is a switch under `automation:` in the [config reference](../reference/config-reference.md#automation); the [automation reference](../reference/automation-contract.md#how-it-picks-one-memory) lists the thresholds. A season needs your home base, since the hemisphere comes from it.

<ThemedScreenshot name="suggestions" alt="Suggestions: the most recent month with its 1,131 pictures, Check eligibility and Run this suggestion, and a closed list of why the others were skipped" />

### When a film comes out too thin

A candidate can look fine by its count and still hold two usable pictures. Automation checks the finished cut before it renders: a cut that shows less than half of what its film type aims for is not made, and 30 seconds is always enough. A 60-second month needs about 26 seconds of pictures, On This Day about 19, a small special day 15 to 20.

The run then tries its next best candidate, up to three in one run. If all three are too thin, there is no film that day and the run says so. A candidate passed over sits out for 7 days, and `auto run`, `auto status` and the log say why:

```text
Passed over Special Day: 2016-06-12: nothing worth a film: the cut holds 2 shots and 9 s, an automatic film like this one needs 20 s
```

This only applies to films automation chooses, `auto run --force` included. A film you ask for yourself, with `generate`, in the web UI or with **Run this suggestion**, is made however short it comes out.

**Suggestions** shows each reason. **Check eligibility** previews the checks without rendering, and **Run this suggestion** makes that candidate now. A manual request still respects the rotation rules, but not the daily cooldown: you asked for this film. It doesn't start the cooldown either, so the next scheduled film still comes on time. `immich-memories auto run --force` does the same from a terminal. A check is a dry run: it shows up in the history, and the day's scheduled film still runs at its time.

The page and `immich-memories auto suggest` show up to ten candidates by default, in the same
order for the same library and history. The page keeps its last result and shows when it was
computed; use **Refresh suggestions** after changing your library or making a film.

Every enabled detector that finds nothing gives a reason: no pictures, an existing film,
too little material or missing setup. The page lists these under **Why other suggestions were
skipped**. The CLI prints them above its table. Use `auto suggest --json` for scripts that need
the candidate keys, or `--limit 20` to see more candidates.

Completed manual films count as already made for the same people and calendar window,
including older runs saved with whole-day timestamps. A reviewed cut without a rendered film
does not count. Albums filmed by hand count as already made for their recorded date span. An automatically
filmed album can return when it gains at least 30 pictures and reaches 1.5 times its previous
size.

## Check on it

Open **Runs** for completed films and failures. On the CLI:

```bash
immich-memories auto status
immich-memories auto history --limit 5
```

For a safe preview:

```bash
immich-memories auto run --dry-run
```

Automatic birthday films cover the completed birthday-to-birthday year, both birthdays included. Their title names
the birthday being celebrated: "Kit's birthday · 2026". A film of the birthdays themselves, across
the years, is [asked for by hand](../reference/film-types.mdx#birthdays).

## Get told when it runs

Notifications support ntfy, email, Discord and other [Apprise](https://github.com/caronc/apprise) targets, off by default. Configure the URLs, then test them:

In Docker, first [set `IMMICH_MEMORIES_SECRET_KEY` in `.env`](../run/config-file.md#secrets-in-the-database)
and recreate the container. Then save **Settings > Notifications > enabled** and **urls**.
The URLs contain credentials, so saving them needs that encryption key. YAML is another route:

```yaml
advanced:
  notifications:
    enabled: true
    urls:
      - "ntfys://ntfy.sh/my-topic"
```

```bash
immich-memories auto test-notification
```

The test sends a message to each configured target, and exits 1 when nothing was sent (notifications off, no URL, or a target that refused). Successful films made by `generate`, `auto run`, the built-in timer, **Render** in the app or `runs render` send a completion message. Saving a cut without rendering sends none. The failure message comes only from the automation runner, and only once it has picked a candidate to run for the day. A day skipped before that (cooldown, no eligible candidate) sends nothing. Thumbnails remain off unless you enable them. Use a private, authenticated ntfy topic: public ones can be read by others. [What each message carries](../reference/automation-contract.md#get-told-when-it-runs) covers the full payload.

After an upload, the success message includes a direct link to the film in Immich. If the app talks to
Immich through a container or cluster address, set `immich.public_url` to the address your browser opens:

```yaml
immich:
  public_url: "https://photos.example.com"
```

This also sets the app's **Open in Immich** links. `auth.public_url` is a separate setting for the
Immich Memories app itself.

## When Immich restarts during a film

A film that is being made waits for an Immich that stops answering, up to 15 minutes, and goes on where it was when it comes back. The progress line, the job panel and `auto status` show the wait. A node reboot takes 6 to 7 minutes here, so a nightly restart costs time and no shots.

If Immich is still away after 15 minutes:

- while the pictures are being chosen, the run stops. What it prepared is kept.
- during the render of a film automation chose, a film with shots missing is not kept and not uploaded. The attempt ends `failed`, the notification says how many shots were missing, and the next night can try that film again.
- during the render of a film you asked for, the film is finished without them. The end of the command, the run's page and the notification say how many shots are missing; so do `runs show` and `runs story`. Render the cut again once Immich is back to get them all.
- during the upload, the film stays on disk and the next run uploads it.

One file Immich can't serve is not an outage: that shot leaves the film, and the film is made.

The start of an automatic run waits the same way. If Immich is restarting when the nightly begins, the run waits up to 15 minutes, then checks the connection and picks its film. If Immich isn't back by then, the attempt ends `failed`, nothing counts as made and the next night tries again. Only an address that has answered automation before is waited for: a mistyped one, or a refused key, still fails at once. So do `preflight`, `auto suggest` and `auto run --dry-run`.

## Trigger it over HTTP

[The trigger API](../reference/automation-contract.md#trigger-it-over-http) is for Home Assistant, shortcuts or another scheduler. It asks automation to choose a memory; it does not film whichever album caused the trigger. Add `?force=true` when you're asking for a film by hand: it skips the cooldown and doesn't push back the next scheduled film.

The [automation reference](../reference/automation-contract.md) covers scores, rotation, delivery retries, tokens, HTTP responses, multi-account scope and Kubernetes. [Configuration keys](../reference/config-reference.md#automation) have the defaults.
