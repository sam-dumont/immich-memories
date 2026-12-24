---
title: Titles, maps and music
description: Change your film's title, language, soundtrack and optional trip maps.
---

# Titles, maps and music

These are render choices. You can change them after reviewing the cut, without asking the app to choose the shots again.

## Titles and language

Under **Render**, type a **Title** and **Subtitle**, or leave them empty for the app's own. The
app titles a film by what it is and when, in the film's language. No model writes these:

| Film | Title |
|---|---|
| A year, month or season | its period: "2025", "July 2025", "Summer 2025" |
| One person | first name and year: "Kit · 2025"; with no dates, the first and last year their pictures show: "Kit · 2003–2026" |
| Several people | every first name, whether you picked them by name, group or expression: "Kit, Pat & Lou · 2025", with the same span of years when you gave no dates |
| A birthday | whose it is and the year being celebrated: "Kit's birthday · 2026" |
| A holiday | its own name and the years the cut shows: "Assomption · 2015–2026" |
| On this day | the day and its span of years: "October 15 · 2012–2025" |
| A special day | its occasion: "Naissance de Kit", "Kit's birthday", or what the reader named the event; with no title in the film's language, the holiday it fell on ("Christmas · 2021") or its date ("June 24, 2021") |

A title too wide for one line breaks at its "·", and the dot goes: "October 15" over "2012–2025".

