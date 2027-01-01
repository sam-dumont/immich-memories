---
title: Upgrading
sidebar_label: Upgrading
---

import InstallationFiles from '@site/src/components/InstallationFiles';

# Upgrading

Read the [release notes](https://github.com/sam-dumont/immich-memories/releases) (or the short
list of what each release added: [1.2](../../whats-new/release-1-2.md), [1.1](../../whats-new/release-1-1.md)),
back up the store, then upgrade. You can go back from 1.3 to 1.2.1 or later without that backup, but
not from every release: [Rollback](#rollback).

## Finding out a release is out

Settings has a **Check for updates** button, and `immich-memories version --check` does the same
from a terminal. Both make one anonymous request for GitHub's public release list and compare it
with your version locally. The answer is the release, a link to its notes and the command for how
this copy was installed:

| Install | Command |
|---|---|
| Docker Compose, a version in `.env` | the `IMMICH_MEMORIES_VERSION=X.Y.Z` line to set first, then `docker compose pull && docker compose up -d` ([Docker](#docker)) |
| Docker Compose, `beta` or `latest` in `.env` | `docker compose pull && docker compose up -d` |
| Kubernetes | the new image tag, `ghcr.io/sam-dumont/immich-memories:X.Y.Z` ([Kubernetes](#kubernetes-and-terraform)) |
| uv / pip | the `uv tool install` line with the new version ([uv / pip](#uv--pip)) |
| anything else | a link to this page |

Releases are offered by channel: stable installs get stable releases, a release candidate gets
newer candidates and stable releases, and a nightly gets the next stable release. To get the
candidates, [switch to the beta](../beta.md).

To hear about it without asking, set `updates.check_daily: true` in Settings (or under `updates:`
in `config.yaml`). That checks at most once a day, shows a banner you can dismiss, and writes one
line to the run log. It is off by default because it is a call to GitHub; the
[request](../reference/privacy-egress.md#update-check) carries nothing about your install.

## From 1.2 to 1.3.0

### You can go back to 1.2.1

Set the version back and start the app: 1.2.1 and later 1.2 releases open a store 1.3 upgraded, with nothing to
restore. 1.2.0 refuses it. [Try the beta](../beta.md#go-back) says what happens to films and settings.

### Update the app and a render worker together

Update both, the app first or both at once. A 1.3.0 worker draws [effects](../../better/gpu-render.md#effects),
which a 1.2 worker doesn't know.

- **App on 1.3.0, worker on 1.2:** the worker still makes your films. The cuts follow the song less
  closely, and there are no effects; with effects on, the run log says so. A film with an edited video that plays
  without the music an app put under it stops with `update the render worker`: a 1.2 worker would play
  that music.
- **App on 1.2, worker on 1.3.0:** the app stops before it sends anything. Before 1.3.0 the two had
  to have the same version.

The app never works with a worker newer than itself, and says `The app is older than the render worker:
update the app`. With `render.fallback_to_local: true` it renders the film itself instead.

### Update a Flash service you run yourself

If a Mac makes the music for another host (`advanced.ace_step.flash_api_url`), update the service on
that Mac too. An older one still makes a song, but the song isn't shaped to the film. Nothing fails:
the run log, the run report and `immich-memories preflight` say it. The service now belongs in a
[folder of its own](../../better/music.md#flash-from-a-mac-for-other-hosts), not in a checkout you
work in.

`preflight` now asks the service itself, so it also reports one that doesn't answer or refuses
`flash_api_key`. Before, it said OK to any address.

### Effects are there, and off

1.3.0 can add effects to a film. They are off by default: set `effects.level: auto` to try them.
Even with effects off, the app can pick different pictures and HDR photos can look brighter in a standard film.

### No genre is refused for you any more

Up to 1.2, metal, goa, trance, hardstyle and smooth jazz never played, whoever asked, and genres one
listener liked came up more. Now every genre that fits a film has the same chance and the list of
what you never want is yours. To keep the old refusals:

```yaml
audio:
  refused_genres: [metal, metalcore, thrash, grindcore, deathcore, djent, goa, trance, psytrance,
    hardstyle, gabber, hardcore, speedcore, smooth jazz]
```

Without a text model, how lively the film's pictures look now sets the music's mood, so a match gets
faster music than a quiet afternoon. Before, nearly every film got the same mood.

### HDR photos and videos look different in standard films

The default film is SDR (`output.codec: h264`). In such a film, HDR photos from a phone were too dark
in their light parts and too grey in their dark ones, and iPhone videos were too light. Photos now use
the standard picture the phone saved with them, and videos follow the HDR standards, so a photo and a
video of the same moment match. HDR10 videos get a little lighter. Films you already made stay as they
are, and in films in HDR only Android photos change, as described next.

### Android HDR photos look different in HDR films

In a film with HDR output, Ultra HDR photos from an Android phone lost the light of their brightest
parts: it was cut off at twice the light of white, and a Pixel's photos showed only their standard
picture. Their colours were a little pale too. They now follow the file, so a lamp or the sun can be
a lot brighter than before. iPhone photos don't change.

### The app backs up the store before it upgrades it

The first time a new version opens a store from an older one, it copies it, as
`before-upgrade-<UTC time>`, and then upgrades it. A SQLite copy (`.db`) goes into `backups` beside
the store file, a PostgreSQL one (`.dump`) into `~/.immich-memories/backups`. The app keeps the last two
of these copies and never removes a backup you made yourself. If you try release candidates or
nightlies, it also keeps the copy from before the first one, until the final version upgrades the
store. You need it only for a version that [can't open the store as it is](#rollback).

If the copy fails on SQLite, for example on a full disk, the log has a warning and the upgrade goes on.
It runs in a transaction, so a failed upgrade changes nothing. On PostgreSQL the same holds for a final
version. A release candidate or nightly stops there and leaves the store as it is, because without a copy
there is no way back. The copy needs `pg_dump` on `PATH`, at least as new as the server; the Docker image
has one that reads PostgreSQL 14 to 19. `immich-memories store backup` says what is wrong. Once you have a copy, upgrade:

```bash
immich-memories store migrate
```

### An unreleased build doesn't upgrade your store

A build from a checkout or a branch image (its version ends in `+g` and a commit) stops when the store
needs an upgrade, because a release may not open that store afterwards. Releases, candidates and
nightlies upgrade by themselves. To upgrade with such a build anyway:

```bash
immich-memories store migrate
```

### Trip maps have a new look

With `network.map_tiles` on, trip maps are drawn like a printed map instead of a bare satellite picture.
The flights, their length and the places on them stay the same. For the new look the app asks two more
hosts for
[heights and land cover](../../reference/output-rendering.md#the-map-fly-over): `s3.amazonaws.com` and
`esa-worldcover.s3.eu-central-1.amazonaws.com`. If your network only lets listed hosts through, add them;
without them the maps are still drawn, only plainer. If you had `map_tiles` on before the upgrade, this starts
with your next trip film: turn it off if you don't want the two hosts asked. With `map_tiles` off nothing
changes and nothing is asked.

On a machine without a graphics card a flight now takes about
[twice the processor time](../../better/measured.md#trip-maps-without-a-graphics-card) it did: 54 to 61
seconds a map instead of 28 to 31, on one laptop we measured.

With `title_screens.animated_background: false`, which `preset: fast` sets too, nothing changes: a map stays
three still satellite views, and the two new hosts aren't asked.

### With effects, shots cut straight and a few joins are drawn

With effects on, a film whose transition nobody chose now cuts straight from
shot to shot instead of fading between moments and days. At one cut in seven a join is drawn from the
two pictures ([Joins made of the two pictures](../../make/titles-maps-music.md#joins-made-of-the-two-pictures)).
To keep the fades, set `defaults.transition: smart`. A cut made without effects renders as it did.

A transition you wrote yourself keeps its meaning, in the config file, the environment, the saved
settings or as `--transition`. That goes for `smart` too: if your config file says
`transition: smart`, your films keep their fades and get no drawn joins, and the log says so.
Versions before 1.0 wrote every default into `config.yaml`, so that line may be there without you
having typed it. Delete it to get the straight cuts and the new joins.

### With effects, films can show groups of pictures

Films can have groups: many pictures on one screen or one after another, around a photo of the cut
([Groups of pictures](../../make/photos-and-live-photos.md#groups-of-pictures)). With them, a film get
[a little longer](../../make/photos-and-live-photos.md#groups-of-pictures), unless you asked for a length. A cut made before the upgrade renders as it did.

### With effects, the routes you recorded are on the maps

If you added [track files](../../make/track-files.md) and have effects on, a recorded outing that stood
out has its [route on a map](../../make/track-files.md#the-route-in-a-film), in a film of that day as in one
of a month, a year or a trip, when the film has [the time for it](../../make/track-files.md#the-route-in-a-film). A film with such a map can
run up to 16 % longer, everything together, and a short one up to 3 seconds more, unless you asked for a length. With `network.map_tiles`
on, a recorded trip also shows [the way on its maps](../../make/track-files.md#the-maps-of-a-trip), and the map
of a route asks one more host, `esa-worldcover-s2.s3.eu-central-1.amazonaws.com`. With it off, the
route is drawn on plain paper and nobody is asked. A cut made before the upgrade renders as it did.

### Other outings can get a map, and some events another title

Which recorded outing stands out is now a comparison with your own others, without a distance for each
sport. A film can have up to three such maps besides its events, where a month had one. Any kind of
outing counts, a drive included.

A film takes [an event's name from its signs](../../make/titles-maps-music.md#races-festivals-and-other-events)
only when they carry the year too, and, once your pictures have captions, when those show an event. Any
kind of event can be named. A name that is already in the store stays.

### With effects, a lively film shows its photos for less time

With effects on, a film of lively shots gives each photo less time, down to 3.35 seconds
where it was 4, and shows more shots in the same length. `photos.duration` stays the most a photo
gets. Calm and ordinary films don't change:
[how long a photo stays](../../make/photos-and-live-photos.md#how-long-a-photo-stays).

### Titles and cards go through the pictures, not through white

`title_screens.fade_color` is now `blur` by default. With effects on, the title, the month, year and
place cards and the ending lie over a blur of the film's own pictures. Without effects, `blur` plays as
white, so nothing changes. Only the default changed: a `white` or `black` in your config file,
environment or saved settings stays, even if you saved it when `white` was the default. To keep the
white fades with effects on, set `fade_color: white`. A cut made without effects renders as it did.

### Music plays louder where nobody speaks

The music used to play 10 dB under its own level for the whole film, photos included. It now plays at
its own level, and steps back under clips with sound as before, drums included. A film of photos comes
out about 10 dB louder; speech stays as clear as it was.

The default of `--music-volume` went from 0.5 to 1.0, and so did **Music volume** in the web UI. For the
old level, pass `--music-volume 0.5` or set the slider to 50%.

A video an app already put a soundtrack on (it names no camera, under a name no camera writes) now plays
without its own sound, under the film's song. Before, the song stepped aside for it. Star the video in
Immich to keep its sound.

### Every moving shot plays for at least 2 seconds

Videos and Live Photos now share one shortest length, 2 seconds. A Live Photo used to need 2.5, so more
of them move now. If you set `advanced.analysis.live_photo_min_clip_seconds` yourself, your value still
applies. A film that doesn't fit its length leaves a shot out; it used to fail.

### Every film plays equally loud

A finished film now plays at -14 LUFS, the loudness most streaming services use, with or without music. Most
films get about 3 dB louder. `--music-volume` works as before.

### Photos fill the screen around their faces

With effects on and no look chosen, a photo of another shape than the film now fills the screen,
cut around the people in it. One that would lose somebody is shown as large as they allow,
over a light, soft background of its own colours. A cut made before the upgrade renders as it did.

A look you wrote yourself keeps its meaning. If your config file says `scale_mode: blur`, every
photo stays whole over its blurred copy, and the log says so. Versions before 1.0 wrote that line
too: delete it to let photos fill the screen. To choose the new look for every film, with or without
effects, set `scale_mode: faces`; the render panel and `--scale-mode faces` choose it for one film.

## From 1.1 to 1.2.0

### Back up the store first: 1.1 can't open it afterwards

1.2.0 adds a column to the store, for the time each shot plays in a finished film. The app does it by
itself the first time it opens the store, and nothing you have is rewritten. But 1.1.2 and older, and
the 1.2.0 candidates up to rc.3, don't start on that store: they stop with `Can't locate revision
identified by '0020_run_shot_times'`.

The app makes no backup by itself, so make one before you upgrade:

```bash
immich-memories store backup
```

Going back to 1.1 means restoring that backup ([Rollback](#rollback)). What you made since then is
lost from the store; the films themselves stay where they are.

### Automatic films come in a new order

If automation is on, expect other films than before, from the first night. What has its time now still
comes first: last month, a birthday, the season that just ended. After that:

- a special day or a holiday comes once a week at most. A holiday film is made 5 to 10 days after the
  holiday, or not at all; it could come up to a year late;
- On This Day comes once a week. It used to come about every fourth night;
- every other night goes to the fullest film still waiting, however old. The first one can be a trip
  from ten years ago;
- a film expected to run under 45 seconds waits for a night with nothing bigger, and one of 5 minutes
  or more comes once a week.

`auto suggest` and the Suggestions page list the new order, with what gave each film its place. There
is nothing to set. See [How it picks one memory](../../make/automate.md#how-it-picks-one-memory).

### Titles write the day first

An English title now says "21 July", like the captions already did, where On This Day and special days
said "July 21". A holiday you give as a date also changes in German, Czech, Spanish, Portuguese,
Japanese, Chinese and Korean, to the way that language writes a day. File names don't change, and
films you already have keep their title.

### `runs story` gives the film's own times

For a film made from 1.2.0 on, `runs story`, `runs why` and the run page show when each shot really
plays, with the maps, the shared screens and the cuts moved onto the beat counted. The times used to
be an estimate, 7 seconds off at the end of a one-minute film and well over a minute off on a trip with maps.
`runs story` writes "about" only when it has no recorded times: a cut you haven't rendered, or a film
from before.

If a script reads the output of the command line: an error, a warning or a hint now stays on one line
when it goes to a pipe or a file, where it was broken at 80 columns.

### Films are dated by what they are about

An uploaded film used to carry the date of its newest clip, so an On This Day film made this
morning landed a year back in the timeline. A film is now dated by what it is about: On This Day
on that day this year, every other film at the end of its period or window. The new
`upload.film_date` key keeps that (`logical`, the default) or dates a film when it was made
(`created`). Films already in Immich keep their date; a re-render takes the new one.

### A render worker draws the app's place names

The app now sends a render worker every place name in the film, resolved, so the film shows the same
places as one rendered on the app's machine. A worker used to fall back to Immich's city, which can
be the next town over, unless it had a geocoding server of its own.

`IMMICH_MEMORIES_RENDER_WORKER_GEOCODING_URL` is deprecated: the worker still starts with it, ignores
it and logs a warning. Remove it, and set `network.geocoding_url` in the app to pick the geocoder. It
stops being accepted in 2.0. Upgrade the app and the worker together: the app refuses a worker on
another version before it sends anything.

### A render worker frames iPhone clips like the app

iPhone clips and Live Photos store more picture than they show, 1440x1920 for 1308x1744. The CUDA
image had an older FFmpeg than the app image and played all of it, so on a render worker those shots
came out 10% zoomed out. Both images now have the same FFmpeg, 7.1. The minimum NVIDIA driver
doesn't change. The CUDA image is now based on Debian, like the app's: that only matters if you
build your own image on top of it.

### A film of a period that is not over is refused

`generate --year 2026` in December used to make a film of the year so far. A period now has to be
over, plus 3 days for the last pictures to sync, before its film is made: December 2026 from 3
January 2027. A request sooner stops with the day it becomes possible. This covers this year, this
month, this season, a holiday still ahead, a person's film with `--year` for this year, an `--end`
or `--period` past today, and a sentence whose dates run past today, on the command line, the web
page and `/api/v1`.

To make one anyway, add `--allow-unfinished-period` (on the web, tick **Make it anyway** after the
refusal; on the API, `allow_unfinished_period: true` on that request). It works for that one film
only: no config key, no environment variable, and `runs render` asks again. Automation never sets
it, and now waits the same 3 days before it proposes last month, a season, a holiday or a birthday.

### Generated music: ACE Music V1 Flash

`advanced.ace_step.model_variant: auto` now generates with ACE Music V1 Flash on a host that holds it
(a Mac with 16 GB or more of unified memory, or an NVIDIA GPU with 4 GB or more) and has it
installed: run `make install-flash` in each checkout, which downloads about 10 GB of weights once.
A host without Flash installed keeps generating exactly as before, with ACE-Step XL where it fits,
so nothing breaks on upgrade. The new value `flash` pins Flash; `xl-turbo`, `turbo` and `base` keep
their meaning. Flash plans its own tempo and the app holds it to a band per mood; the bands are in
[Generate a soundtrack](../../better/music.md#tempo). Trip hop and drum and bass join the styles
the app picks by itself. The app now shows "ACE Music", linked to acemusic.ai, in its header and in
the output of `--help` and `version`, because the Flash weights licence asks for it.

A film's music is now one song, no longer several takes joined together: where two takes met, the
instruments and the tempo could change. Flash writes a song as long as the film, up to 10 minutes; a
song shorter than its film loops on its own bar lines. `audio.music_block_seconds` and
`audio.max_music_blocks` are ignored.

### ACE-Step is deprecated

Every ACE-Step model (`model_variant: xl-turbo`, `turbo`, `base`, and `auto` where it picks XL) keeps
working with the same keys, and goes away in the next major version. It makes up to 90 seconds of
music, which loops for a longer film, and the cuts no longer follow its beat. A run and
`immich-memories preflight` warn about it.

Move to Flash with `make install-flash`; a machine that runs ACE-Step XL has room for it. On hardware
that can't run Flash, set `advanced.ace_step.flash_api_url` to [a machine that
can](../../better/music.md#flash-from-a-mac-for-other-hosts), or turn `advanced.ace_step.enabled` off
and films play the bundled library. If you already run a Flash service on another machine, update it
with the app: an older one makes 5 minutes of music at most.

### The daily run keeps preparing the library

A scheduled run used to stop once its film was made. It now keeps preparing the rest of the
library (captions, model facts, face reads and, with a model reader, each month's readings),
newest pictures first, until 4 hours after it started, so later films and free-text requests find
their pictures ready. On a NAS, or a GPU you share with something else, that is up to 4 hours of
work every night. `advanced.automation.prepare_hours` sets the window, and `0` stops the run after
its film as before. A film or request you start meanwhile stops it. See
[After the film](../../make/automate.md#after-the-film-preparing-the-rest-of-the-library).

### Automation skips a film that comes out too thin

A scheduled run used to make whatever its candidate gave, down to two photos in 16 seconds. It now
checks the cut before rendering. A special day needs 30 seconds of pictures and video, excluding
titles and maps. Other films need half their target length after titles, up to 30 seconds.
If a cut falls short, the run tries its next candidate, up to three in all. If all
three are too thin, there is no film that day and the run says so. A candidate passed over sits out
for 7 days. `auto run`, `auto status` and the log give the reason.

A film you ask for yourself, with `generate`, in the web UI or with **Run this suggestion**, is made
however short it comes out. If you follow `/api/trigger` by its `attempt_id`: that is the first
candidate's. It ends `skipped` when the cut is too thin, and the next candidate runs under a new id.
See [When a film comes out too thin](../../make/automate.md#when-a-film-comes-out-too-thin).

### An album of a trip is filmed as a trip

`generate --from-album` on an album that holds one trip now makes a trip film of it: map, stops, chapters.
The title, the file name (`album_<slug>_<hash>.mp4`) and the memory key stay the album's; the run and, with
`upload.film_tags`, the tag in Immich say trip instead of album. Films and cuts you already have don't
change. It needs a home base, and `--subject` keeps the album film. See
[An album that is a trip](../../reference/film-types.mdx#an-album-that-is-a-trip).

Automation no longer proposes a trip and an album of the same trip, films made before the upgrade included.

### One unreadable picture leaves the film, not the run

A picture whose preview couldn't be decoded, or whose facts couldn't be measured from it, used to
stop the whole run. It now leaves the film with its reason, the way a missing preview already did,
and the film is made without it. The run's warnings and the output of `prepare` say how many and
why. Immich, a caption service or a model that can't be reached still stops the run.

### A film waits for an Immich that restarts

A run used to skip each download that failed for 45 seconds, so an Immich restart in the middle of a
render gave a shorter film and exit code 0. It now waits up to 15 minutes for Immich. If shots are
still missing after that, a film you asked for is finished, exits 0 and says how many. A film
automation chose is not kept or uploaded: `generate` exits 1, the attempt ends `failed`, and the
next night can try it again. See
[When Immich restarts during a film](../../make/automate.md#when-immich-restarts-during-a-film).
An automatic run that begins while Immich is away waits for it the same way before it picks its film.

### SIGTERM during a render ends the run as cancelled

`generate` used to die on the spot when it got SIGTERM during a render, and its run was later marked
`interrupted`. It now ends the run as `cancelled`, exits 1 and uploads nothing, like `runs render`
already did. If a script or a service manager stops it, expect exit code 1. A stop during the upload
leaves the finished film on disk with its upload pending. Before the render, while the pictures are
being chosen, nothing changes.

### Docker on Intel encodes with Quick Sync

The image now has Intel's Quick Sync runtime, which the 1.1 image lacked. On an Intel GPU from Tiger
Lake on, with `/dev/dri` passed to the container, the film is encoded with Quick Sync instead of
VA-API, with nothing to set. The render log and `immich-memories hardware` name the encoder.

Quick Sync takes memory for its frames from the machine: about 0.1 GB at 1080p and 0.8 GB for 4K HDR.
If your container has a tight memory limit, leave room for it. See
[Intel Quick Sync](../hardware.md#intel-quick-sync-and-amd-vaapi).

### HEVC on a CPU is a bit slower

Without a hardware encoder, an HEVC film (every HDR film is one) now encodes one frame at a time. x265
could crash with more. It takes somewhat longer; H.264 films don't change.

### Privacy mode blurs large videos properly

`--privacy-mode` blurred a video before scaling it to the film, so one larger than the film, such as a
4K video in a 1080p film, came out with about half the blur of a photo or less, and could keep
recognisable shapes. Films made before 1.2.0 have this. If you shared one, look at it again; to replace
it, render its cut again with `runs render --privacy-mode`.

### Portrait shots share the screen

In a landscape film, two or three neighbouring portrait shots from one occasion now play side by
side instead of one narrow strip between blurred bands (and landscape shots stack in a portrait
film). A saved cut rendered again gets them too, and the time they free goes to more shots. A new
cut also finds a second photo of the same occasion for a lone portrait one; every shot it would
have shown stays in. A shared screen stays for one photo's time plus a quarter of each other photo's, so a
film runs a few seconds longer for each one. The
**Fit with bars** look (`defaults.scale_mode: fit`) keeps one shot per screen. See
[Portrait shots](../../make/photos-and-live-photos.md#portrait-shots-share-the-screen).

### Portrait or landscape goes by the time on screen

With the orientation left automatic, a film now takes the one in which its pictures fill more of
the screen over its length, instead of the one most of its shots have. Most films keep the
orientation they had; one with a few long landscape videos among many portrait photos turns
landscape. A saved cut rendered again keeps the orientation it was made with, and `--orientation`
still decides when you set it.

### The ending is 2.5 seconds, not 7

A film used to end on about 6 seconds of still blur, then a second of white. Now the last picture
plays on while it softens and goes to the fade colour, in 2.5 seconds. A film keeps its length: the
4.5 seconds go to pictures. A saved cut rendered again gets the short ending but keeps its
pictures, so that film comes out about 5 seconds shorter; cut again to fill them. HDR films now fade
to the same white as their transitions, instead of the brightest one the screen can show.

If you set `title_screens.ending_duration`, your value still applies, with the same single move
spread over it. Remove the key to get the 2.5 seconds.

### A video's sound can start before its picture

Between two videos, the sound of one that opens on speech now starts a moment before its picture,
and one that ends on speech carries over the next picture until the word is done. The film's
length and pictures don't change. Nothing to set.

### A survey invitation, once per version

The command line and the web UI now invite you to a short anonymous survey, once per version. The
app itself sends nothing: it shows a link. `DO_NOT_TRACK=1`, `IMMICH_MEMORIES_NO_SURVEY=1` or
`immich-memories survey --never` stop it; scheduled runs, `--json`, `--quiet` and CI never ask.
See [The user survey](../survey.md).

### The bundled music library is music-v5

The bundled library is now `music-v5`: 79 tracks made with ACE Music V1 Flash, 30 of them about
4 minutes long. A film of up to about 83 seconds plays a short track, a longer one a long track.
On a pip install, `immich-memories models fetch` downloads it once, 200 MB. The Docker image
already has it. That, the Intel drivers on amd64 and the rest of the release make the image a bigger
download than 1.1.2: about 140 MB more on amd64, 105 MB on arm64 (compressed layers).

Nothing downloads until you run that command. A `music-v4` library that a 1.2.0 candidate or a
nightly installed keeps playing until then, offline included, and its folder is safe to delete
afterwards. Without it, films play the older, shorter tracks from the `music` extra. The
`music-v3/` folder is no longer read and is safe to delete.

The tracks are under MIT-style terms that add one condition: no training or improving an AI model
with them.

### Flash music from a server

Two optional keys, `advanced.ace_step.flash_api_url` and `flash_api_key`, let a host that cannot
run Flash take its music from a Mac that can ([how](../../better/music.md#flash-from-a-mac-for-other-hosts)).
Both are empty by default, so nothing changes until you set them. With a URL set, `api` mode asks
the Flash service instead of the ACE-Step server for `model_variant` `auto` or `flash`; leave the
URL empty to keep the ACE-Step server.

### `transition: none` is `cut`

`none` always rendered exactly like `cut`. A config, `--transition none` or a saved cut that says
`none` still renders, as `cut`, with a warning naming `cut`. Write `cut` instead: `none` stops
loading at the next major release.

### Smart joins read the shots

The default `smart` transition picked a fade or a cut from a hash of the two pictures' ids, blind
to what was in them. It now reads the two shots: a cut inside one moment, a fade between moments, a fade twice as
long across days, and a dip to `title_screens.fade_color` around dividers, location cards and map
moves. A film re-rendered from a saved cut gets the new joins; a year film with month dividers
changes the most. `defaults.transition: crossfade` or `cut` keeps one join everywhere, and the new
`dip` dips at every join. See [How shots join](../../make/titles-maps-music.md#how-shots-join).

### Music comes before the film

The film's music is now chosen or made before the film is drawn, so its cuts can land on the beat
([how](../../make/titles-maps-music.md#cuts-on-the-beat)). With a render worker and a music server on
two machines, music used to be made while the worker rendered; that overlap is gone, so such a run
takes as long as the music and the render added together, about a minute more on a three-minute
film. A film can run up to one beat longer or shorter than before. Nothing to change in your
config.

### The images run Python 3.13

The app image and both inference images (CPU and CUDA) moved from Python 3.11 to 3.13. A container
you pull and run needs nothing. An image you build on top of ours, or extra packages you install
into it, need wheels for 3.13.

### Detector models stay on the config volume

The image now sets `IMMICH_MEMORIES_EDITORIAL__PREPARATION__DETECTOR_CACHE_DIR` to
`/home/immich/.immich-memories/models/huggingface`, so downloaded detector models survive a
recreated container. Like every environment variable, it wins over `config.yaml` and Settings. If
you had pointed `editorial.preparation.detector_cache_dir` somewhere else in either, set that path
in the container's environment instead. A Compose file that already sets the variable keeps its
own value.

### Native installs move to Python 3.13

The upgrade command ([uv / pip](#uv--pip)) now says `--python 3.13`, so running it rebuilds the
app's environment on 3.13. 3.11 and 3.12 still work: change the number in the command to stay on
one.

On a Mac with a daily schedule and Immich on your local network, macOS ties the Local Network
permission to the Python's path, and the new Python has a new path. The scheduled job can't reach
Immich until you allow it once more. `immich-memories preflight` (the last step of the upgrade)
warns and names the new interpreter. At the Mac:

```bash
immich-memories auto install
```

It runs the job's connection check through launchd. Click **Allow** when macOS asks whether
`python3.13` may find devices on your local network. If you missed the prompt, turn the new
`python3.13` on in **System Settings > Privacy & Security > Local Network**, then run
`auto install` again to confirm. See
[macOS and an Immich on your network](../reference/python-install.md#macos-and-an-immich-on-your-network).

### Intel Macs: a reduced native install, or Docker

An Intel Mac has an install of its own: `immich-memories[music,auth]` on Basic. ONNX Runtime
publishes no macOS x86_64 build from 1.31 on, which the app needs, PyTorch stopped shipping Intel
Mac builds after 2.2.2, and MLX runs on Apple Silicon only. So on an Intel Mac:

- pictures are prepared from their metadata only: no picture checks, detectors or family-viewing
  pre-screen, and every picture is held to family viewing;
- there is no Demucs, no local MLX model and no animated title effects;
- rendering, titles, maps, the bundled music, upload and the web UI work as before.

Upgrade with the extras that install there, keeping your version and any other options:

```bash
uv tool install --python 3.13 "immich-memories[music,auth]==X.Y.Z"
```

`immich-memories preflight` shows the reduced install as a warning. For every feature, run the
[Docker image](../docker.md) under Docker Desktop: it renders on the CPU, because Docker Desktop on
a Mac passes no GPU to containers. See [Intel Mac](../uv-pip.md#intel-mac).

## From 1.0 to 1.1.0

### A special day needs an occasion

`discover-days` proposes a day only when it was a close family birth or birthday (from the people
registry, with that person recognised on the day's pictures) or an event its pictures show. A busy ordinary day is no longer proposed, and no title
falls back to "a day in `town`". Holidays are never special days anymore: the holiday film owns
those dates, the way the trip film owns a trip's, so a race on a holiday goes in the holiday film.
Titles name only the people the occasion is about, by first name ("Anniversaire de Kit"): whose
birthday, whose birth, nobody for an event. See [Special-day discovery](../../reference/special-days.md).

On Basic, with no reader to name events, only births and birthdays are found, so the catalogue
stays empty until the people registry holds birth dates.

Your catalogue still reads, and `days-due` counts every row from an older scan as judged by an older
scan. `immich-memories discover-days --rescan` rebuilds it, or `--replace --since YEAR --until YEAR`
one year. That replaces rows you added or edited by hand too, so `days-export` them first. With no
text model, `--replace` judges births and birthdays only and keeps the year's other rows. A film of
an older row is titled by what the day was: a birth or a birthday is read from the people registry
and the day's pictures, as a new scan would.

### Readings are asked again

On Full, the reader now reads one episode at a time from a short block that names the date, the
town and the people once. Readings stored by 1.0 were asked the old question, so each is read once
more the first time a film needs it: the first film of a period you already filmed takes longer on
Full, and the next one doesn't.

### The name in Immich is localized

A film shown in Immich and downloaded from the web UI carries its name in the film's language. The
file on disk and the run folder keep their English names, so scripts that read the output folder
keep working.

### The Intel Mac install

The Intel Mac install the 1.0 docs described stopped resolving at 1.0.0: its `editorial` extra
needs onnxruntime 1.31 or newer, and onnxruntime's last macOS x86_64 build is 1.23.2. 1.2.0 gives
Intel Macs a [reduced install](../uv-pip.md#intel-mac) without that extra.

## From 1.0.0-rc.10 to 1.0.0

### Upload follows `upload.enabled` everywhere

`generate` and `runs render` both take `--upload-to-immich` and the new `--no-upload-to-immich`.
Without a flag they follow `upload.enabled`; a flag wins for that run. `runs render` used to
upload only with the flag and ignore `upload.enabled`, so with `upload.enabled: true` a render now
uploads unless you pass `--no-upload-to-immich`. Every existing command line keeps working.

### Generated music: the XL model, 90-second takes

Generated music comes only from the 4B XL turbo model. `advanced.ace_step.model_variant` defaults
to `auto`: local music (`mode: lib`) generates on a Mac with 64 GB or more of unified memory or a
GPU with 16 GB or more. A smaller host, or an XL model that fails to load, plays a bundled track,
and the run log, the report and `immich-memories preflight` say why. The 2B model is never loaded
on its own. XL needs about 20 GB more disk for its weights, which the first render downloads.

In `api` mode the app reads the server's `/health` and generates only when it reports an XL
model. A server that runs 2B, or doesn't report its model, gets the bundled library; set
`model_variant: xl-turbo` to state that your server runs XL. A config that sets
`model_variant: turbo` or `base` keeps working as written, with a warning that names `auto`,
`xl-turbo` and the bundled library. The app also asks the server to skip its planner unless
`use_lm: true`, so a server with a planner loaded doesn't rewrite the caption.

A generated film is one version. A film longer than 82 seconds is joined from up to 3 takes of at
most 90 s each, on bar lines; a shorter film is one take asked 8 s longer and cut at the last frame,
so the music doesn't go quiet before the ending card. Every take gets the mood's key and a 4/4
meter. The styles per mood follow the listening tests: happy no longer picks piano or electronic,
and energetic no longer picks piano.

When a render worker makes the film and the music server runs on another host, the music is
generated while the worker renders, instead of after.

### Music from the bundled library and your own folder

`immich-memories models fetch` downloads the `music-v3` library (76 tracks, 118 MB, SHA-256
pinned) to `~/.immich-memories/models/music-v3/`; the Docker image already has it. On a pip install
run it once: until then films play the older, shorter tracks from the `music` extra. `models fetch`
skips it when `audio.no_music` is on. The `music-v1/` and `music-v2/` folders an earlier candidate
fetched are not read any more and are safe to delete.

`audio.local_music_dir` (default `~/Music/Memories`) now feeds films. Laid out like the bundled
library, one subfolder per mood, it replaces the bundled tracks for every mood it has. A working
generator still comes first. If that folder already holds music you don't want in films, empty it
or point the key elsewhere.

A film without generated music plays one track for its whole length, looped onto itself where the
track repeats its own opening, instead of crossfading into other tracks. To hear different music
in a long film, put a longer track in your music folder.

`audio.no_music` (default `false`) makes films silent unless a run asks for music (`--music`, or a
track picked in the web render panel). Automation follows it too.

### Sign-in is on

Authentication is on by default now. An install that ran without it asks for a sign-in after the
upgrade. With nothing configured, the first start generates a password and prints it once, in the
server log. No page shows it. The username is `admin`.

```sh
docker compose logs immich-memories 2>&1 | grep -A2 "Sign in to Immich Memories"
```

Only a hash of that password is kept, in `generated-login.json` beside the config file
(`~/.immich-memories/`, the config volume in Docker). Lost it? Make a new one; it is printed once
in the terminal and every browser signed in with the old one is signed out:

```sh
docker compose exec immich-memories immich-memories auth reset-password
```

Your own credentials (`auth.username` and `auth.password`, or the `IMMICH_MEMORIES_AUTH_USERNAME`
and `IMMICH_MEMORIES_AUTH_PASSWORD` pair), OIDC and header sign-in work as before. A password
without a username signs in as `admin`.

To keep running without sign-in on purpose, say so: `auth.enabled: false` under `advanced:`, or
`IMMICH_MEMORIES_AUTH__ENABLED=false`. Without sign-in the UI answers on localhost only.
`server.allow_unauthenticated_lan` is gone: it is ignored with a warning. For LAN access without a
login of its own, put the app behind your proxy and use header sign-in.

A config whose `auth.password` is a `${VARIABLE}` nobody set now stops the server at start.
Before, the password was the text `${VARIABLE}` itself. Set the variable, or remove the line to
use the generated password.

`immich-memories ui` still listens on `127.0.0.1` with the generated password. With sign-in on,
the server answers any host name, since the sign-in is what protects it.

### One tier setting

`tier` (`auto`, `basic`, `gpu`, `full`) is the only tier setting. `editorial.preparation.tier`,
`editorial.reader`, `editorial.laya_audience` and `editorial.detectors_enabled` stop being
settings: the tier sets them, as it already did at runtime. A config, environment variable or
saved setting that still names one logs a warning naming `tier`, and the tier's value replaces
it.

A Compose, Kubernetes or Terraform install sets the tier with one variable,
`IMMICH_MEMORIES_DEPLOYMENT_TIER` (`TIER` in the Compose `.env`). It now ranks like any other
environment variable, so it outranks a tier saved in Settings or written in config.yaml. Those are
ignored, with a warning naming the variable, and Settings shows the tier as set by the
environment. If you picked a tier in Settings on a Compose install, that choice stops counting
after the upgrade: set `TIER` in `.env` instead. The variable also takes
`auto`. The shipped deployment files no longer set `IMMICH_MEMORIES_TIER`; if your own files set
both, `IMMICH_MEMORIES_TIER` wins.

`people show --tier` is now `people show --closeness` (inner, recurring, episodic or event).
`--tier` keeps working with a warning until 2.0.

### Settings that left the config

These keys are no longer documented settings. When a config file, environment variable or saved
setting sets one, the app logs a warning with the key (never its value) and what replaces it. What
your value does until 2.0 depends on the key; in 2.0 none of them is read. Delete them to get the
2.0 behaviour now.

| Key | Until 2.0 | From 2.0 |
|---|---|---|
| `editorial.preparation.tier` | ignored: `tier` sets it | `tier` |
| `editorial.reader` | ignored: `tier` sets it | `tier` |
| `editorial.laya_audience` | ignored: `tier` sets it | `tier` |
| `editorial.detectors_enabled` | ignored: `tier` sets it | `tier` |
| `musicgen.hemisphere` | your value still applies | `trips.homebase_latitude`: generated music reads seasons in your home's hemisphere, like the titles |
| `ace_step.hemisphere` | your value still applies | `trips.homebase_latitude`, as above |
| `automation.upload_to_immich` | applied to `upload.enabled` while that one is at its default | `upload.enabled`: one switch for manual and automatic films |
| `automation.album_name` | applied to `upload.album_name` the same way | `upload.album_name` |
| `server.allow_unauthenticated_lan` | ignored: without sign-in the UI answers on localhost only | nothing |
| `musicgen.num_versions` | ignored: a generated film is one take | nothing |
| `ace_step.num_versions` | ignored: a generated film is one take | nothing |
| `audio.max_regenerations` | ignored: generated music is one take and is never regenerated | nothing |
| `audio.music_block_seconds` | ignored: a film gets one song, which loops when the film outlasts it | nothing |
| `audio.max_music_blocks` | ignored: a film gets one song, which loops when the film outlasts it | nothing |
| `analysis.optimal_clip_duration` | your value still applies | fixed at 5 s |
| `analysis.min_source_short_side` | your value still applies | fixed at 1080 px |
| `analysis.max_album_assets` | your value still applies | fixed at 10,000 per media type |
| `title_screens.title_duration` | your value still applies | fixed at 3.5 s |
| `title_screens.month_divider_duration` | your value still applies | fixed at 2 s |
| `title_screens.ending_duration` | your value still applies | fixed at 2.5 s |
| `title_screens.month_divider_threshold` | your value still applies | fixed at 2 clips |
| `llm.preflight_timeout_seconds` | your value still applies | fixed at 10 s |
| `speech.vad_threshold` | your value still applies | fixed at 0.25 |
| `speech.min_silence_ms` | your value still applies | fixed at 200 ms |
| `analysis.live_photo_merge_window_seconds` | your value still applies | fixed at 10 s |
| `analysis.live_photo_min_clip_seconds` | your value still applies | fixed at 2 s |
| `photos.burst_window_seconds` | your value still applies | fixed at 300 s |
| `photos.burst_hash_threshold` | your value still applies | fixed at 8 bits |
| `title_screens.map_move_min_seconds` | your value still applies | fixed at 6 s |
| `title_screens.map_move_max_seconds` | your value still applies | fixed at 8 s |
| `automation.burst_threshold` | your value still applies | fixed at 2.0 |
| `editorial.preparation.batch_size` | your value still applies | fixed at 32 |
| `editorial.people.seat_min_pictures` | your value still applies | fixed at 20 |
| `editorial.people.seat_min_share` | your value still applies | fixed at 0.05 |
| `editorial.people.big_story_density` | your value still applies | fixed at 2.0 |
| `editorial.people.big_story_family_share` | your value still applies | fixed at 0.3 |
| `editorial.laya_audience_threshold` | your value still applies | the platform's calibrated threshold |
| `editorial.description_model` | your value still applies | set by the caption provider |
| `editorial.head_versions` | your value still applies | the shipped producer versions |
| `editorial.pixel_producer_key` | your value still applies | the shipped producer |

If you set only `automation.upload_to_immich: true`, manual films now upload too: it lands on
`upload.enabled`, which covers both. Delivering only the automatic films is no longer a separate
choice. An `automation.album_name` lands on `upload.album_name`
the same way, unless `upload.album_name` names an album of its own.

The warning reads like this:

```text
Config key photos.burst_hash_threshold is no longer supported: it is internal tuning, so your value still applies until 2.0, when the default replaces it; remove it to use the default now
```

### A birthday film is the year

`--birthday` used to give you the year up to the birthday plus that birthday ±1 day in five
earlier years, mixed into one film. Now it's the year and nothing else, which is what the
automatic birthday films already were. The earlier birthdays are their own film: add
`--years-back N` for the birthday and N earlier ones, each ±1 day, with no year around them. In
the web app the checkbox is **Birthday to birthday**, and the years field under it makes the
birthdays film. `--years-back 5` gives you the five earlier birthdays the old default looked at.

The year now starts on the previous birthday instead of the day after it, so both parties are in
the film: `--birthday 07-21 --year 2025` runs 21 July 2024 to 21 July 2025. The pictures of last
year's party are in last year's film and in this one. A birthday film's file name and its
automation key start one day earlier (`person_spotlight_20240721-20250721.mp4`). Automation
recognises a birthday filmed under the old key and doesn't propose it again.

### Scratch and past cuts clean up after themselves

A run killed mid-way (out of memory, a pod restart) used to leave its scratch folder behind for
good, and `editorial-runs/` grew without a limit. Each process now works in a scratch folder of
its own, and the next start removes the ones dead processes left. Leftovers from earlier
releases, including `immich-detector-frames-*` folders at the top of the cache, go once they're
a day old. `editorial-runs/` is held to the new `cache.editorial_runs_max_size_gb` (5 GB by
default): the first run after the upgrade may remove a lot of old attempts, failed and replaced
ones first. Raise the key before upgrading if you want to keep more.

`runs upload` and **Upload to Immich** on the run page now remove the local film once Immich
confirms the upload, as the automation already did. A failed or incomplete upload keeps it.
Copy a film out of the output folder before uploading it if you want a local copy too.

### Views from above count as photographs

On GPU and Full, the document check held views from a summit, a plane or a drone out of every
film as maps. When the frame head is all but certain such a picture is a place, it now counts as
a photograph and can reach a film. Nothing needs re-preparing: the next run reads the facts you
already have. Maps, map boards and map screenshots stay out.

### The web app writes numbers your way

Lengths, sizes and counts in the web app follow the interface language: "1,5 s" and "88,0 Mo" in
French, "1.5 sec" in English (it said "1.5 s" before). Run statuses, the run page's filters and
the sign-in refusals are translated too. A date caption reads "Sonntag, 10." in German instead of
"Sonntag 10", and a Japanese or Chinese title card separates three or more names with its own
comma. Film file names don't change.

### Films in Immich speak the film's language

A film's type tag is in the film's language now, like its story tags: a French month film is
`immich-memories/type/Moments du mois`, not `.../Monthly highlights`. An English film's tags don't
change. A birthday or birthdays film is filed under the birthday type (`.../type/Anniversaire`,
`.../type/Birthday`), no longer under the person spotlight type. A trip film's description starts
with its title in ordinary case instead of the title card's capitals, and a summary names each place once.

`runs render` in another language than the cut was made in, or of a cut made before 1.0.0, uploads
the film with its title as the description and no summary, so the description never mixes two
languages. Cut again to get the summary back.

A long film used to lose its description, and sometimes its tags, a few seconds after upload.
Immich reads the whole file again after every tag or description write, and a 10-minute film takes
long enough that an older read landed after the label and put the old values back. The upload now
waits for Immich to finish each read, longer for bigger files (about half a minute per write for a
1 GB film). If the description or tags still didn't stay, the run says so and the delivery
stays pending and the local film is kept. Uploading again (the automatic retry does it for
automatic films) sends the same file, which Immich recognises, and writes the label once more.

### Old holiday cuts keep their holiday

A holiday cut made before cuts saved their holiday used to come back from `runs render` (or an
upload from the run page) titled by its dates: "December 2021 to December 2025". The holiday is
now read back from the days the cut covers, so it renders as "Christmas · 2022–2025" again. That
also holds for a cut over several years whose saved title was a season or a span of months
("Summer 2022-2026"): it renders and uploads with the holiday's title. A title somebody typed
stays. Holiday cuts made today aren't affected.

### The film summary says what happened

On Full, the summary (also the film's description in Immich) read like an inventory: every
place the stories went, sometimes twice, then the story names with their dates. It now says
what happened and who it was with in a sentence or three, from what the library's readings
say about the period and what the film's shots show people doing. A holiday, trip or birthday
film starts with its occasion ("Assumption, 2004–2026."). No list of places, no
dates: the title already has those. Without a reader the summary is still the story names.
Stored cuts keep the summary they have: cut again to get a new one.

### Model-written titles and summaries are off

On Full, the reader named special days and wrote the film's summary, the second half of its
Immich description. Both miss too often, so they are experimental now and off by default; the
[planned rework](https://github.com/sam-dumont/immich-memories/issues/2594) tracks the fix. After
the upgrade a special day is named after its place, a film has no summary, and its Immich
description is its title alone. Selection still uses the reader as before.

To get them back, set `title_screens.llm_titles: true`, or pass `--llm-title` for one run
(`--no-llm-title` turns them off for one run). `--llm-title` still adds a model title for a trip.

### Films say which release made them

A film's span ends on its last picture, so its dates never said when it was made. Every uploaded
film is now tagged with the release that made it and the day it finished, on the server's clock:
`immich-memories/version/1.0.0` and `immich-memories/generated-on/YYYY-MM-DD`. These come on top of
`immich-memories/generated`, need the same `tag.create` and `tag.asset` permissions, and don't
wait for `upload.film_tags`. Runs now record their release; a run made before this one has none,
so uploading it later adds the day tag only. The store gains one column on its first start.

### Films render at 30 fps unless most of the footage is faster

Before, one 60 fps clip, or one slow-motion clip, made the whole film 60 fps and doubled the work
of every frame. Now a film is 30 fps unless more than half of its video seconds are 50 or 60 fps
footage. Slow motion counts as 30. Footage that is all 24 or 25 fps keeps its rate. Photos follow
the film. Nothing to configure; a film cut mostly from 60 fps video still comes out at 60.

### Landscapes drift instead of zooming

A still with nobody in it (a landscape, a building, a plate) used to push 25-35 % into its
centre, the same move a person gets. It now mostly pans gently along its long side at a 12-15 %
zoom, and now and then zooms softly by the same amount. Stills with people move as before.
Re-render a cut to get the new moves.

### Runs remember everyone they were about

A run with several `--person` names used to keep only the first. Runs now keep every name:
`runs list --person Pat` finds a film about Kit and Pat, `runs list` and `runs show` print
`Kit, Pat`, and the web run list names them. The match ignores case. Runs from before the upgrade
keep their one name and are still found under it.

### Three commands exit 1 when they fail

`auto test-notification` exits 1 when nothing was sent, including when notifications are off or
have no URL. `music search` exits 1 when no track matches, `music add` when the mix fails. A
script that ran them and ignored the outcome now sees it.

### Settings shows your config warnings

Settings has a **Checks** section: what loading the config warned about (removed, unknown and
no-longer-supported keys) and the preflight results, the same lines the server log carries.
**Caches** also lists the prepared-source cache, so it can be cleared from there instead of by
deleting `<cache.directory>/prepared-sources` by hand.

### Films you ask for don't hold back the schedule

A forced film (`auto run --force`, **Run this suggestion** in the web UI, or the new
`POST /api/trigger?force=true`) skips the cooldown and no longer starts it, so the next scheduled
run goes ahead. Only unforced runs count toward the cooldown: the built-in timer, an installed
job, a plain `POST /api/trigger` and `auto run` without `--force`. Forced films still count for
the rotation rules. The trigger's `202` answer carries `"forced": true` or `false`. A scheduled
call without the parameter behaves as before. The store gains one column on its first start; past
attempts count as they did.

### A reader that stops answering leaves the film to the rules

On Full, a reader host that goes away (connection refused, DNS failure, timeout, or a 5xx its
retries can't wait out) used to end the run partway through selection. Now the run logs
`Reader unreachable at ...` once, stops calling that reader for the rest of the run, and finishes
with the rules: the rules draft of the cut, and a rules plan if the reader dropped mid-plan. The
run's warnings say so. A rejected key, a missing model or a refused request still stops the run.

### A bad clip leaves the film, the film still ships

A clip that decodes to no frame used to freeze the film on the frame before it, or go black, for
the clip's whole length. It now leaves the film, the transition leads into the next clip, and the
log names the clip and the seconds lost. A Live Photo whose motion fails, at preparation or at
assembly, plays as its still in the same slot; if the still fails too, it leaves the film. A
picture whose preview Immich no longer has is dropped instead of failing the run. A title card
that gives no frame, or a film with nothing left, still stops.

On an FFmpeg built without the `drawtext` filter, captions are drawn as images instead of breaking
every captioned clip.

### More of the render runs on the GPU

On a render worker (CUDA) and on a Mac (VideoToolbox), clips stay in GPU memory from decode to
encode: scaling, turning a sideways phone clip upright and the blur fill. Tone mapping and HDR/SDR
conversions run on the GPU through libplacebo, and photo moves and Live Photo merges do too. The
app probes these GPU paths once per process and keeps the CPU path when the FFmpeg build or the
device lacks one, or when GPU tone mapping doesn't match the CPU colours. Nothing to configure,
with one exception for your own NVIDIA manifests:

- **Add `graphics` to `NVIDIA_DRIVER_CAPABILITIES`** (`compute,video,utility,graphics`) on the app
  and render worker containers. GPU tone mapping needs Vulkan, which the NVIDIA runtime only
  mounts with that capability. The shipped Compose, Kubernetes and Terraform files already set it.
  Without it, tone mapping stays on the CPU.

Torch, OpenMP and BLAS thread pools now follow the container's CPU limit instead of the host's
cores. The shipped render worker manifests request 2 CPUs with an 8-CPU limit. Keep the app,
inference image and render worker on the same release: the inference service now serves the
obstruction head from the same encoder pass as the other heads (one DINOv2 pass per picture). An
older inference image still works; the app then runs that head itself.

### `--years-back` means the same years for every film

`--years-back N` is the film's year and the N before it, for every film type. A holiday film used
to count its own year as one of the N, so the same number now gives one more holiday. For the five
holidays `--years-back 5` gave on 1.0.0-rc.10, pass `--years-back 4`.

### A person whose Immich face changes stays one person

Immich retires a face id when you merge two people, re-cluster or delete a face. The app now
follows the person to their live face wherever it reads Immich's people (the People page,
starting a film, automation, `people scan`), keeps their relationships and answers, and never
splits them into a second entry. No rescan needed. Anything ambiguous is flagged on the People
page. The People editor also suggests the relationships your confirmed family implies
(grandparents, cousins, in-laws); nothing is stored until you accept one.

### The maximalist Kubernetes overlay holds no Secrets

`deploy/kubernetes/overlays/maximalist` no longer lists `render-worker-secret.yaml` or
`maximalist-secret.yaml`: it builds straight from the checkout, like the base. Create its three
Secrets with `kubectl apply -f`, each from its example, before applying the overlay
([the walkthrough](../reference/cluster-example.md#configure-your-endpoints-and-access)).
Secrets already in the cluster stay where they are. If you apply with `--prune`, create them
separately first, or the prune removes them.

## From 1.0.0-rc.9 to 1.0.0-rc.10

Nothing to migrate by hand. These are the changes you will notice, and the keys that control
them.

### Docker host port

New Docker installs publish host port **22830**; rc.9 and earlier used **8080**. This covers the
release Compose files, the offline Compose example and the Unraid template. An existing install
keeps whatever mapping it has: pulling the new image changes nothing, and an existing Unraid
container keeps its **Extra Parameters**. Only when you replace or regenerate the Compose file do
you need to carry your old `ports:` line over, as [Docker](#docker) below describes. The
container port, native installs and Kubernetes stay on 8080.

### Films in Immich

An uploaded film now gets a description: its title (and subtitle, if it has one) and its
one-line story summary, joined with ` · `. Writing it needs `asset.update` on the key. A key
without it still uploads the film and replaces the earlier render; the run warns and the film has
no description. Add `asset.update`
to the [upload set](../docker.md#the-api-key) if you want descriptions.

Tags for the film's memory type, its years and its named stories (birthdays, visits, trips) are
opt-in. They go under `immich-memories/type/`, `immich-memories/year/` and
`immich-memories/story/`, and need `tag.create` and `tag.asset`:

```yaml
upload:
  film_tags: true
```

Both apply to new uploads and re-renders. Films already in Immich are left as they are.

### Titles

Year, month, season, person, people, birthday, holiday and on-this-day films are titled by
the app, in the film's language: `Kit's birthday · 2026`, `Kit · July 2025`,
`Kit & Pat · 2025`, `Christmas · 2019–2025`. A reader is no longer asked for these, and they get
no subtitle unless you type one. Special days still get the reader's title when one is enabled,
trips do with `--llm-title`, and an album film keeps its album's name. A film for either of two
people now joins their names with `&`, like a film for both.

### Holiday films read every year

A holiday film used to read the five years before it. It now reads every year your library has
around the day, so `generate --holiday` without `--years-back` covers your whole library. Pass
`--years-back 5` to keep the old span (on 1.0.0, see
[`--years-back`](#--years-back-means-the-same-years-for-every-film)). The day itself leads each year,
each year gets an even share of the film, and the title is the holiday's name with the years the cut shows. The timer
only proposes a holiday when the day stands out in your pictures in at least three years.

### Live Photo motion has one floor

`advanced.analysis.live_photo_min_clip_seconds` now applies to every Live Photo clip, a stitch
of nearby Live Photos or one Live Photo's own clip, and its default drops from 3.5 to 2.5
seconds. A clip shorter than that plays as its still: a 1.2-second clip used to slip through as
a burst's fallback and read as half a sentence. A lone Live Photo whose clip lasts 2.5 seconds
and moves still plays. If you set the key yourself, the same value now also gates lone clips;
remove it to take the new default.

### Another 10 GB of cache for re-renders

A re-render now reuses the sources an earlier run prepared (cut segments, photo clips, Live
Photo merges) from `<cache>/prepared-sources`. That cache can grow to 10 GB on the cache volume,
next to the preview and video caches. On a tight volume, lower it or turn it off with `0`:

```yaml
advanced:
  analysis:
    prepared_source_cache_max_size_gb: 5
```

It is also off when `cache.video_cache_enabled` is false.

### The preview cache holds a whole library

`cache.thumbnail_cache_max_size_mb` now defaults to 30 GB (was 10 GB). A year, a lifetime or a
captioning pass reads a preview of every picture in scope, about 0.35 MB each, so 10 GB evicted
previews a library over about 30,000 pictures still needed, and the next film downloaded and
captioned them again. If you set the key yourself, your value still wins. Plan disk as about
25 GB plus 0.35 GB per 1,000 pictures and videos.

On Kubernetes the base cache claim (and Terraform's `cache_storage_size`) goes from 30Gi to
60Gi. Applying the new manifests asks the existing claim to grow: that works only when its
StorageClass allows volume expansion. If yours doesn't, keep 30Gi with a patch in your overlay
and lower the caps to fit, for example `thumbnail_cache_max_size_mb: 15000`.

### Generated music

`audio.music_block_seconds` now defaults to 240 (was 120), so a film up to four minutes gets one
ACE-Step take instead of several joined ones. Longer films get takes that share one style, tempo
and key, joined on a bar line. When the app picks the style itself, it picks acoustic,
electronic or piano; jazz, rock, orchestral and metal play only when you ask for them. If you set
`music_block_seconds` yourself, your value still wins.

### Settings the web UI no longer changes

The render worker's address and token, the local model server and the paths to programs and
model files (`render.worker_base_url`, `render.worker_token`, `llm.local_server`,
`triage.encoder`, `free_text.wordnet`, `editorial.laya_checkpoint` and the three
`editorial.preparation` paths) are now read only from `config.yaml` or the environment. If you
saved one of them from the Settings page on an earlier release, the app ignores it at startup and
logs a warning naming the key: move the value into `config.yaml` or the environment and restart.
[Network security](../network-security.md#settings-only-the-operator-sets) says why.

### New opt-in key

`advanced.analysis.forwarded_copies_when_short` (default `false`) lets forwarded copies and saved
images fill a week, month or year that has no camera picture. A copy is dated when it was
received, so an old photo shared again can land in the wrong year.

## Security changes in 1.0

Five behaviours changed for security, without a deprecation period. Each one has a fix.

- **Credentials in `immich.url` stop startup.** Remove the username and password from the URL
  and use `immich.api_key`. This also applies to each account's URL under `immich.accounts`. If a
  reverse proxy requires URL credentials, give the app a private route to Immich that accepts
  its API key.
- **`auth.public_url` restricts accepted hosts.** With authentication enabled, requests are
  accepted only for its hostname, localhost and the entries in `server.allowed_hosts`. Any
  other host gets HTTP 421. If you also open the app by a LAN IP or another hostname, add those
  addresses to `advanced.server.allowed_hosts` before upgrading.
- **`/health` hides details without a session.** With authentication enabled, `/health` and
  `/health/ready` keep their status codes and JSON fields, but return `null` for
  `configuration`, `immich` and `immich_reachable` unless the request has a valid session. Use
  the HTTP status for probes; sign in to read the detailed diagnosis.
- **Some settings are config-file or environment only.** `render.worker_base_url`,
  `render.worker_token`, `llm.local_server`, `triage.encoder`, `free_text.wordnet`,
  `editorial.laya_checkpoint`, `editorial.preparation.detector_python`,
  `editorial.preparation.detector_cache_dir` and `editorial.preparation.marqo_onnx` can no longer
  be saved from Settings or the web API. Values you saved there earlier are ignored at load, with
  a warning that names the keys. Move each one to `config.yaml` (under
  `advanced:` where the [reference](../../reference/config-reference.md) puts it) or to its
  `IMMICH_MEMORIES_<SECTION>__<FIELD>` environment variable.
- **Request bodies are capped at 4 MiB.** Every HTTP request, including reads and sign-in pages,
  accepts a body up to 4 MiB and larger ones return HTTP 413. The soundtrack upload route keeps
  its separate 64 MiB file limit.

## HTTP monitoring

For custom Kubernetes or Terraform deployments, set liveness to `/health/live` and readiness
to `/health/ready` before applying the new image. Both accept the pod IP in the probe's `Host`
header. The shipped manifests already use these paths.

A probe still using `/health` can receive HTTP 421 when `auth.public_url` or
`server.allowed_hosts` restricts the accepted hosts. This can keep the pod unready or make
Kubernetes restart it. Change the probe paths in the manifests or Terraform that own the
deployment. `/health` is a compatibility endpoint, not a readiness check.

## New automatic films

The daily timer (`auto`) now looks for five more kinds of film. They are on by default, so an
install with the timer starts getting them. Each has a key under `advanced.automation` that
turns it off:

| Film | Key |
|---|---|
| The season that just ended | `detect_seasons` |
| A holiday across the years | `detect_holidays` |
| A new or grown Immich album | `detect_albums` |
| Last month's film of each person close to you | `detect_person_monthly` |
| Months of this year and last that never got a film | `backfill_months` |

```yaml
advanced:
  automation:
    detect_seasons: false
    detect_holidays: false
    detect_albums: false
    detect_person_monthly: false
    backfill_months: false
```

See [automation](../../make/automate.md) for what each one proposes.

## Temporary working files

Keep cache and output directories on mounted storage with free space. At startup the app and
workers put Python and child-process temporary files in a private `scratch` directory on their
configured storage. An existing directory with group or other access is refused. Setting
`TMPDIR` does not override this startup choice.

See [temporary working files](./storage-backups.md#temporary-working-files) for the locations
and interrupted-run recovery.

## Job progress files

The web job directory becomes accessible only to the app account when the web server opens it.
Existing job history is kept, including older progress files. The parent cache folder keeps its
permissions.

Files written by `runs render --progress-file` are readable only by the writing account (0600).
Run a file watcher as that account. Old progress files outside the web job directory keep their
permissions until rewritten; restrict them yourself if they contain private output paths.

## API key permissions

Existing keys with **All** permissions continue to work. Preflight now warns about their broad
access; replace them with the [documented read set](../docker.md#the-api-key), adding upload
rights only when needed. Run `immich-memories config test` after changing a key.

Missing read permissions stop a cut before it starts. Missing upload or tagging permissions
keep the completed film locally with a download option and a specific delivery message.
Without `asset.delete`, previous versions remain in Immich. Partner keys need only read rights.

## Docker

Back up while the old release is still running:

```bash
docker compose exec immich-memories immich-memories store backup
docker compose cp immich-memories:/home/immich/.immich-memories/backups ./backups
```

Keep that backup and manifest. Download the new release's Compose assets and set
`IMMICH_MEMORIES_VERSION=X.Y.Z` in `.env`, without the `v` prefix. That one value selects matching
app, inference and standalone worker images; the CUDA file adds the inference CUDA suffix.
Keep your chosen `COMPOSE_FILE`, credentials and saved Settings. If you use a single-file export,
regenerate it with the new version and preserve its private settings key.

**Keep your existing host port when replacing or regenerating Compose files.** From 1.0.0-rc.10
on, the release Compose files and the Unraid template publish host port **22830**; 1.0.0-rc.9 and
earlier published **8080**. Copy your current `ports:` mapping into the new file before starting
it, including the bind address. For example, an existing `127.0.0.1:8080:8080` can stay exactly
that. The last number is the container port, which remains 8080. An image-only upgrade keeps the
existing mapping, and an existing Unraid container keeps its **Extra Parameters**.

If you choose to move an existing install to 22830, update browser bookmarks and any host-based
reverse proxy, tunnel or firewall rule that names the old port. Proxies that connect directly
to the app container still use 8080. Then upgrade:

```bash
docker compose pull
docker compose up -d
docker compose exec immich-memories immich-memories models fetch
docker compose exec immich-memories immich-memories preflight
```

Images tagged `nightly` or `nightly-YYYYMMDD` are daily builds of `main` for testing what is
coming. They are not for production: pin a release version.

Config and films survive a recreate.
`models fetch` checks the new release's pins and downloads only changed files.

## uv / pip

Back up before changing the installed package:

```bash
immich-memories store backup
```

The native install pins a version. `uv tool upgrade` keeps that pin, so replace it by running the
current package command for your platform:

<InstallationFiles kind="native" />

Keep any extras you added: on Apple Silicon with OIDC, change `[all-mac]` to `[all-mac,auth]` and
retain `--with "laya-mlx>=0.2,<0.6"`. An Intel Mac installs `[music,auth]` instead
([Intel Mac](../uv-pip.md#intel-mac)). This updates the app environment and leaves its configuration and store
in place. See [uv's version-constraint rule](https://docs.astral.sh/uv/guides/tools/#upgrading-tools).

For pip, run `python -m pip install --upgrade` inside the app's virtual environment with the same
quoted package and version specification shown above. Keep the same extras; Apple Silicon GPU/Full
also needs `"laya-mlx>=0.2,<0.6"` in that environment.

Then verify the new model pins and installation:

```bash
immich-memories models fetch
immich-memories preflight
```

## Kubernetes and Terraform

Back up, change the pinned image tag, apply, then run `models fetch` and `preflight` in the app
container. The base init container skips fetching when its required paths are present, so changed
pins need the explicit fetch. The generated GPU setup runs `models fetch --detectors --laya`
whenever its model init container runs, verifying existing artifact digests.
See [Kubernetes upgrades](../reference/kubernetes-operations.md#upgrading-and-rollback) or
[Terraform upgrades](../terraform.md#upgrading).

### Kubernetes scratch permissions

Set this pod-level policy in custom manifests too (Terraform: `fs_group_change_policy`):

```yaml
securityContext:
  fsGroup: 1000
  fsGroupChangePolicy: OnRootMismatch
```

With the default `Always` policy, every pod start can widen the `scratch` directory in the cache
from 0700 to 2770. The app narrows it back to 0700 at startup when it is a real directory owned by
its own user, so nothing needs repairing by hand. It holds only throwaway temp files.

A symlinked `scratch`, or one owned by another user, is still refused with
`Runtime scratch storage must be a private directory.` Check that the mounted path is a plain
directory owned by UID 1000 (`ls -ld <cache>/scratch`), and remove or rename it if it is not. The
inference service uses `<inference cache>/scratch` and the render worker
`<worker directory>/scratch`.

A CSI driver that handles `VOLUME_MOUNT_GROUP` itself controls the ownership changes. See
[Kubernetes volume ownership rules](https://kubernetes.io/docs/tasks/configure-pod-container/security-context/#configure-volume-permission-and-ownership-change-policy-for-pods).

## Upgrading Immich from v2 to v3

Leave version detection on auto:

```yaml
immich:
  api_version: auto
```

After upgrading Immich:

```bash
immich-memories config test
```

This read-only check prints the resolved v2/v3 contract. Overrides are for troubleshooting a
proxy, not an upgrade step. Originals are unchanged.

### Immich 3.3

- **Country names.** Immich 3.3 stores GeoNames' English country names ("The Netherlands",
  "Turkey", "Cabo Verde"). The app reads those and the earlier names alike, so titles and captions
  still translate the country.
- **Stacks.** Add `stack.read` to the key if you want a stack (an edit and its original, a burst)
  to play as its top picture. It is optional: without it the run logs one warning per account and
  treats every stacked picture as its own candidate.
- **Native people sharing** is tested on 3.3.3. It also accepts 3.3.0-rc.1, later
  3.3.0 release candidates and every 3.3 release. See [A second Immich account](../multi-account.mdx).

### Immich 3.4 and 4.0

- **Nothing to change.** `api_version: auto` detects 4.x and sends it the same requests as 3.x.
  4.0 is supported from its release candidates on and tested on 4.0.0; run
  `immich-memories config test` after the upgrade to see the server version it found.
- **Native people sharing** works on 3.4 and 4.x the same way it does on 3.3. Earlier releases of
  the app refused both.
- **Film descriptions** go out as `PATCH /assets/{id}`, the method Immich 4 documents. Immich 3
  serves it too, so the API key needs no new permission.

## Scheduled runs

A schedule set up with `auto install` before 1.0 has `--cooldown 24` written into its command, which
overrides `automation.cooldown_hours`. Rerun `immich-memories auto install` so the scheduler uses
`automation.cooldown_hours`, then run the activation command it prints.

## Config compatibility

A section, a key or a choice this version doesn't know is ignored with a warning, wherever it is
set: in `config.yaml`, the environment or Settings. So a setting from a newer version doesn't stop an
older one; it uses the default instead. Three things still fail startup: a value that is wrong in any
version, such as a negative length; an unknown choice in `auth`, `server`, `database`, `immich`,
`network`, `render`, `llm` or `defaults.sharing`; and an unknown key in `auth`. A renamed setting can stop taking effect, so check the release notes. A removed key
is dropped with a warning at startup that names it and says what to do, for example:

```text
Ignoring config keys that no longer exist in config.yaml; delete them to silence this:
  audio.music_volume_db: nothing read it; remove it from your config
  defaults.output_orientation: use output.orientation instead
```

Delete the key once you've read why.

The low-end tier is `basic`. A `tier: nas` in YAML, `IMMICH_MEMORIES_TIER=nas`,
`IMMICH_MEMORIES_DEPLOYMENT_TIER=nas` or a saved Settings value of `nas` stops startup with
`tier 'nas' is now called 'basic': set tier: basic`. Change the value to `basic`.

The reader only runs with `advanced.llm.enabled: true`. A config that sets `advanced.llm.base_url`,
`model` or another reader field without it keeps the reader off: model titles, music mood and model
selection stay off, startup logs a warning naming the fields it found (never their values), and
`preflight` reports **Reader configured but disabled**. Add `enabled: true` under `advanced.llm`.
See [enabling a reader](../config-file.md#enabling-a-reader).

The store upgrades its schema when opened. Keep a backup and its manifest from before an update. Going
back to an older app never downgrades that schema: the older app uses the store as it is, or refuses it
([Rollback](#rollback)).
Keep the app, inference image and render worker on matching version tags.

## Rollback

From 1.3 to 1.2.1 or later, change the version and start the app, as in [Try the beta](../beta.md#go-back).
You keep everything, and a later upgrade picks up where you left off.

An older version that can't use the store says `was upgraded by a newer version of Immich Memories` and leaves it as
it is. 1.2.0 and everything before it do that with a store from any later release. On 1.2.0, move to 1.2.1.
For an older one, restore the backup from before the upgrade: the message names it, if it finds one. What the
app recorded after that backup is lost.

Stop the app before restoring. [Container restore](./storage-backups.md#restore)
uses a one-off process, not `exec` in the running app.

For Docker, use this order. The backup and its manifest must be together on the mounted config
volume. Replace the example backup name with yours (`.dump` for PostgreSQL):

```bash
docker compose stop immich-memories
# Set IMMICH_MEMORIES_VERSION in .env to the old release (no v prefix).
# For single-file/custom installs, set matching app, inference and worker image tags.
docker compose pull
docker compose run --rm immich-memories immich-memories store restore \
  --from /home/immich/.immich-memories/backups/store-20260930T090000Z.db --force
docker compose up -d
docker compose exec immich-memories immich-memories preflight
```

Python:

```bash
uv tool install --force --python 3.13 "immich-memories[all]==X.Y.Z"
```

Kubernetes/Terraform: restore the old image tag and apply, then restore the old store backup with
that release. Never run a schema downgrade: it can drop tables and rows.

## Inspecting the store before an upgrade

`store status`, `store backup`, `config show` and `preflight` read the existing schema without
upgrading it, including saved settings. A revision mismatch reports the actual and expected
schema. Back up first; `ui`, `generate`, `auto` and the explicit `store migrate` command upgrade
the configured store before writing.
