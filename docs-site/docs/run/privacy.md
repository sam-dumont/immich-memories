---
title: Privacy
---

# Privacy

A default Basic film talks only to your Immich server. The app sends no analytics. Hugging Face
Hub telemetry and ONNX Runtime's Microsoft telemetry (which sends HTTP by default) are switched off
before anything imports them, in the app and in the inference service. The update check stays off
until you ask for it.

Model files and the music library come down once, during setup. A few explicit download switches
and the optional music backends can also fetch weights on first use, including during a run.

This documentation website counts visits with the maintainer's self-hosted Plausible. GitHub
Pages serves the tracking script alongside the docs; visit and click events go to the
maintainer's collector. The tracker uses no cookies. The [website privacy page](/privacy) lists
what it records and has an opt-out button. The app you install sends no analytics.

Optional features can contact other services. You choose which ones, and whether they run on
your own hardware or outside your network.

<Diagram name="privacy-map" headline="Immich is the only thing it always talks to. Everything else waits for a setting you choose." />
## Before adding a service

| Feature | What it receives |
|---|---|
| Text reader | Candidate annotations, dates, places, people/relationship and album names, plus your memory brief. On Full, the cut's heaviest stories with what their episodes were read as and the first names on the most pictures (for the thesis), then that thesis and the shots counted by story (for the film summary). A special day's title prompt (a trip's too with `--llm-title`); never a title for a year, month, season, person, couple, birthday, holiday or on-this-day film |
| Caption server | Small picture tiles and video-frame strips |
| LLM captions | Pictures, only with explicit `caption_provider: llm` |
| Inference service | Previews and sampled frames for classification; generated WAV music for stem separation |
| Render worker | Cut/timing metadata, primary and selected partner API keys, names, titles, the place names shown in the film, home coordinates and the map-tile switch. For a film with a [route map](../better/gpu-render.md#effects), the line of the days it shows, from the first position recorded to the last |
| Geocoding/maps | Rounded coordinates or map tile requests |
| Event search | The date, a verified public venue or up to two start or finish towns away from home and the sport or kind of event, followed by requests for public pages |
| Generated music | Mood/genre/tempo text; stem separation can send audio |
| Notifications | Run outcome/details, optionally a thumbnail |
| Traces (`OTEL_EXPORTER_OTLP_ENDPOINT`) | Spans of each run to your collector: stage timings, and for dropped clips their asset id and file name; people's names, free text, prompts and replies only with content capture on ([details](./reference/privacy-egress.md)) |
| OIDC | The usual login flow to your provider |
| Update check | One anonymous request for GitHub's public release list: no version, install id or setting |
| User survey | Nothing from the app. Only if you open its link and press Send: your answers and rough setup, no IP address |
| Model, music and font downloads | Requests for pinned files from Hugging Face and GitHub (a font or the WordNet corpus from jsDelivr when GitHub is busy); no library data |

The reader is disabled by default. Enable it with `llm.enabled: true`, blank `base_url` and `openai-compatible` or `ollama` for an owned local reader;
a remote URL or hosted provider preset sends text to that endpoint. Configuring a reader does
not enable image captions. Check the [full request inventory](reference/privacy-egress.md) for exact
hosts, switches and defaults. `preflight` names enabled geocoding, map and event search destinations; that list
does not cover every outside endpoint. Its service checks also send authenticated probes.

## What Immich sees

The app reads metadata, previews and source media. It never changes your originals.
With upload off (the default), it does not write to the library.
With delivery enabled:

1. Upload the finished film as a new asset.
2. Tag it `immich-memories/generated`, so it is not selected as source footage later, plus
   `immich-memories/version/<release>` and `immich-memories/generated-on/<YYYY-MM-DD>`: the
   release that made the film and the day it finished, on the server's clock. A film is dated by
   what it is about (`upload.film_date`), so these say when it was made. A run older than 1.0.0 has no recorded
   release and gets no version tag.
3. Describe it: the description is the film's title and subtitle, for example `July 2025`. With
   `title_screens.llm_titles: true` (experimental) its story summary follows. With
   `upload.film_tags: true`, also tag it `immich-memories/type/<film type>`,
   `immich-memories/year/<year>` for each year its stories in the cut cover and
   `immich-memories/story/<name>` for each birthday, visit or trip it shows. People get no tag; Immich's faces already say who is in a
   film. Only new uploads and re-renders get these. An API key without `asset.update` or the
   tag permissions still uploads the film, with a warning that the label didn't land.
4. Add it to the configured album (create the album if needed).
5. Move a recognised previous render of the same recipe to trash, if the API key permits it, and name it in the run's output and log, so you know what to restore.

Making an album of a cut (`runs album`, `generate --create-album`, **Make an album**) is the
other write, and only on that command, flag or button: it creates one album per run and adds the
cut's pictures to it. The pictures themselves are not changed. With photos only, it also
uploads one still per video in the cut and stacks it under that video; a later run reuses the
same still.

`immich-memories config test` only checks authentication/API compatibility.

## Geocoding and maps

Both are off by default:

```yaml
network:
  geocoding: false
  geocoding_url: ""
  map_tiles: false
  overpass_url: ""
  overpass_fallback_url: ""
```

Geocoding gets city, village and trip names and names in the film's language. It sends
coordinates rounded to two decimals (about a kilometre) to Nominatim, once per place. That can
include home. Answers stay in the store. A film of one person asks only
about that person's pictures and the events and trips they are part of. The run counts the places as
it asks, one a second. If the service fails or is far slower than that, the film keeps Immich's own
names for the rest. Set `geocoding_url` for your own Nominatim.

Place names are requested in the film's language; a place without a name in that language keeps
its local name instead of an English fallback.

Map tiles for trip maps come from ArcGIS World Imagery, with heights and land cover from two hosts on
Amazon S3 (`s3.amazonaws.com`, `esa-worldcover.s3.eu-central-1.amazonaws.com`). Requests
reveal the area, including home base. With tiles off, ordinary title/location cards still work.

A film that rides the [route of a track file](../make/track-files.md#the-ground-under-it) also
fetches the ground from these three hosts and from `esa-worldcover-s2.s3.eu-central-1.amazonaws.com`. Those requests
name whole tiles, so they tell the area of the route, home included when it starts there. With
tiles off nothing is asked, and the route is drawn on plain paper.
[Maps and titles](../make/titles-maps-music.md) explains the result.

`overpass_url` has no default host. Set it to ask a server of your choice for
[the surface of the roads on a route](../make/track-files.md#the-surface-of-the-way) you uploaded,
and for the streets around it on a map from close by.
The app sends whole squares of a tenth of a degree (about 11 km high), never the route.
The same squares can supply the public names of roads, passes, summits, cobbled sectors and
sports venues. The server sees
which kinds the app asks about. The app matches positions and heights on your machine.

If the server is busy or times out, the app waits up to 10 seconds and tries once more.
Set `overpass_fallback_url` to send the same question once to a second server if the first
fails. For example, `https://overpass.private.coffee/api/interpreter` is a public server that
states no rate limit. Both addresses are empty by default. The app skips a failed server for
an hour and keeps any answer for the next film.

## Event search

Off by default:

```yaml
network:
  event_search: "off"   # or duckduckgo
```

The app can name an [event](../make/titles-maps-music.md#races-festivals-and-other-events)
from the text Immich found on your pictures and a matching recording. It checks the words
against the day, place and sport locally. For the start and finish it tries cached place
names first. With `duckduckgo`, a film of one outing can also ask DuckDuckGo's plain HTML
page, `html.duckduckgo.com`, without a key or an account. **DuckDuckGo asks programs not to use
that page, its terms are unclear on it, and it can stop working any day.** The app gives its own
name and version, asks one question at a time and stops for a day when it is refused. It never
pretends to be a browser.

When `title_screens.llm_titles` is on and the pictures already show an event, a model on
this machine can read up to 40 cached previews per outing alongside Immich's text. Pictures
of the start, finish, medals and race numbers come first. After two minutes it finishes
the picture it's reading and stops. Only the app's own reader or an OpenAI-compatible
server on the loopback interface gets the previews.
A reader on another machine, even on the same home network, gets none. A private film skips
this step. Both readings of a picture count as one witness. The second reading stays local.

The question gives the day, up to two checked towns at the start or finish and the sport or kind of
event. For a recording that matches a public venue, the question can use the venue's
published name in place of the towns. It never uses ticket text. A town on a start or finish sign needs two pictures and a match in Immich's places.
The app never sends your home town, any town name on pictures taken at home or a place
within about 300 m of home. It can send a neighbouring town within about 3 km only if
the pictures show an event, for example a runner with a start number. Without a home base
it can't tell what is home, so it doesn't ask.

Search works without a model. The app compares result headings with the words on the
pictures. Several signs can supply the clues. The words on the signs stay on this machine.
With model titles on, the [language model](./config-file.md) can also pick a name from
the results. It gets those results and the same public facts as the search.
A hosted model gets them too. Neither the search nor this prompt gets people's names from your
library, pictures, captions, file names, coordinates, times of day or distances. If two events
match the day and place, the app compares the start time and distance on this machine.
It uses only a recording already matched to the pictures. An unresolved tie leaves the name out.

The app then reads up to four of the public pages found. Their owners see your IP address and the
app's name. A page counts only when it holds the name, the day and the town close together, and it
names a film only when the recording confirms the venue and sport or a sign agrees: it carries the name's own words, or, when no name can be read
on the signs, at least one of them besides the town. For an event at a known venue,
the venue's own page can confirm the event and sport. An independent result must then
name that event at that venue on the exact date if the page lacks the date.
Otherwise it becomes a question on the film's page.

Each outing is searched once. The answer is kept in the store, "nothing found" included: that is
asked again after four weeks for a recent outing, then after a year, three times in all. New
distances on a sign, another kind of event, or **Look again** on the film's page, ask sooner. One film searches at most three
outings, and a day at most twenty.

A film waits about a minute at most for the web search, however slowly a site or the model answers. When
no answer came, or the search can't be made (no home base, no readable signs or a pause after
a refusal), the film keeps the name it could establish locally. The run's report says why.

## Update check

Nothing asks for a newer release until you do. **Check for updates** in Settings and
`immich-memories version --check` ask `api.github.com` once, when you click or run them. Set
`updates.check_daily: true` to have the app ask at most once a day and show a banner when a release
is out. The request is an anonymous `GET` of the public release list; the app compares versions
locally.

## The survey

The app makes no network call for the [user survey](survey.md). It prints or shows a link, and
nothing is sent until you open it and press **Send**. `DO_NOT_TRACK=1`,
`IMMICH_MEMORIES_NO_SURVEY=1` or `immich-memories survey --never` stop the invitations.

## Fonts, models and music {#fonts}

Docker includes script fonts. Python installs include the core fonts; other alphabets use one
explicit download:

```bash
immich-memories titles fonts --install
```

Font files are pinned and digest-checked. A render never fetches a font. Detector downloads are
off unless allowed; the Compose inference overlay allows them, and the GPU overlay's one-shot
`immich-memories-caption-models` container fetches the caption model's weights at `compose up`,
before the captioner starts. `models fetch` and the web UI's **Download models** button run the same
download on demand, and fetch the 200 MB music library from the project's GitHub releases
(digest-checked, skipped when `audio.no_music` is on; the Docker image already has it). A film
never downloads music. ACE Music V1 Flash weights come with `make install-flash`; ACE-Step and local Demucs can fetch their own weights on first use.
Those downloads contain no library data. Local ACE-Step uses app-pinned immutable Hugging Face
snapshots and refuses incomplete downloads; [checkpoint revisions](./reference/privacy-egress.md#ace-step-checkpoint-revisions)
list the pins. API mode uses the remote music server's checkpoints.

## Thumbnails in the web UI

Your browser asks this app for pictures/video, behind the same login. The app fetches or serves
cached media from Immich. The API key stays on the server. It only serves a picture one of the
configured accounts can read: any other ID gets a 404, even when it sits in the cache.

Cached suggestions and trip summaries are private library data. Their JSON files are readable
only by the account running the app, including existing answers when the app reads them.
Job progress files can include the finished film’s path. New files and replacements for older
progress files are readable only by that account. Opening the web job runner also restricts its
job directory, protecting older progress files without changing the shared cache folder above it.

## Privacy mode

For sharing a demonstration without showing the actual film:

```bash
immich-memories generate --privacy-mode --year 2024
```

The encoded film blurs pictures, scrambles speech, substitutes names and moves places to a fake
city. **This changes the film, not network requests.** Trip geocoding can happen before names
are substituted. The output filename can still contain real information: rename it before sharing.

For a screen share, enable `server.enable_demo_mode` and turn on the UI's **Demo mode** eye button.
Each browser has its own choice. This only blurs what the UI displays.

## Track files

With [automatic downloads](../make/track-files.md#download-recordings-for-a-film) on, each service
gets its own credentials, the film's dates and the IDs of recordings you download. It gets no
pictures, Immich details or files. Clearing the key stops requests and keeps downloaded originals.

[GPX, TCX and FIT files](../make/track-files.md#privacy) stay on your server and are never sent
anywhere. The app reads the power and the heart rate of an outing from them, for its map, and no other
health data. Both are kept in the store. They go into no log, no report and no error, and to no model
and no outside service. Only a [render worker](../make/track-files.md#privacy) you set up yourself gets
them, for the map it draws. The store keeps the exact route of each recording, so your store backups contain where you live.

## Diagnostic reports

`immich-memories report` creates a local report, with configured credentials, known personal
names/places, coordinates, addresses, URLs and absolute paths removed. Asset IDs become report-local
hashes. It contains no pictures and sends nothing automatically.
Read it before sharing; automatic redaction is not a substitute for checking the file.

Your [marks on a film](../make/cli/report.md#say-what-you-thought-of-a-film) are shared as numbers and
words from the app's own lists. Days are compared, never named. Your notes stay in the store unless
you include them, and are then shared as you typed them.

## Personal documents {#documents-never-ship}

Every tier checks for screenshots and photographed documents, including ID cards, bank cards,
letters and forms. The OCR check uses your configured Immich server. Suspected documents are
held back, but a pin can override the personal-document check. Review the cut before sharing: a
document can escape detection. See [picking a shot](../how-it-chooses/picking-shots.md) for the checks.

## Everything that can leave, and when

The [network request inventory](reference/privacy-egress.md) keeps the complete egress table and
image-provider details together for operators.

## The one picture seat

The ordinary reader receives text. Picture tiles go to the caption server, or to the configured
LLM only after an explicit image-caption opt-in. See the [inventory](reference/privacy-egress.md#the-one-picture-seat).

## Files on disk, and cancellation

[Technical privacy details](reference/privacy-egress.md#files-on-disk-and-cancellation) cover local file
permissions and cancellation. Keep the [store backed up](./database.md).

## Fetch once, then block outbound

The [offline Basic recipe](./offline.md) seeds a model volume before restricting the app to
Immich. It includes Docker's same-host internal bridge and a destination-scoped Kubernetes
policy, with their routing limits.

## Before using the Basic offline recipe

Basic omits the extra GPU/Full detectors and Laya sharing pre-screen. Choosing **Family**
instead of **Just us** does not add that missing coverage. Review the film before sharing;
[the audience guide](../how-it-chooses/family-audience-duplicates.md) explains the limits.

For an additional text service, see [Basic with a local text model](./local-models.md).
