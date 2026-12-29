---
title: What's new in 1.2
sidebar_label: '1.2'
description: What you can do in Immich Memories 1.2 that you couldn't in 1.1, one line per feature, with a link to each.
---

import Video from '@site/src/components/Video';

# What's new in 1.2

Coming from 1.1? Read [Upgrading from 1.1 to 1.2.0](../run/maintenance/upgrading.md#from-11-to-120)
first: back up the store, and a few defaults moved.

1.2 is about the edit: how shots share the screen, join and sit on the music. Two portraits that used
to be two narrow strips now look like this:

<Video title="Two portrait photos of one bridge slide in side by side in a landscape film, hold still, then slide out" src="/demo/examples/two-portraits.mp4" poster="/img/examples/two-portraits.jpg" controls playsInline width="100%" />

And the cuts follow the song (turn the sound on):

<Video title="Four shots from a summer film: two cuts, then a fade, each on a beat of the song" src="/demo/examples/joins-on-the-beat.mp4" poster="/img/examples/joins-on-the-beat.jpg" controls playsInline width="100%" />

Known in 1.2: a fade in an HDR film dips too dark in the middle (render with `--transition cut`), and an HDR photo
looks too dark in a standard film (make the film HDR).

## Films

- **Portrait shots share the screen.** In a landscape film, two or three neighbouring portrait shots of
  one occasion play side by side (landscape shots stack in a portrait film), and the time they free goes
  to more shots. A lone portrait photo gets a partner the film left out.
  [Portrait shots](../make/photos-and-live-photos.md#portrait-shots-share-the-screen)
- **Cuts on the beat.** The music is picked or made before the film is drawn, so cuts land on the
  track's beat. [Cuts on the beat](../make/titles-maps-music.md#cuts-on-the-beat)
- **One song per film, from ACE Music V1 Flash.** After `make install-flash`, a Mac with 16 GB or more, or
  an NVIDIA GPU, writes a song as long as the film. ACE-Step still works, is deprecated and goes in the
  next major version. [Generate a soundtrack](../better/music.md)
- **An album of a trip is a trip.** A holiday you put in an album now gets the map, the stops and the
  chapters of a trip film, under the album's own name. [An album that is a trip](../reference/film-types.mdx#an-album-that-is-a-trip)
- **Joins that read the shots.** The default `smart` transition cuts inside a moment, fades
  between moments, fades longer across days and dips to the fade colour around dividers and map
  moves. `defaults.transition: dip` dips everywhere. [How shots join](../make/titles-maps-music.md#how-shots-join)
- **Sound that leads its picture.** Between two videos, speech starts a moment before its picture,
  or carries over the next one until the word is done. Nothing to set. [Sound at a join](../make/titles-maps-music.md#sound-at-a-join)
- **An ending with something in it.** The last picture plays on while it softens and goes to white, in
  2.5 seconds. It used to be 7, mostly still blur; the rest goes to pictures.
  [The ending](../make/titles-maps-music.md#the-ending)
- **The orientation that fills the screen.** An automatic film is portrait or landscape by how much of
  the screen its shots fill, second by second. Shots used to be counted, so eight short portrait photos
  could turn six long landscape videos into strips. [Portrait or landscape](../get-started/first-film.mdx#portrait-or-landscape)
- **A new bundled library, music-v5.** 79 tracks made with Flash, in five moods, trip hop and drum
  and bass included. 49 run about 90 seconds and 30 about 4 minutes: a film over about 83 seconds
  plays a long one, so it repeats less. [Music](../make/titles-maps-music.md#music)
- **Unfinished periods wait.** A film of a period that isn't over, plus 3 days for late uploads, is
  refused with the day it becomes possible. `--allow-unfinished-period` (web: **Make it anyway**)
  makes that one film now. [A period that is not over yet](../make/cli/generate.md#a-period-that-is-not-over-yet)
- **Films dated by what they are about.** An On This Day film lands on that day this year, any other
  film at the end of its period. `upload.film_date: created` dates it when it was made.
  [Automatic films](../make/automate.md)
- **One story can't take half the film.** A story's share of the time follows its share of the shots,
  so long videos of one weekend leave room for the rest of the month.
  [Length and filler](../reference/selection-internals/length-and-filler.md)
- **Long trips keep their days.** When a long trip is cut to size, a day keeps its only shot while
  another day has several to give, and starred pictures go last.
  [Length and filler](../reference/selection-internals/length-and-filler.md)
- **Every year keeps its shot.** In a film that gives every year a shot, like On This Day, a year's only
  shot stays when it repeats a shot of the year before: it is only swapped for a picture of the same
  year. A picture held back for family viewing still leaves. So does a clip that looks like an app's
  export: a real picture of that year takes its place, or the year is left out.
  [Duplicates](../how-it-chooses/family-audience-duplicates.md)
- **Year cards for every year, or none.** A film from 2008 to 2025 used to name one year and skip the
  others. [Titles and cards](../reference/output-rendering.md)
- **Special days have a name without a model.** The holiday or the date ("Christmas · 2021"), in the
  film's language. [Titles and language](../make/titles-maps-music.md#titles-and-language)
- **One way to write a day.** Titles and captions put the day first: "21 July", in English too, and the
  way each language does it elsewhere. [Titles and language](../make/titles-maps-music.md#titles-and-language)

## Automation

- **One film per trip.** A trip and the album you made of it no longer both get a film, and neither do
  two albums of the same pictures. [Which one is made](../reference/automation-contract.md#closeness)
- **The nightly run keeps preparing the library.** After its film, a scheduled run prepares the rest
  of the library, newest first, until 4 hours after it started. `advanced.automation.prepare_hours`
  sets the window, `0` stops after the film. [After the film](../make/automate.md#after-the-film-preparing-the-rest-of-the-library)
- **No more two-photo films nobody asked for.** When a candidate's cut comes out too thin, the nightly run
  tries its next one, up to three. [When a film comes out too thin](../make/automate.md#when-a-film-comes-out-too-thin)
- **Bigger films first.** The nightly film used to prefer what was new that day, so On This Day came every few
  days and an old trip hardly ever. Last month, a birthday and the season that just ended still come first.
  Then On This Day comes once a week, a special day comes around its date and a holiday within 10 days or
  not at all, and other nights go to the fullest film still waiting, however old. Short films wait for a
  night with nothing bigger.
  [How it picks one memory](../make/automate.md#how-it-picks-one-memory)
- **On This Day is about the day.** Pictures of the date come first, the days beside it only fill what's
  missing. [On this day](../reference/film-types.mdx#on-this-day)
- **An Immich restart costs time, not shots.** A film waits up to 15 minutes for an Immich that stops
  answering, and so does the start of the nightly run. If shots are still missing after that, an automatic film isn't
  kept or uploaded, and one you asked for says how many.
  [When Immich restarts during a film](../make/automate.md#when-immich-restarts-during-a-film)
- **A film you make by hand leaves the schedule alone.** `generate --source=auto` run by hand no
  longer starts the daily cooldown, so that night's scheduled film still comes.
  [How it picks one memory](../make/automate.md#how-it-picks-one-memory)

## Free-text requests (highly experimental)

A film from a sentence can still get your request wrong: preview it first.
[A film from a sentence](../make/free-text.md)

- **Seasons and months.** "This winter" is one winter, "the lake in summer" is every summer and only the
  summers. A time it can't date makes no film, and the preview quotes the words.
  [Saying when](../make/free-text.md#saying-when)
- **A season follows the calendar.** "Summer" in a sentence is 21 June to 22 September; a season film
  keeps its three whole months. A year you write is closed at both ends, so "from 2022 to 2024" stops on
  31 December 2024. [Seasons, months and years](../reference/sentence-parser.md#seasons-months-and-years)
- **People by role, in every language.** "Mon fils" finds the same person as "my son", by the role in
  your people: someone registered only as "child" answers to "my son" and "my daughter" alike. When nobody
  has the role, there is no film and the preview says so. "Nobody in the photos" checks the faces.
  [Saying who](../make/free-text.md#saying-who)
- **Every word counts.** "Sunset on the beach" needs a sunset and a beach. When no picture shows both,
  there is no film and the preview says what it found. [Saying what](../make/free-text.md#saying-what)
- **What you leave out stays out.** "Without Alex" or "no cars" holds for every kind of film a sentence can
  become. [Leaving things out](../make/free-text.md#leaving-things-out)
- **"No children" checks the faces.** It leaves out everyone in your people who was under 18 on the day of the
  picture, also when the caption doesn't mention them. [Leaving things out](../make/free-text.md#leaving-things-out)
- **Less work on a big library.** A request reads Immich's timeline once, and no longer keeps the preview
  of every picture in memory.

## Setup and platforms

- **Immich 4.0.** Works from its stable release with `api_version: auto`, and CI also runs Immich's
  newest release candidate. [Immich version support](../run/tested-deployments.md#immich-version-support)
- **Intel Macs get a reduced native install.** `immich-memories[music,auth]` on Basic renders,
  titles, maps, uploads and runs the web UI; Docker covers the rest. [Intel Mac](../run/uv-pip.md#intel-mac)
- **Intel Quick Sync and Vulkan in the image.** On an Intel GPU from Tiger Lake on, Docker now picks
  Quick Sync by itself to encode the film, and Vulkan runs title effects and HDR tone mapping. [Intel Quick Sync](../run/hardware.md#intel-quick-sync-and-amd-vaapi)
- **The log names the encoder.** Each render says which encoder and backend made the film, and why
  when it didn't use the hardware you asked for. [Verify it](../run/hardware.md#verify-it)
- **Flash music from a Mac, for other hosts.** `advanced.ace_step.flash_api_url` lets a server that
  can't run Flash take its music from a Mac that can. [Flash from a Mac](../better/music.md#flash-from-a-mac-for-other-hosts)
- **Python 3.13.** The images run 3.13 and the native install uses it; 3.11 and 3.12 still work.
  [Upgrading](../run/maintenance/upgrading.md#native-installs-move-to-python-313)
- **A page for package maintainers.** What an app-store package or template has to keep (Umbrel,
  CasaOS, Unraid, TrueNAS and the rest). [Packaging](../run/packaging.md)

## Web app

- **A fresh install points to Settings.** Before Immich is connected, the Create page links to
  Settings instead of showing an error. [Quick start](../get-started/quick-start.md)
- **The public Immich URL, where it matters.** When the Immich address is a LAN name, Settings asks
  for the public one (`immich.public_url`), and **Open in Immich** and notification links use it.
  [Config file](../run/config-file.md)
- **An empty cut says why.** When every picture is dropped, the Create page and the CLI count each
  reason, and offer the fix for forwarded or downloaded copies (`--accept-any-provenance`).
  [What it looks like](../make/web-ui.mdx#make-and-adjust-a-film)
- **Make it anyway stays with its film.** After a reload the form still holds the refused request, with
  the box unticked. Change the form and the box goes away. [The web UI](../make/web-ui.mdx)
- **Shots at their real times.** The run page and `runs story` list a finished film's shots when the film
  plays them, maps and cuts on the beat included. [Runs](../make/cli/runs.md)
- **Runs names the album** a film was made from, and the player has **Use this track** for the track you
  just previewed.
- **Reasons and warnings in your language.** A refused cut, a suggestion, a run's warnings and a picture
  left out all say why in the page's language.
- **A trip's length counts its maps.** The length shown before you render a trip includes the map flights.
- **The header and the render form fit a phone** in every language.
- **A short survey, once per version.** The CLI and the web UI show a link to an anonymous survey;
  the app sends nothing. `immich-memories survey --never` stops it. [The user survey](../run/survey.md)

## Fixes worth knowing

- **Privacy mode blurs large videos as much as photos.** A 4K video in a 1080p film was blurred too little.
  [Upgrading](../run/maintenance/upgrading.md#privacy-mode-blurs-large-videos-properly)
- **A silent map server** no longer holds a film forever: the map card gives up and plays on a plain background.
- **A render stopped during its music step** ends as cancelled. It could upload a film without music.
- **A film's warnings are its own.** The checks its first draft failed no longer show on the finished film.
- **HDR films open as bright without a GPU as with one.** The title of an HDR film rendered on a CPU
  used to be far too dark.
- **A slow machine finishes its film.** FFmpeg is stopped when it stalls, not after a fixed time.
- **Films from a render worker** name the same places as films made by the app, and frame cropped
  iPhone clips the same way. [Upgrading](../run/maintenance/upgrading.md#a-render-worker-draws-the-apps-place-names)
- **One month that can't be read** no longer ends the nightly preparation of the library, and one picture
  that can't be read no longer keeps its month from being read. The month is read again once the picture is.
- **A blurry picture** no longer joins a shared screen, and a sharp portrait marked as blurry can get
  its shot when the film has room.
- **One bad picture leaves the film, not the run.** A preview that can't be decoded drops that
  picture with its reason, and the film is made without it.
- **Live Photos without timestamps** play as their still instead of ending the run.
- **iPhone gain-map JPEGs** come out upright, with their HDR.
- **Copied video cuts** start on their window, not on the keyframe before it.
- **Short clips keep their whole crossfade** of sound.
- **A stay's place name** is its village, not the town around it.
- **A pinned hardware backend** (`hardware.backend`) that can't encode falls back to other
  hardware that works, and preflight warns, where it used to drop to software.