Nothing goes under the title unless you type a subtitle, or turn on `title_screens.llm_titles`
(experimental, off by default). Then an optional [text reader](../better/reader.md) writes a few
words under a typed film's title from what the period was about ("Kit learns to swim"), and names
special days, from their stories, people and places. The reader may answer nothing, and a line
that names a date, lists two places or more, names someone the film's facts don't, says the title
again or says nothing in particular ("days at home and outings") is dropped: the title then stands
alone. A reader title keeps the year the template title
would show; one that drops it falls back to the template. A reader subtitle may only carry dates,
places, people and words the film's facts use: a mood line the facts don't back ("salt air and
golden light") is dropped and the title stands.

Films speak English (`en`), French (`fr`), Dutch (`nl`), German (`de`), Spanish (`es`), Italian
(`it`), Brazilian and European Portuguese (`pt-BR`, `pt-PT`), Polish (`pl`), Czech (`cs`), Swedish
(`sv`), Russian (`ru`), Japanese (`ja`), Simplified Chinese (`zh-Hans`) and Korean (`ko`);
[Languages](../reference/output-rendering.md#languages) says how well each one is covered.

The film's language is separate from the interface language. Save **Settings > Title screens > locale**
(including in Docker), or set it in your configuration. A special day found by the automatic
scan is catalogued with a name in this language, and its opening title is always written in this
configured language: a birth or birthday named in another language is named again by the
app, and an event's title is reworded by the reader, with nobody's name in it. With no reader, or
model titles off, the event is titled by the holiday it fell on or by its date.

```yaml
title_screens:
  locale: fr
```

The default, `auto`, follows the host's language: `LC_ALL`, `LC_MESSAGES`, `LANG` and `LANGUAGE` are checked
in that order, and on a Mac with none of those set, the macOS language setting is used instead. A Docker
container usually starts with none of them set, so it renders English titles until you set
`title_screens.locale` or the container's `LANG`.

A trip is named at one scale (a town, a region, a country, whichever fits how far its pictures
spread) and every part of that name is shown in this same configured language, in the opening
title, the trip picker in the web UI, and the discovery table a `generate --memory-type trip`
run prints before cutting one. A French film never shows a region translated next to its
country in English, or the other way round.

The file name follows the same split. The file on disk keeps its English name
(`camille_monthly_highlights_2025_a1b2c3d4.mp4`), so scripts that read your output folder never
break, and so does the run's folder. The name a person sees is in the film's language: the file
name Immich shows for the uploaded film, and the name your browser saves when you download a film
from the web UI. A French film shows up as `Camille Moments du mois 2025 a1b2c3d4.mp4`. It's built
from the same parts (people, type, dates, the recipe hash), with letters of any script kept and
anything a filesystem refuses (`/ \ : * ? " < > |`, control characters) dropped. English films
and files you named with `--output` are shown as they are.

## Opening and closing fades

Choose **Opening and closing fade** under **Render**: white, black, or **As configured**. This changes the fade at both ends of the title sequence for this film. Title screens must be enabled.

Set the default in **Settings → title screens → fade_color**, or in your configuration:

```yaml
title_screens:
  fade_color: black  # white is the default
```

For one CLI render, add `--fade-color black` to `generate` or `runs render`. The override leaves your saved default alone.

The same colour is the one a film dips through between shots: see [How shots join](#how-shots-join).

## How shots join

**Transition Style** under **Render** (`--transition`, or `defaults.transition`) picks how one shot meets the next. **Smart**, the default, reads the two shots:

- two shots of one moment (taken within 10 minutes and 2 km of each other) are cut together;
- a new moment the same day fades in over the transition length (0.5 s by default);
- a new day fades in over twice that;
- a month or year divider, a location card or a map move gets a dip: the shot before it goes to the fade colour, the card comes up out of it, and the same on the way out. When the next shot is a pair or three shots side by side, the card fades into them instead.

The same cut always gets the same joins. **Crossfade** fades everywhere, **Hard cut** cuts everywhere and **Dip to the fade colour** dips at every join. The opening title always deblurs straight into the first clip, and the last clip always cuts into the ending.

A join needs room: a fade takes its length from both shots, so a shot shorter than twice that gets a plain fade instead of a long one, or a cut.

### Sound at a join

Between two videos, the sound doesn't always change with the picture. When the next video opens on someone talking, its sound starts 0.3 to 0.7 s before its picture, so the sentence is heard from its first word (a J cut). When the outgoing video ends on speech, its sound carries over the first moments of the next picture until the word is done (an L cut). The sound that plays early or late is the video's own, from just outside the part the film shows, and the film keeps its length. On a dissolve, the sound's crossfade moves the same way: earlier for a J, later for an L.

A split never cuts a word of the video that gives way, so when both videos talk across the join, or when one of them is a photo, a card or a video whose sound is music, the sound changes with the picture as usual. Every plain cut ramps the two sounds out and in over 10 ms, so the splice doesn't click. It uses the speech the cut heard while choosing clips: without the speech detector (`immich-memories[editorial]`), every join keeps its sound with its picture.

Expect a few per long film, not one per join: clips are already chosen to end between words. The render log names each one, for example `Sound at the joins: 1 J, 0 L, 29 with their picture: J 0.50 s at 0:25.8`.

### Cuts on the beat

The music is chosen or made before the film is drawn, so the joins can land on its beat. Each join can move as far as its outgoing shot allows, and the lengths are chosen for the whole film at once, so the most joins land on a beat:

- a photo can hold up to one beat longer or shorter, and always keeps at least a second of its own outside its fades;
- two or three photos sharing a screen can too, and stay in place at least as long as one of them would alone; with a video among them, they only get up to 0.15 seconds longer;
- a video can only run longer, by up to 150 ms of footage past the part the cut chose, and only when its file has that footage;
- title screens, dividers, location cards, maps and Live Photos never move.

The beat is read from the track itself and followed from start to end, over every loop of a bundled track. The kick and the snare place it, not the hi-hat between them, which is the brightest sound in a lot of pop and funk. It follows a song that slowly speeds up or slows down. A passage without drums leaves only its own joins alone. On a fade, the middle of the fade lands on the beat. The film's length moves by at most one beat in total. Nothing changes a fade into a cut or a cut into a fade: only the timing moves. A track without a clear beat (a solo piano, a held drone, a rock or drum and bass track whose drums don't say which of two beats is the beat) leaves every join where the cut put it, and so does music from [ACE-Step](../better/music.md#ace-step-on-a-mac), which is deprecated. The render log says how many joins landed, for example `Cuts on the beat: 21 of 30 joins on a beat, 14 moved; the film runs +0.12 s`.

A song made by [Flash](../better/music.md) also comes with a map of its bars. When the kick drum confirms where each bar starts, the cuts prefer those bar lines to other beats. The film never puts fewer joins on a beat to get there, and no shot gets more room than in the list above. A bundled track, a music file of your own, a song looped to cover a longer film and a map without that confirmation are all cut on the beat alone. When bar lines are in play, the log adds a line such as `Cuts on a bar line: 12 of 30 joins`.

A Flash song shaped to the film also has a peak, and the film's biggest moment is cut to land on it. The peak is where the song's [quiet part](../better/music.md) ends or, without one, a chorus heard where the score puts it, near the moment. The join into the moment's first picture goes on the beat of the peak when that is within 4 seconds of where it would fall. The photos before it each hold up to a beat longer or shorter to get there, the photos after it give the time back, and the film stays within a beat of its length. A few other joins may land off the beat to make room. When the peak is further away, or the shots around the moment can't move enough (mostly videos, or a moment right at the start or the end), nothing is moved towards it. The log says which: `The biggest moment lands on the song's peak at 0:56.10, moved -1.90 s; 9 joins off the beat (8 without the peak)`, or `The biggest moment stays off the song's peak: the song's peak is 6.2 s from it`.

Where the song's quiet part is heard, the photos that play in it can stay on screen a beat longer, on a beat, and the other photos pay with up to a beat each. A photo that already holds a beat longer than the film's usual one stays as it is. Videos, title cards, maps and Live Photos don't change. Nothing gives way for this: the peak, the film's length and the number of joins on a beat stay as they are, and when a longer hold would cost one of them, the photos keep their lengths. A photo's zoom or pan covers the same path over its new length, so a longer hold also moves a little slower. A few cuts may leave their bar line. The log adds `The song is quiet from 0:42.05 to 0:56.06`.

## Styles

Choose **Title style** under **Render** for one film. **As configured** keeps the saved default. The choices are **Auto (match the mood)**, **Random**, **Modern warm**, **Elegant minimal**, **Vintage charm**, **Playful bright** and **Soft romantic**. For a lasting default:

```yaml
title_screens:
  style_mode: elegant_minimal
```

`auto` and `random` are also valid defaults. For a saved CLI cut, use `runs render RUN_ID --title-style elegant_minimal`. Preview a card before rendering the whole film:

```bash
immich-memories titles test --year 2025 --style elegant_minimal
```

In Docker, write the preview to the mounted output folder:

```bash
docker compose exec immich-memories immich-memories titles test --year 2025 --style elegant_minimal -o /app/output/title-test.mp4
```

The host file is `./output/title-test.mp4`.

The [style and font reference](../reference/output-rendering.md#styles) lists the palettes and supported alphabets. Docker includes the fonts; native installs may need `immich-memories titles fonts --install`.

On a CPU or NAS, title cards keep the font, layout and palette. FFmpeg slides, scales and fades
the text over a still background; the text is drawn once. Moving backgrounds, bokeh, animated
deblur and separate title/subtitle timing still need a rendering GPU.

## Date and place captions

In **Render**, untick **Add date overlay** or **Caption clips with their place** if you want a cleaner frame. Frequently visited places are not labelled over and over. The lasting defaults are `defaults.add_date` and `defaults.add_place`.

Place captions show the city when it changes. The home country stays hidden. Abroad, the
country appears when you enter it, unless the opening title already named it; the next city
doesn't repeat it. Crossing another border shows the new country.

With `network.geocoding: true`, Nominatim resolves rounded coordinates at zoom 16 in your
chosen title/caption language. If a translation is missing, it tries the base language
(for example, Portuguese for Brazilian Portuguese), then falls back to the place's own
native name rather than English. A Greek village with no French name stays in Greek
script in a French film, not translated or anglicised. A town keeps its name even when
no translation exists. Administrative words come off: "Limassol District" reads Limassol, "Pärnu linn"
reads Pärnu. A Latvian, Lithuanian or Finnish municipality name
comes in the genitive ("Helsingin kaupunki"), so the caption uses the city Immich stored for the
picture instead ("Helsinki"). Some places write their name in several alphabets at once, as
many Moroccan ones do ("Medina ⵎⴷⵉⵏⴰ المدينة"). The caption keeps one: the part in your film's
alphabet ("Medina" in a Spanish film), or the first part when none matches. A long place name
shrinks to fit the frame, portrait included, and only gets cut short with "…" when it still
doesn't fit at the smaller size.

Near the configured home base, captions can name the district, such as Montmartre in Paris; further
out, a district needs most of a stay's pictures behind it to keep its name, and excursions keep
their own labels. Visits spread across districts use their shared locality, and towns separated
by more than `trips.max_gap_days` do not rename one another. Streets and points of interest stay
out of captions. A country disagreement keeps the source label; failed lookups are retried on a
later run. A few distant excursions do not turn a local stay into a regional trip, and a town
already named by its own pictures is not replaced by a broader label from the trip's centre
point. The [output reference](../reference/output-rendering.md) has the exact distances and
shares.

## The map fly-over

Trip maps are off by default. Enable them when you want an animated route and are comfortable requesting satellite tiles from an outside provider:

In Docker, save **Settings > Network > map_tiles**, or use YAML:

```yaml
network:
  map_tiles: true
```

With maps off, a trip uses ordinary title and location cards. Smooth maps fly between stops; the fast preset uses three views joined by short fades. Maps add time to the finished film beyond the picture budget. [Map rendering](../reference/output-rendering.md#the-map-fly-over) covers providers, route grouping and timing.

## Music

In **Render**, choose **Automatic**, **No music**, or upload your own MP3, M4A or WAV. **Music volume** changes the mix; the music drops under the clips' own sound. When a clip's own sound is music or singing, the soundtrack steps aside for its whole window instead of competing with it.

Untick **Keep original audio** to remove all sound recorded in videos and Live Photos, including speech. The film keeps its motion and plays only the soundtrack. With **No music** selected too, it is silent. Original audio stays on by default.

For the same choice on the CLI, add `--no-original-audio` to `generate` or `runs render`:

```bash
immich-memories runs render RUN_ID --no-original-audio --music ~/Music/track.mp3
```

Automatic uses a bundled track by default: 79 AI-generated tracks (49 of about 90 seconds, 30 of about 4 minutes) in five moods (calm, tender, nostalgic, happy, energetic) and styles from piano and lo-fi to downtempo, neo-soul, trip-hop, post-rock, funk, city pop and drum and bass. They were made with ACE Music V1 Flash and ship under MIT-style terms with one extra condition: you may not use them to train or improve an AI model. The archive carries its own `LICENSE-MUSIC`. The Docker image has them built in; on a pip install, `immich-memories models fetch` downloads them once (200 MB, checked against a pinned SHA-256), and a film never downloads music. A film of up to about 83 seconds plays one of the short tracks, a longer one a long track. Without them a film plays the smaller set of 28 shorter tracks that ships with the `music` extra. `models fetch` skips the download when `audio.no_music` is on. A configured [music generator](../better/music.md) makes an original track instead (ACE Music V1 Flash where the host can run it) and enables **Preview a track** so you can listen first. A generator that fails, or a host that can run no music model, falls back to a bundled track and leaves a warning.

### Your own music folder

Put your own tracks in `audio.local_music_dir` (`~/Music/Memories` unless you change it), one subfolder per mood, the way the bundled tracks are laid out:

```text
~/Music/Memories/
  calm/       slow-piano.mp3, rain-guitar.flac
  happy/      ukulele-morning.m4a
  tender/     lullaby.opus
```

Automatic then picks from your folder instead of the bundled tracks, by the film's mood, the same way: a beat that fits the photo cadence first, and one track per film, looped onto itself when the film is longer. Folder names are moods: calm, peaceful, tender, nostalgic, playful, happy, exciting, energetic, and the rarer ones (sad, romantic, dramatic, mysterious, inspiring, melancholic, uplifting). A playful film without a `playful` folder takes `happy`; peaceful takes `calm`, exciting `energetic` and romantic `tender`, as the bundled music does.

A mood your folder lacks plays the bundled tracks for it. A mood neither has (a year in review starts as `inspiring`) picks from all of your folder. An empty or missing folder leaves the bundled music in charge, and the log says so without printing the path. A configured generator still comes first; your folder replaces the bundled fallback, not the generator. In Docker, mount the folder and point `audio.local_music_dir` at the mount.

### No music by default

```yaml
audio:
  no_music: true
```

Films then render without music on every surface: `generate`, `runs render`, the daily timer and triggered runs, and the web **Render** panel, which opens on **No music**. A run can still ask for music: `--music FILE`, `--music auto`, or picking **Automatic** or a track in the panel. `--no-music` turns it off for one film when the config leaves it on.

Temporary files used to loop and master bundled tracks are removed after mixing, including
when the mix fails.

On the CLI:

```bash
immich-memories generate --year 2025 --music ~/Music/track.mp3 --music-volume 0.4
```

## When a model names the film

Model-written titles and summaries are experimental and off by default: they miss too often. Turn them on with `title_screens.llm_titles: true`, or for one run with `--llm-title`. Then a text reader names special days (and trips, with `--llm-title`) and writes the film's summary. A reader still chooses the music mood on the Basic tier, whatever this setting says. Those calls use text, not pictures. Years, months, seasons, people, birthdays, holidays and "on this day" films keep the app's own title whatever the reader could say; the reader only adds the few words under it. Your typed title wins over all of it. [Title provenance](../reference/output-rendering.md#where-the-title-came-from) explains the source shown on a run.

A model title can use a first name, a place, an occasion name or a relationship word your family record actually states between the people it names, such as "her grandmother". It never calls someone family, or states a relationship, that your record doesn't back, and it never names a year that isn't true for the span. It also never narrates a parent or grandparent from a child's point of view ("maman", "papy", "mum", "oma") even when your record backs the relation; standard words such as "abuela" or "mormor", which have no separate child's-eye form in their own language, are unaffected. A title that breaks a rule falls back to the plain template instead.

## Generated music

[Set up generated music](../better/music.md) when you want it. The [output reference](../reference/output-rendering.md) has language catalogues, typography, map timing and audio mixing details.
