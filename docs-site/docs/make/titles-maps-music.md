---
title: Titles, maps and music
description: Change your film's title, language, soundtrack and optional trip maps.
---

import Video from '@site/src/components/Video';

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
| On this day | the day and its span of years: "15 October · 2012–2025" |
| A special day | the event, the occasion in the catalogue or a recorded outing. If none fits, a celebration shown in the pictures, the place and date, or just the date |

A title too wide for one line breaks at its "·", and the dot goes: "15 October" over "2012–2025".

Type a subtitle if you want one. Otherwise the app can keep a saved line that still fits the
whole film, such as a trip's start and finish. One afternoon at the pool won't subtitle a year.
If there's nothing useful to add, the title stands alone.

Films speak English (`en`), French (`fr`), Dutch (`nl`), German (`de`), Spanish (`es`), Italian
(`it`), Brazilian and European Portuguese (`pt-BR`, `pt-PT`), Polish (`pl`), Czech (`cs`), Swedish
(`sv`), Russian (`ru`), Japanese (`ja`), Simplified Chinese (`zh-Hans`) and Korean (`ko`);
[Languages](../reference/output-rendering.md#languages) says how well each one is covered.

The film's language is separate from the interface language. Save **Settings > Title screens > locale**
(including in Docker), or set it in your configuration. A special day found by the automatic
scan is catalogued with a name in this language, and its opening title is always written in this
configured language. The app can name a birth or birthday itself. An optional [text reader](../better/reader.md)
can translate a catalogue entry. Without a usable translation, the film can still open on a
recognised event or a recorded outing. A holiday gets the title only when the pictures
show the celebration. Otherwise the film keeps the place Immich gives the pictures and
adds the date. A lookup can fill in a missing place. With no place the date stands alone.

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

Choose **Opening and closing fade** under **Render**: **Blur of the pictures**, white, black, or **As configured**. This changes how this film goes in and out of its title, its cards and its ending. Title screens must be enabled.

**Blur of the pictures** is the default. The title lies over the first picture, which comes into focus as the words go. A month, year or place card lies over the shots on either side of it: the one before goes out of focus while the words come up, and the one after comes into focus as they go. A photo keeps moving at its own speed behind the card. The words stand still, in the heaviest weight of the title font. All the months of a film have letters of one size, the largest its longest month fits in: if you post an upright film on Reels, Shorts or TikTok, their buttons can cover the end of a name like "September 2025". The last picture plays on, sharp for a moment, then goes out of focus and a little darker until the film ends. No white, no black. With effects off, a cut made without effects or a [render worker](../better/gpu-render.md#effects) that can't draw them, the film fades to white instead. The same goes if you turn off `title_screens.animated_background`.

Set the default in **Settings → title screens → fade_color**, or in your configuration:

```yaml
title_screens:
  fade_color: black  # blur is the default
```

For one CLI render, add `--fade-color black` to `generate` or `runs render`. The override leaves your saved default alone.

A colour you choose is also the one a film dips through between shots: see [How shots join](#how-shots-join).

## How shots join

**Transition Style** under **Render** (`--transition`, or `defaults.transition`) picks how one shot meets the next. If you never chose one, a film with effects cuts straight ([Joins made of the two pictures](#joins-made-of-the-two-pictures)), and one without them uses **Smart**. **Smart** reads the two shots:

- two shots of one moment (taken within 10 minutes and 2 km of each other) are cut together;
- a new moment the same day fades in over the transition length (0.5 s by default);
- a new day fades in over twice that;
- a month or year divider, a location card or a map move gets a dip: the shot before it goes out of focus (or to the fade colour), the card comes up out of it, and the same on the way out. When the next shot is a pair or three shots side by side, the card fades into them instead.

The same cut always gets the same joins. **Crossfade** fades everywhere, **Hard cut** cuts everywhere and **Dip to the fade colour** dips at every join. With effects on, two shots that both show a face never fade into each other: they cut in the middle of that fade, so the film keeps its length and its beat.

This one has two cuts inside a moment, then a fade to the next:

<Video title="Four shots from a summer film: two cuts, then a fade, each on a beat of the song" src="/demo/examples/joins-on-the-beat.mp4" poster="/img/examples/joins-on-the-beat.jpg" controls playsInline width="100%" />

And this is the dip, on the way into a map and out of it, with white as the fade colour:

<Video title="White cliffs go to white, a map flies from Denmark to Gränna in Sweden, goes to white, and a forest path comes up" src="/demo/examples/dip-around-a-map.mp4" poster="/img/examples/dip-around-a-map.jpg" controls playsInline width="100%" />

The opening title always deblurs straight into the first clip, and the last clip always cuts into [the ending](#the-ending).

A join needs room: a fade takes its length from both shots, so a shot shorter than twice that gets a plain fade instead of a long one, or a cut.

### Effect levels

Classic (`off`) is the default. Photos still move, two or three shots can share a screen
and Live Photos play normally. You get Smart transitions and white fades by default.
Title and month card backgrounds move in Classic too, even on a processor alone.
Set [`effects.level`](../reference/config-reference.md#effects)
to `auto` to let the app choose, or pick a level. Each level includes the ones below it.

- **Light** has drawn joins and route maps from above. At full HD it also has walls,
  mosaics, clouds, large and small, quick stills, bursts, speed ramps, Live Photo holds
  and chains of sounds.
- **Medium** adds one person through time. At full HD it also adds faces through time,
  carousels, stacks and inset runs.
- **Heavy** adds tilted route maps and all the full HD effects in 4K. Without a working
  GPU or with hardware acceleration off, you see the route from above, even on Heavy.

See [how much time each effect adds](../better/measured.md#effect-times).

### Joins made of the two pictures

With effects on and no transition style chosen, a film cuts straight from shot to shot. Every so often the app draws a join from the two pictures.

- **a swing**: the camera whips sideways from one shot into the next;
- **a dive**: the picture zooms in fast and comes out on the next one;
- **a shape**: the next photo opens out of a rounded shape, edged in its own colours;
- **a small picture**: the next photo comes in small and tilted in a corner free of faces, then grows to fill the screen.

About one cut in seven gets a join, so a film that cuts slowly has them further apart. The kinds take turns, and the same one never comes twice in a row while another fits. For a dive or a swing, the small classifiers look for something going on in either shot, like a game or a party. They need no language model and no graphics chip. A shape opens on a photo, beside the faces of the shot before it. The small picture only comes in over a photo whose faces Immich has read. Next to a card or a shared screen, and wherever nothing fits, the shots cut. A month, year or place card always comes in and goes out through the blur of the shots beside it.

If you pan left at the end of one video and start the next one panning left, the film can swing left across the cut. The same goes for a pan to the right. It checks half a second on either side of the cut, even without the classifiers. A shaky camera or someone crossing the frame won't do it. You get at most one swing like this per film, at least seven cuts from any other swing.

A join takes no time. The film's length, its sound and its beat stay the same: both shots play on under it for up to a second and a half. The sides, the angles, the spot a dive goes into and the shapes change from one join to the next, and the same film made again has the same joins. They draw on any processor.

Without effects, a film has the fades described above. So does one made by a [render worker](../better/gpu-render.md#effects) from before 1.3.0. A style you chose keeps its meaning: **Smart**, **Crossfade** and **Dip to the fade colour** get no drawn joins, **Hard cut** does.

### Speed ramps

Speed ramps start at **Light** in full HD and **Heavy** in 4K. A video where somebody runs, jumps, swings or comes up to the camera can change speed. It runs up to the moment at more than twice its speed, then goes through it at about a third, and comes back to normal. The changes are eased, the fast part has the streaks of a photo of something moving, and the slow part gets new pictures in between, so it glides.

The film's seed picks among the clear moments of all its videos, never the first or last shot, never two ramps in a row, and always with a plain shot between a ramp and the next effect. The app follows the heads in the part of each video the film shows, against the background, so turning the camera doesn't count. It needs no language model and measures each clip once. A processor alone can draw a ramp. A clip Immich can't play back, or a machine where OpenCV can't open the bundled face detector, gets no ramp, and the log says so.

If the ramp would make the film too long, the app tries a shorter run-up and less time in slow motion. That can fit a jump into a 2.5-second shot. If neither ramp fits, or if someone speaks anywhere in the shot, the video plays at normal speed.

The video's own sound plays at normal speed only: it fades out for the fast and slow parts. The music takes over in between.

### Sound at a join

Between two videos, the sound doesn't always change with the picture:

```text
J cut: Kit is heard 0.5 s before they are seen
picture  | the lake      | Kit talking
sound    | the lake | Kit talking

L cut: Kit's last word runs over the lake
picture  | Kit talking | the lake
sound    | Kit talking      | the lake
```

When the next video opens on someone talking, its sound starts 0.3 to 0.7 s before its picture, so you hear the sentence from its first word (a J cut). When the outgoing video ends on speech, its sound carries over the first moments of the next picture until the word is done (an L cut). The sound that plays early or late is the video's own, from just outside the part the film shows, and the film keeps its length. On a dissolve, the sound's crossfade moves the same way: earlier for a J, later for an L.

A split never cuts a word of the video that gives way, so when both videos talk across the join, or when one of them is a photo, a card or a video whose sound is music, the sound changes with the picture as usual. Every plain cut ramps the two sounds out and in over 10 ms, so the splice doesn't click. It uses the speech the cut heard while choosing clips: without the speech detector (`immich-memories[editorial]`), every join keeps its sound with its picture.

Expect a few per long film, not one per join: clips are already chosen to end between words. The render log names each one, for example `Sound at the joins: 1 J, 0 L, 29 with their picture: J 0.50 s at 0:25.8`.

### Cuts on the beat

Classic cuts on the beat. With effects on, the film also follows bar lines and sections.
Before the joins move onto the beat, a photo can then hold two beats longer in a quiet stretch or one beat less in a chorus, with the other photos making up the difference.

The music is chosen or made before the film is drawn, so the joins can land on its beat. Each join can move as far as its outgoing shot allows, and the lengths are chosen for the whole film at once, so the most joins land on a beat:

- a photo can hold up to one beat longer or shorter, and always keeps at least a second of its own outside its fades;
- two or three photos sharing a screen can too, and stay in place at least as long as one of them would alone; with a video among them, they only get up to 0.15 seconds longer;
- a video can only run longer, by up to 150 ms of footage past the part the cut chose, and only when its file has that footage;
- title screens, dividers, location cards, maps and Live Photos keep their length.

Month and place cards come in at the start of a new section of the song when the cuts around the card can reach that beat.

A fade lands with its middle on the beat. The film's length moves by at most one beat in total, and only the timing moves: a fade stays a fade and a cut stays a cut. The first clip under [How shots join](#how-shots-join) does this on its two cuts and its fade. The render log says how many joins landed:

```text
Cuts on the beat: 21 of 30 joins on a beat, 14 moved; the film runs +0.12 s
```

The beat is read from the track itself, from start to end, over every loop of a song shorter than the film. The kick and the snare place it, not the hi-hat between them, which is the brightest sound in a lot of pop and funk. It follows a song that slowly speeds up or slows down.

When the same kick and clap land on all four beats, the drums give you the beat but leave you guessing where the bar starts. If the chords and bass change together on one of those beats, the app can move the start of the bar by one beat to match. A snare on two and four rules that out.

Some joins stay where the cut put them:

- in a passage without drums, or a stretch of a long song whose drums point to another beat than the rest;
- in the whole film, when the track has no clear beat: a solo piano, a held drone, a rock or drum and bass track whose drums don't say which of two beats is the beat;
- with music from [ACE-Step](../better/music.md#ace-step-on-a-mac), which is deprecated.

If the app can't pick out a beat, the render log says why. For example, with quiet drums you might see `No clear beat in the music (the drums do not stand out from the rest of the music): its cuts stay where they are`.

With effects on, a song made by [Flash](../better/music.md) can guide the cuts with its map of bars. When the kick drum confirms where each bar starts, the cuts prefer those bar lines to other beats. The film never puts fewer joins on a beat to get there, and no shot gets more room than in the list above. A bundled track without a map, a file you pick with `--music` and a song whose map lacks that confirmation are all cut on the beat alone. When bar lines are in play, the log adds a line such as `Cuts on a bar line: 12 of 30 joins`.

A Flash song shaped to the film also has a peak, and the film's biggest moment is cut to land on it. The peak is the [chorus](../better/music.md) nearest the moment, when the app found it in the finished song. The join into the moment's first picture goes on the beat of the peak when that is within 4 seconds of where it would fall. The photos before it each hold up to a beat longer or shorter to get there, the photos after it give the time back, and the film stays within a beat of its length. A few other joins may land off the beat to make room. When the peak is further away, or the shots around the moment can't move enough (mostly videos, or a moment right at the start or the end), nothing is moved towards it. The log says which: `The biggest moment lands on the song's peak at 0:56.10, moved -1.90 s; 9 joins off the beat (8 without the peak)`, or `The biggest moment stays off the song's peak: the song's peak is 6.2 s from it`.

### The ending

The last picture plays on for 2.5 seconds, with the music fading out under it. With white as the fade colour, it softens and goes to white:

<Video title="A ferry at sea, the film's last picture, softens and goes to white" src="/demo/examples/ending.mp4" poster="/img/examples/ending.jpg" controls playsInline width="100%" />

`title_screens.ending_duration` makes it longer or shorter.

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

The background moves behind the opening title and month cards even with effects off
and no graphics chip. Set `title_screens.animated_background` to `false` to keep it still.
An unreadable clip also gives a still. The last picture plays on into the ending either way.
Bokeh and separate timing for the title and subtitle need a rendering GPU.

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

Near the configured home base, captions can name the district, such as Montmartre in Paris. Further
out they name the city or town, not the suburb or village inside it: a week in one district of
London is a week in London. A village that belongs to no town keeps its own name. Streets and points of interest stay
out of captions. A country disagreement keeps the source label; failed lookups are retried on a
later run. A few distant excursions do not turn a local stay into a regional trip, and a town
already named by its own pictures is not replaced by a broader label from the trip's centre
point. The [output reference](../reference/output-rendering.md) has the exact distances and
shares.

## Races, festivals and other events

A film of one outing can open on the name of the race, fair or festival. The app starts with
the words Immich read on your pictures (OCR, Immich 2.2 or later). A start banner may give
the town, a race number the event's name and a matching recording the sport. The app knows
event words such as “marathon” and “festival” in several languages. It checks the clues
against the day and place. They can come from different pictures. No search or language
model is needed.

The app checks Immich's text on every picture of the outing. If the race name on
the banners includes the town where your recording starts or ends, it wins over
a sponsor or a runner's first name on a bib. Two different events still leave the
film without an event name.

An annual race gets the year. If the programme shows several sessions in one year,
the title gives the full date. You can tell your June ride from the one in September.

A race can have a 10 km, a half and a full marathon on the same day. The app compares
your recording with the distances on the signs or in the programme. It does this on
your machine. If two courses fit about as well, it leaves the distance out.

You can ride the same route every Sunday. To reuse a name from another year, the app
also needs a clue from that day, such as a race number or a group of riders at the start.
A sponsor alone can't name the race. A band's name on stage doesn't name the festival.

If the event stays unnamed, the title can say what you did and where. A recording
that follows several laps of a known circuit can name it even with search off. The
app checks the length of the laps, just as it does on the map. Without a recording, the
app needs the venue name on two pictures and a clue about what you did there. A printed
booking number or the name on a voucher stays out of the title.
In a longer film the event name takes the town's place in the caption of its pictures.
Trips, albums, people and calendar periods keep their own titles.

A name counts for the whole outing: pictures close in time and place belong to it,
the dinner afterwards doesn't. The name is kept in the store, so later films read it from there.
If the app couldn't settle on a name, an improved sign reader can try the pictures
again. That alone doesn't bring the next web search forward.

The finished film's page has an **Event** field. Correct the name there, clear it, or take out a
picture that isn't part of it. When the app isn't sure, it asks "Was this ...?" and leaves the
name out of every film until you say yes. Your answer is never overwritten. Render the film again
to use it.

Optional [event search](../run/privacy.md#event-search) can confirm, correct or complete a name.
A page has to tie it to the place and day, and the pictures have to agree. An article about
one race can give the sport a few lines down. On a calendar, each race has to give its own
details. If the film translates the town's name, the app also checks Immich's spelling on
your machine. That extra name stays out of the search.

Search and model titles are off by default. You can turn on either one or both.

## The map fly-over

Trip maps are off by default. Enable them when you want an animated route and are comfortable requesting satellite tiles from an outside provider:

In Docker, save **Settings > Network > map_tiles**, or use YAML:

```yaml
network:
  map_tiles: true
```

With maps off, a trip uses ordinary title and location cards. The maps are drawn like a printed map from satellite pictures, heights and land cover, and fly between stops; the fast preset uses three still satellite views joined by short fades. Maps add time to the finished film beyond the picture budget. [Map rendering](../reference/output-rendering.md#the-map-fly-over) covers providers, route grouping and timing.

## Music

In **Render**, choose **Automatic**, **No music**, or upload your own MP3, M4A or WAV. **Music volume** changes the mix; the music drops under the clips' own sound. When a clip's own sound is music or singing, the soundtrack steps aside while it can be heard instead of competing with it.

With effects on, the music drops another 6 dB for a sudden loud sound outside speech, like a laugh or a cheer. A door slamming counts too. The app goes by volume alone. The sound has to last half a second to 6 seconds and rise at least 8 dB above the video's median level.

Three short sounds from the same day can play back to back, once per film, from **Light** in full HD or **Heavy** in 4K. A clap, a splash and a click each get two beats, in the order you recorded them. The music keeps playing underneath. The film uses up to five videos the cut left out and skips the sequence if there's too little time or someone would be talking over it.

Untick **Keep original audio** to remove all sound recorded in videos and Live Photos, including speech. The film keeps its motion and plays only the soundtrack. With **No music** selected too, it is silent. Original audio stays on by default.

For the same choice on the CLI, add `--no-original-audio` to `generate` or `runs render`:

```bash
immich-memories runs render RUN_ID --no-original-audio --music ~/Music/track.mp3
```

**Automatic** can keep [a performance you recorded](#the-music-recorded-in-your-videos). When it picks a song, the default library has 79 AI-generated tracks (49 of about 90 seconds, 30 of about 4 minutes) in five moods (calm, tender, nostalgic, happy, energetic) and styles from piano and lo-fi to downtempo, neo-soul, trip-hop, post-rock, funk, city pop and drum and bass. They were made with ACE Music V1 Flash and ship under MIT-style terms with one extra condition: you may not use them to train or improve an AI model. The archive carries its own `LICENSE-MUSIC`. The Docker image has them built in; on a pip install, `immich-memories models fetch` downloads them once (200 MB, checked against a pinned SHA-256), and a film never downloads music. A film of up to about 83 seconds plays one of the short tracks, a longer one a long track. Without them a film plays the smaller set of 28 shorter tracks that ships with the `music` extra. `models fetch` skips the download when `audio.no_music` is on. A configured [music generator](../better/music.md) makes an original track instead (ACE Music V1 Flash where the host can run it) and enables **Preview a track** so you can listen first. When **Automatic** uses the generator, it makes a new track at render time, so press **Use this track** to get the one you heard; the line under the player says which music the film will play. A generator that fails, or a host that can run no music model, falls back to a bundled track and leaves a warning.

### The music recorded in your videos

A film can play the music you recorded, from start to end, in place of a song: a concert, a parade, a school recital, a party with a band. Each video keeps its own sound, in step with the picture. Its recording plays on under the photos after it, and photos taken far from it get the recording closest to them in time, also from videos of that day the film doesn't show. The recordings are brought to one loudness and cross for a moment where they change.

**Automatic** keeps the recordings when the app recognises a performance for more than half the film and hears enough music. For a minute of film, it needs at least 45 seconds of music. Applause and a second play of the same passage don’t count towards those 45 seconds. With no performance identified, the app picks a song.

To use the recordings even when the app didn’t spot a performance, pick **Recorded in the videos** in **Render** or ask on the CLI.

```bash
immich-memories generate --year 2025 --month 7 --music recordings
```

The recordings have to last: at most a quarter of the film may play music it has played before. Otherwise the film gets a song that steps aside for the clips. This needs no captions, no music generator and no GPU. Talking over a radio counts as music, so you can hear that talk under the photos.

To do it for every film with enough recorded music, automatic ones too, set [`audio.soundtrack`](../reference/config-reference.md) to `recordings`. **One song** in **Render**, or `--music song`, then gives one film a song anyway.

### Your own music folder

Put your own tracks in `audio.local_music_dir` (`~/Music/Memories` unless you change it), one subfolder per mood, the way the bundled tracks are laid out:

```text
~/Music/Memories/
  calm/       slow-piano.mp3, rain-guitar.flac
  happy/      ukulele-morning.m4a
  tender/     lullaby.opus
```

Automatic then picks from your folder instead of the bundled tracks, by the film's mood, the same way: a beat that fits the photo cadence first, and one track per film, looped onto itself when the film is longer. Folder names are moods: calm, peaceful, tender, nostalgic, playful, happy, exciting, energetic, and the rarer ones (sad, romantic, dramatic, mysterious, inspiring, melancholic, uplifting). A playful film without a `playful` folder takes `happy`; peaceful takes `calm`, exciting `energetic` and romantic `tender`, as the bundled music does.

A mood your folder lacks plays the bundled tracks for it. A mood neither has picks from all of your folder. An empty or missing folder leaves the bundled music in charge, and the log says so without printing the path. A configured generator still comes first; your folder replaces the bundled fallback, not the generator. In Docker, mount the folder and point `audio.local_music_dir` at the mount.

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

Your own song plays as you made it. When the film is longer, the song is looped on its bar lines, like a bundled track, so the cuts stay on its beat to the end.

## When a model names the film

With `title_screens.llm_titles: true`, the reader can choose between possible names, tidy up
the wording or translate a catalogue entry. It works from the facts of the film. It can't
invent a title or a subtitle. Your typed title wins.

This experimental setting is off by default. It also lets the reader write the film's summary.
Use `--llm-title` for one run. A reader still chooses the music mood on the Basic tier whatever
this setting says. [Title provenance](../reference/output-rendering.md#where-the-title-came-from)
explains the source shown on a run.

## Generated music

[Set up generated music](../better/music.md) when you want it. The [output reference](../reference/output-rendering.md) has language catalogues, typography, map timing and audio mixing details.
