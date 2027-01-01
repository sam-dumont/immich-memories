---
title: "Network calls and data sent"
---

# Network calls and data sent

The reader is off by default, and only `llm.enabled: true` turns it on: a model or an endpoint
alone leaves it off. With a blank `base_url` and the `openai-compatible` or `ollama` provider, the
app starts its own local `llama-server` and the prompts stay on the machine. The hosted presets
(`openai`, `anthropic`, `zai`) fill a blank URL with their vendor endpoint, and any URL you set
gets the prompts.

## Everything that can leave, and when

| Destination | When | What leaves your network | Default |
|---|---|---|---|
| Your Immich server | always | metadata, previews and source media; with upload on, the film, its description (title and story summary), its tags and its album | upload off |
| `personal.connectapi.garmin.com`, `intervals.icu` | making a cut with [track downloads](../../make/track-files.md#download-recordings-for-a-film) on | each service gets its own credentials, dates of the film and activity IDs | off until you give that service a key |
| `llm.base_url` (reader) | an enabled model reads a period | text only: your memory brief/owner sentence, candidate annotations, capture dates/times, places, people and their relationships, and Immich album names holding those pictures. Never a picture | `llm.enabled: false`: no call; blank URL with `openai-compatible` or `ollama` runs locally |
| On-device sign reader | `title_screens.llm_titles` with a local model and an event in the pictures | up to 14 cached previews per outing, only to the app's reader or a direct loopback OpenAI-compatible server. Private films skip this | off |
| `llm.base_url` (titles) | a special day's opening title, with an enabled reader; trips only with `--llm-title`. Period, people, birthday, holiday and "on this day" titles never call it | text only: first names, birth dates and ages, recorded relationships, the date span, places by day (up to 30), and the album/occasion name. A special day's prompt adds the cut's story names and its summary; a trip's adds up to 10 clip captions | `--no-llm-title` or `--title` |
| `llm.base_url` (music, special days) | music selection and special-day scans, with a model | text only: the cut's story labels and captions; for an event day, its picture count and hours, near home or away, its towns, what the activity heads saw and four captions. No names | disabled reader: no call |
| A hosted reader endpoint | an enabled reader uses a hosted provider or explicit remote `llm.base_url` | the reader rows above, with configured provider credentials | `openai`, `anthropic`, `zai` supply their preset URL when blank; blank `openai-compatible` or `ollama` runs locally |
| `caption_base_url` | GPU and Full with the default SmolVLM provider, for selected shots and actual candidates; a wider scope only with an explicit `prepare` job | a 400 px JPEG per picture; a strip of three keyframes per video and per playing Live Photo; `caption_api_key` as a bearer token if set | `localhost:8092`; Basic does not call it |
| `llm.base_url` (caption provider) | explicit `advanced.editorial.preparation.caption_provider: llm`, on any tier | synthetic schema controls, then missing picture tiles and candidate video frame strips; configured LLM credentials | off; existing valid SmolVLM captions are reused first |
| `inference.facts_base_url` | preparation, when set; generated music with stem separation; config load | picture previews and up to eight sampled frames per video or Live Photo companion; the generated WAV mix to `/audio/stems`; a GET `/health` at config load | unset: the app runs these locally |
| `render.worker_base_url` | rendering on another box | Immich URL, primary API key and every partner key needed by the cut; account routes, asset IDs, selected intervals and Live Photo material; person names, title/subtitle, dates, preset and timing metadata, audio categories/emotions, home coordinates, output/title options, the place name and caption of each shot, the names and coordinates of the stops on a trip's opening map, and the `network.map_tiles` switch. With effects: their plan with the ids of the extra pictures, where people are on the photos, and for a route map the recorded positions and times of the days it shows (from door to door) with `network.overpass_url` and `network.overpass_fallback_url`. In privacy mode there is no route, and the place names and stops are the invented ones | unset: renders here; the worker fetches map tiles itself when they are on, and never geocodes; for a route map it asks the map's own hosts |
| `nominatim.openstreetmap.org`, or your `network.geocoding_url` | `network.geocoding: true` | each trip's centre, and the coordinates of the pictures in the film's own window, home included, rounded to about a kilometre, once per place ever | off |
| `html.duckduckgo.com`, then up to four public pages it finds | `network.event_search: duckduckgo` | the date, up to two start or finish towns away from home and the sport or kind of event. The pages get an ordinary request. Up to three questions per outing, once, answers kept in the store ([details](../privacy.md#event-search)) | off |
| `api.github.com` | **Check for updates** in Settings, `immich-memories version --check`, or `updates.check_daily: true` (at most once a day) | one anonymous `GET` of the public release list. No account, no install id, no version and no setting go with it, and the user agent is just `immich-memories`. The running version is compared locally | off: nothing goes out until you ask |
| `survey.dropbars.be` | you open the [survey](../survey.md) link in your browser and press **Send**; the app itself makes no request | the page load carries your version, interface and setup ranges in its address, which the server does not log; **Send** adds the answers you chose. The server stores them with the day, and no IP address, headers or cookies | off: the app only prints or shows the link, and `DO_NOT_TRACK=1`, `IMMICH_MEMORIES_NO_SURVEY=1` or `immich-memories survey --never` stop the invitations |
| `server.arcgisonline.com`, `s3.amazonaws.com`, `esa-worldcover.s3.eu-central-1.amazonaws.com` | `network.map_tiles: true` | which map tiles (satellite pictures, heights, land cover) cover the trip area and your home base, or the route of a [track file](../../make/track-files.md#the-ground-under-it); never a photo, a date, a name or the file | off |
| `esa-worldcover-s2.s3.eu-central-1.amazonaws.com` | `network.map_tiles: true`, for a film that rides the [route of a track file](../../make/track-files.md#the-ground-under-it) | which tiles of a public satellite picture cover the area of the route; never a position or the file | off |
| your `network.overpass_url` | that address set and `network.map_tiles: true`, for a film that rides the [route of a track file](../../make/track-files.md#the-surface-of-the-way) | whole squares of a tenth of a degree and the map features to look up, never the route | unset, nobody is asked |
| your `network.overpass_fallback_url` | once if the first Overpass server fails | the same squares and features, never the route | unset, no second server |
| `ace_step.api_url`, `ace_step.flash_api_url`, `musicgen.base_url` | AI music through a remote API | mood, tempo and genre text, a key, a meter and a seed; a Flash service is also sent its own song's score back, rearranged; MusicGen is also sent the generated track, for stem separation | off |
| Apprise notification URLs | `notifications.enabled: true` | the film's title (it can name the people in it), memory type, outcome, duration, output path, the film's Immich link, its warnings, the last 300 characters of the redacted error output; a frame if `attach_thumbnail: true` | off |
| Your `OTEL_EXPORTER_OTLP_ENDPOINT` | as each step of a run ends, when the variable is set | the run's spans: stage names, durations, item counts, peak memory, LLM token counts per stage, the run id, status and source, the web job or scheduled attempt that started it (its id, the memory type, how many pictures), each selection decision (counts, the stage's reasons, and for each dropped clip its asset id, file name, capture time, score and the reason it was dropped), the finished film's type, length, size and clip counts, each LLM call's model names, token counts, finish reason and server address, the web page's own spans (page loads and changes, actions, API calls, with ids and query strings removed by the server before forwarding), each web route (by its template), HTTP call (method, host, path with ids and map tile coordinates replaced), store query (statement without values) and program run (name, its arguments with file names instead of paths and `{redacted}` for names and free text, exit code), each error's type and reasons the app wrote (an error's own message reads `{redacted}`), the logger of each warning, tracebacks cut to the app's own frames. With `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=true`, also each prompt and reply, the names and free text in program arguments, and error messages and warning lines with paths and secrets cut | unset: nothing is sent |
| Your OIDC provider | login with `provider: oidc` | the standard OIDC flow with PKCE | authentication off |
| Configured Immich, reader, caption, render and music endpoints | `preflight`, for enabled/configured services | service/health/model requests with their configured credentials; reader probes can request a one-token reply to `hi` | probes contain no library pictures; notifications are not sent by preflight |
| `huggingface.co`, `github.com` | `models fetch`, the web UI's **Download models** button (same command, as a job); permitted detector downloads during preparation; inference startup or first use | model requests and the 200 MB `music-v5` music archive (SHA-256 checked, skipped when `audio.no_music` is on); no library data | app detector downloads off unless `allow_model_downloads: true`; Compose inference allows them. The GPU overlay's one-shot `immich-memories-caption-models` container fetches the SmolVLM weights at `docker compose up`, before the captioner starts |
| `huggingface.co`, then `dl.fbaipublicfiles.com` if the hub fails | local Demucs on first use, including `capabilities --test-music` | weight requests (the hub's `htdemucs` files, or the Torch Hub checkpoint), no library data | optional stem separation; cache prevents repeat downloads |
| Hugging Face and its download/CDN hosts; `github.com`, `pypi.org` and, on Pascal or Volta cards, `download.pytorch.org` for `make install-flash` | `make install-flash` (the Flash package and its Python dependencies, then the ACE Music V1 Flash weights, about 10 GB, once; a render never downloads them), ACE-Step `lib` mode checkpoint preparation, including music capability tests | checkpoint requests, no library data | optional generated music; the app pins immutable snapshot revisions listed below and refuses incomplete snapshots |
| `raw.githubusercontent.com` | only `titles fonts --install`, `models fetch`, or while the Docker image builds | nothing about your library: 42 Noto files, 43 MB; the WordNet 3.0 corpus, 11 MB, checked by SHA-256 | a render never downloads |
| `cdn.jsdelivr.net` | only `titles fonts --install`, `models fetch` or while a Docker image builds, and only for a Noto file or the WordNet corpus `raw.githubusercontent.com` is too busy to serve, refuses or can't be reached for | nothing about your library: the same file at the same commit, checked by the same SHA-256 | a render never downloads |

The trip prompt also has room for a country and up to 20 object labels; the film-title caller
leaves both empty.

`preflight`'s **Outside call** rows name the hosts for geocoding, map tiles, Overpass and event
search. No rows means those switches are off.
The service probes above can still contact remote endpoints.

The app and inference service disable Hugging Face Hub telemetry before imports, including its
agent-detection request. This does not disable explicitly allowed model downloads.
App-managed model pins and the captioner weights are digest-checked; a Docling snapshot is
revision-pinned. Local ACE-Step prepares immutable, app-pinned Hugging Face snapshots before
initializing its handlers; API mode uses the remote server's checkpoint policy. Download URLs can redirect to CDN hosts;
a firewall allow-list needs those actual destinations too, not just the origin hosts above.


## The one picture seat

| Seat | Setting | What it is shown |
|---|---|---|
| captioner | `editorial.preparation.caption_base_url` | 400 px tiles, a 960 × 320 strip of three keyframes per video, no metadata |
| explicit LLM caption provider | `editorial.preparation.caption_provider: llm` | the same tiles and frame strips, sent through the configured LLM provider |

The LLM caption option is less efficient and can be much more expensive, especially on hosted
infrastructure. Configuring a prose reader alone never enables it.

The heads and detectors run locally or on `advanced.inference.facts_base_url` and bank their facts.
The rules editor builds the Basic draft first. GPU and Full then acquire missing captions and clip
evidence for selected shots and actual candidates. An explicit LLM-caption opt-in permits those
image requests on Basic too. Later films reuse valid entries under their actual producer;
missing facts or a changed producer can require another read. `prepare` can explicitly cover a
wider scope. The selection reader uses the resulting text and never decides sharing.
A shareable film keeps detector and exposure holds even with
`advanced.editorial.strict_sharing: false`; a caption cannot clear them. Only your explicit
clearance on a picture can lift those holds. `strict_sharing` also permits clean-evidence sharing
on Basic without captions.

Two features ask a reader something besides the editor, and both send text only. Music
selection reads the cut's text (thesis, story titles, ingest captions) and the film's facts (memory
type, main stories, season, how many shots move), and falls back to a mood those facts pick; `music add` on a standalone video takes `--mood` or plays calm, and sends
nothing. A special-day scan asks only about events: four of the event's prepared captions and its
recorded facts, with nobody's name.


## Fonts

A render never downloads a font. Titles use fonts for the supported scripts, and where it comes from
depends on how you installed:

- **Docker:** the image fetches all 42 Noto script files at build time, each checked against a
  SHA-256 pinned in the code. A running container includes the shipped script-font collection and makes no font download.
- **pip / uv:** the wheel carries the title families and Noto Sans (Latin, Greek, Cyrillic,
  Vietnamese). Arabic, Hebrew, the Indic scripts, Thai, Chinese, Japanese, Korean and the rest are
  43 MB, so they come from one explicit step:

```bash
immich-memories titles fonts --install
```

It fetches from `raw.githubusercontent.com` (the Noto project's repositories, pinned to one commit
and one tag). When that host is busy or unreachable, it takes the file from `cdn.jsdelivr.net`, a
public mirror of the same repositories. Either way it refuses any file whose digest doesn't match.
Skip the step, and a title with letters no installed font covers draws what it can and logs one line naming the step.


## Geocoding and maps

Both off. Both worth turning on if you are fine with what they send.

```yaml
network:
  geocoding: false
  geocoding_url: ""       # a self-hosted Nominatim, e.g. http://nominatim.lan:8080
  map_tiles: false
  overpass_url: ""        # an Overpass server, e.g. http://overpass.lan/api/interpreter
  overpass_fallback_url: ""  # a second Overpass server if the first fails
```

**`geocoding`** asks Nominatim about each trip's centre and about the places of the pictures in
the film's own window (a month, a year), home included, each rounded to 2 decimals (about a
kilometre) before it leaves. Nothing else goes with it: no picture, no date, no name. One request
per place, at most one a second, with a User-Agent naming this app, and every answer is kept in the
[store](.././database.md), "nothing here" included, so a place is asked about once, ever, not once per
film. A first year at home is a few hundred places; after that almost nothing. The rest of the
library is never walked.

What it buys:

- **City and village names.** Immich can label a picture after a nearby town or district.
  The display uses OpenStreetMap's city, town or village: Berlin across its neighborhoods,
  rather than a new label for Mitte or Kreuzberg. Captions, location cards and map pins agree.
- **Trip names from the map**, at the trip's scale: the city or town rather than a
  village inside it, or the region.
- **Names in the film's language** ("Nicosie" instead of "Nicosia"). Country names are translated
  offline either way.

A nightly `auto run` that finds a trip geocodes it the same way. Set `geocoding_url` to your own
Nominatim and the requests go there instead; the switch still has to be on.

**`map_tiles`** fetches satellite pictures, heights and land cover for the trip fly-over, the static trip
map and the map moves between places: hundreds of satellite tiles for a fly-over. Off, a trip
opens on the ordinary title card and location cards keep their text on the style's background.
The same switch controls [the ground under a route](../../make/track-files.md#the-ground-under-it),
whether you uploaded the recording, put it in a folder or connected Garmin or Intervals.icu.
The app asks for missing tiles. The tile providers can tell which area the route crosses.
They never get the recording or your photos. Turn the switch off to draw the line on plain paper.
You can still [download recordings](../../make/track-files.md#download-recordings-for-a-film).

Privacy mode stops the cut's places from being asked about, but not the trip names: with
`geocoding: true` a trip's real centre has been asked about before the fake city is picked.


## Update check

The app never looks for a newer release on its own. Three ways to ask:

- **Check for updates** in Settings.
- `immich-memories version --check`.
- `updates.check_daily: true`, which checks at most once a day and shows a dismissible banner in the
  web app and one line in the run log.

```yaml
updates:
  check_daily: false      # api.github.com, once a day at most
```

Every one of them sends the same single request: an unauthenticated `GET` of
`https://api.github.com/repos/sam-dumont/immich-memories/releases`. GitHub sees your IP address,
as with any request. It does not see your version, an install id or any setting: the user agent is
the plain word `immich-memories`, and the comparison with the running version happens on your
machine. A failed check prints why it failed, without a traceback, and changes nothing.

To turn the daily check off, set `updates.check_daily: false` (or leave it out). The result is kept
in the [store](../database.md), as the list of release tags, so an upgrade changes the answer
without a new request.


## Files on disk, and cancellation

The annotation database and its SQLite sidecars are restricted to the current user. Previews are
replaced atomically at mode `0600`; a corrupt preview gets one fresh fetch. Cancellation stops
before the next caption request and terminates the detector worker's process group; committed
facts stay for the next run.

## ACE-Step checkpoint revisions

Local `ace_step.mode: lib` downloads these immutable Hugging Face revisions before
initializing ACE-Step 1.5. The shared snapshot is always needed; only the selected
extra DiT and planner are downloaded. API mode uses the remote server's checkpoints.

| Repository | Commit |
| --- | --- |
| [ACE-Step/Ace-Step1.5](https://huggingface.co/ACE-Step/Ace-Step1.5/tree/19671f406d603126926c1b7e2adc169acbcade22) | `19671f406d603126926c1b7e2adc169acbcade22` |
| [ACE-Step/acestep-5Hz-lm-0.6B](https://huggingface.co/ACE-Step/acestep-5Hz-lm-0.6B/tree/148d8ea0225bdab342ee1ae3a354275ccd60ca80) | `148d8ea0225bdab342ee1ae3a354275ccd60ca80` |
| [ACE-Step/acestep-5Hz-lm-4B](https://huggingface.co/ACE-Step/acestep-5Hz-lm-4B/tree/0a3ec94b557aea7d508da38b31cfe7341f6ff737) | `0a3ec94b557aea7d508da38b31cfe7341f6ff737` |
| [ACE-Step/acestep-v15-turbo-shift3](https://huggingface.co/ACE-Step/acestep-v15-turbo-shift3/tree/625a282f7c8d882c930a5e500be4c82800f84fb4) | `625a282f7c8d882c930a5e500be4c82800f84fb4` |
| [ACE-Step/acestep-v15-sft](https://huggingface.co/ACE-Step/acestep-v15-sft/tree/c410d249e71ea9385a7b586865e65b1473e1098d) | `c410d249e71ea9385a7b586865e65b1473e1098d` |
| [ACE-Step/acestep-v15-base](https://huggingface.co/ACE-Step/acestep-v15-base/tree/e432212fec32b8965a14ffa57ae653438d6abd14) | `e432212fec32b8965a14ffa57ae653438d6abd14` |
| [ACE-Step/acestep-v15-turbo-shift1](https://huggingface.co/ACE-Step/acestep-v15-turbo-shift1/tree/5b86586cc1faecd5214281b05440c8903b6da20f) | `5b86586cc1faecd5214281b05440c8903b6da20f` |
| [ACE-Step/acestep-v15-turbo-continuous](https://huggingface.co/ACE-Step/acestep-v15-turbo-continuous/tree/f8e893768347fd42f5988e07d1d80675fc3e5718) | `f8e893768347fd42f5988e07d1d80675fc3e5718` |
| [ACE-Step/acestep-v15-xl-base](https://huggingface.co/ACE-Step/acestep-v15-xl-base/tree/220c1166efbdd9583eafcb12eb160594bbfcb241) | `220c1166efbdd9583eafcb12eb160594bbfcb241` |
| [ACE-Step/acestep-v15-xl-sft](https://huggingface.co/ACE-Step/acestep-v15-xl-sft/tree/d06de46b4622f781cf07f4a013a67d591ca52819) | `d06de46b4622f781cf07f4a013a67d591ca52819` |
| [ACE-Step/acestep-v15-xl-turbo](https://huggingface.co/ACE-Step/acestep-v15-xl-turbo/tree/d4a0b288b83ebb7e25a8c0b32c573c22e134e8ee) | `d4a0b288b83ebb7e25a8c0b32c573c22e134e8ee` |

The snapshots live in a `pinned-<checkpoint-set>` subdirectory of
`ACESTEP_CHECKPOINTS_DIR` (default `~/.cache/ace-step/checkpoints`). Existing
unpinned files stay untouched and are not used. A failed or incomplete download
stops initialization instead of falling back to the latest upstream weights.
Updating a pin selects a new cache directory.
