---
title: Generate a soundtrack
---

# Generate a soundtrack

Your film already gets music: a bundled track, or an audio file you choose. A generator makes an original track for the film's mood and length. It is optional and off by default.

The music reads the season in your home base's hemisphere, the same way titles do (set the home base in Settings, or `trips.homebase_latitude`). The mood follows what the film is. A birthday or a trip gets a lively mood, an ordinary month moves with how many of its shots play, and a quiet month of still photos gets calm. A text reader can choose it from the cut's text; without one, the film's own facts do. [How the music is picked](../reference/output-rendering.md#music) has the table.

ACE Music V1 Flash gets a brief for each film (see [below](#what-flash-is-asked-for)). The other generators pick a style from the film's mood, and the pick follows what was kept in listening tests on real films. Each mood has its own short list: calm leans on solo piano, lo-fi, neo-soul, downtempo and trip hop; tender on lo-fi, piano and neo-soul; nostalgic on lo-fi, neo-soul, piano, post-rock and trip hop; happy on city pop and lo-fi; energetic on funk, lo-fi, post-rock and drum and bass. A style that was kept in fewer than four takes out of ten for a mood is left out of that mood. Acoustic folk, jazz trio, indie rock, orchestral, ambient and metal exist in the caption matrix but the app never picks them by itself. A style you ask for wins over the list. A genre the reader names is followed when the mood's list allows it.

## What Flash is asked for

The brief is a genre, its instruments, a tempo range, a key, an energy curve and a one-line theme, made from the film's facts. The genre comes from a roster of 94 in 15 families: rock, pop, folk, country, latin, funk and disco, soul, hip hop beats, electronic, jazz, film score, piano, ambient, world and reggae. A genre you never want goes in [`audio.refused_genres`](#genres-you-never-want).

The film's energy and what it has earned (below) say which genres it may have. With a [text model](../how-it-chooses/what-a-model-adds.md), it names the families that suit what happens in the film, best match first, and the kind of film is left out of it. Without a model the kind of film narrows the genres instead, and a film where at least half the shots carry music in their own sound (a concert, a dance) is offered the live genres.

A family is drawn first, then a genre inside it, so a large family does not come up more for its size. Each family the model named comes up three times less often than the one before it. Without a model the families are equal. A family and a genre your last 8 films played both come up less. Inside a family every genre that fits weighs the same, with a few that suit the season a little more. The draw is random: two films alike can sound different, and so can a remake of the same cut. A style the model describes in its own words ("mariachi with trumpets") wins over the draw.

The loudest genres have to be earned by an energetic film. Stadium rock, drum and bass, post-rock and the adventure score need pictures in full swing, funk and disco need company (music or groups of three or more in 30 % of the shots), and punk, hard rock or carnival soca accept either.

### Genres you never want

No genre is refused by default. List the ones you don't want to hear, in your own words:

```yaml
audio:
  refused_genres: [metal, smooth jazz, ska]
```

A word refuses every genre with it in the name: `jazz` also takes out jazz funk and gypsy jazz. The name of a family takes out the whole family. It holds for generated music, for a style the text model describes and for bundled tracks that have a style. If you refuse everything that fits a film, it gets one of the others. The song you pick yourself always plays.

Flash reads the brief as one description of the whole song. The energy curve is kept with the run and is not part of that description, and the brief plans no order of sections.

The run report has a `music` section with the genre, the shortlist, what the model allowed, the seed and the reasons, and `runs why` prints the same in one line. A style the reader described in its own words is not written to either.

## Takes and length

With ACE Music V1 Flash, a film gets one song for its whole length, and the [cuts follow its beat](../make/titles-maps-music.md#cuts-on-the-beat). The song is asked 8 seconds longer than the film and cut at the last frame, so its closing bars never play over the ending card. Flash itself stops at 10 minutes. A longer film, or a song that ends early, goes back to an earlier bar line and plays on, and the log says so. The song gets a key and a 4/4 meter chosen with the mood, because the models left to guess did worse in every style.

Without a generator, a film plays one bundled track, so it never jumps to a different piece. The same film made again gets the same track. When the film outlasts it, the track loops before its outro: from one bar line back to another that sounds like it, a whole number of bars, so the beat never breaks and no ending plays in the middle of the film. The solo pianos, and a few rock and drum and bass tracks, have no beat clear enough to cut on; a film that plays one keeps its own timing. The bundled mix is mastered to the same loudness as a generated one.

Choose the route for your machine:

| Setup | Route |
|---|---|
| Apple Silicon checkout | Local ACE Music V1 Flash, in a separate audio environment. |
| Native NVIDIA checkout | Local ACE Music V1 Flash. |
| App container, cluster | A [Flash server](#flash-from-a-mac-for-other-hosts) on a Mac. |
| Existing MusicGen server | MusicGen API, also usable as an ACE-Step fallback. |

## Local on a Mac

Film music comes from [ACE Music](https://acemusic.ai) V1 Flash. From your checkout:

```bash
make dev-mac
make install-flash
```

Every checkout and worktree needs its own `make install-flash`. The model lives in `.venv-flash` next to the checkout. The weights, about 10 GB, are downloaded once into `~/.local/share/acemusic/models` (set `ACEMUSIC_MODELS_DIR` to put them elsewhere) and shared by every checkout. Flash follows its own launch table for the memory it has: a Max or Ultra Mac streams, every other Mac writes the whole song first and renders it afterwards (`--staged`, 4-bit language model). A staged 60 s take took about 7 GB of system memory on an Apple Silicon Mac, so the default asks for 16 GB or more of unified memory. Flash's weights are under the [ACE Music v1 Flash Community License](https://huggingface.co/ACE-Music/ACE-Music-V1-Flash/blob/main/LICENSE), which is why this app credits ACE Music with a link to [acemusic.ai](https://acemusic.ai) in its header and in the output of `--help` and `version`.

Then turn it on:

```yaml
advanced:
  ace_step:
    enabled: true
    mode: lib
```

`model_variant: auto`, the default, generates with Flash on a host that holds it and has it installed. A host that cannot run it plays a [bundled track](../make/titles-maps-music.md) instead, and so does a host where Flash fails to run. The run log and the report say "bundled track" with the reason, and `immich-memories preflight` shows the same line and names the model it found. `model_variant: flash` pins Flash; `xl-turbo`, `turbo` and `base` pin the older ACE-Step models and keep working as written (see [ACE-Step](#ace-step-on-a-mac)).

A 60 second track takes about 30 seconds on an M5 Max, and a 90 second one about 50. Flash runs in a worker process for each take, one model process at a time, and the worker is gone when the take is. An app-owned local reader releases its model memory before local music or stem separation. An external reader server owns its own memory and must leave enough free for audio.

### When the machine is too small

Music steps down with the hardware, all the way to no generation. A film starts on the best rung its host can run: Flash as the host allows (streamed before staged), then Flash's low-memory configuration (the INT4 language model, every low-VRAM switch, a float32 decoder, compile off), then ACE-Step XL where it fits, then the bundled library. A take that fails on a rung (out of memory, a CUDA error, a worker that dies or times out, silent or non-finite audio) is tried once on the next one, and the log says which rung failed and why. The film itself never fails because of its music. `immich-memories preflight` and `capabilities` show the rung a host starts on.

### Tempo

The film chooses the key and a 4/4 meter, as for every generator. Flash plans the tempo itself, and left alone it once wrote 167 bpm for a serene solo piano. The app asks Flash for its plan first, moves a tempo that falls outside the mood's band to the nearest edge, and generates the take at that tempo. A tempo inside the band is kept as Flash wrote it. The log line of a take shows both numbers.

### The score and the song map

Flash writes a score (ABC notation) before the music, and the music follows it. That's one more pass of the language model per take, on top of the timings above. The run's `music` folder keeps the score (`flash_v0.abc`) and a map of the song (`song_map_v0.json`): tempo, metre, beats, bar numbers and the score's section names, in seconds of the music file the film plays. The cut also reads the song's [peak](../make/titles-maps-music.md#cuts-on-the-beat) from it.

Flash starts its audio partway into the first bar it wrote. The app listens for the score's notes to find the start of the next bar. Where a tune comes round twice a bar, the score's chords settle which half. `downbeat_confirmed` means the kick drum is loudest on the beat the notes call first. Even with no drums, the notes alone can place the bar lines (`notes_settle_bar`). In either case the [cuts follow the map's beats and prefer its bar lines](../make/titles-maps-music.md#cuts-on-the-beat).

The score is used only when the song plays it: the tempo matches within 3% (or half or double it: the reader hears 80 to 160 beats a minute), and the notes keep the same place in the bar all through. Otherwise the map only lists the beats and says why. At half tempo the reader hears every other beat, so a bar line may fall between two of its beats. If the reader took the off-beats for the beat, the kick drum has to say so clearly, and then the map's beats move to the score's (`beats_from: score`). A tune that sounds the same every bar gives bar lines but no way to tell one bar from another: that map has `bars_numbered: false` and no sections. A song looped to cover a longer film gets that too, and so does a score that changes metre. Where the drums are too faint to read a beat, the beats come from the score only if its notes match the song strongly, and the map marks them `beats_from: score`. Otherwise there's no map.

Flash sometimes plays a bar more or less than it wrote. A section marked `confirmed` had its notes heard where the map puts it; one that isn't may be a bar or two off. Neither says you'll hear the section change. A missing map never costs the film its music.

### A quiet part before the big moment

When one part of the film clearly outweighs the others, Flash's song is rearranged so its peak starts where that part does: intro, build, peak and outro. The app lets Flash write its score, rebuilds it from Flash's own passages, and has Flash play the result. A part that opens on a clip with its own music doesn't count, since the song steps aside there.

A quiet part comes before the peak only when the film is calm there. It starts with the run of stills, without music of their own or a crowd, that ends where the big moment starts, and lasts as long, in whole bars. Under 6 seconds there is none and the build runs straight into the peak. It never passes 20 seconds or a fifth of the film. It is the same song at half its pace: bars of Flash's own tune with their own chords, two long notes to a bar. With title cards on, the intro and outro are as long as the opening and ending cards (two bars at least).

The big moment is the story with the most screen time. In a film that is mostly one story, such as a trip, it is the day with the most. "Clearly" means at least a quarter more screen time than the next one, and at most half the film. A moment that opens or closes the film leaves no room for a peak.

Even without a clear peak, the song can get quieter before a chapter card or during a long video that has no music of its own. If there's nothing to plan for, or the app can't rearrange the score safely (too short, repeat signs, a change of metre), the song plays through as Flash wrote it. Rearranging it costs a second start of Flash's models per take. If Flash times out along the way, that take ends there, and the next rung is tried like after any failed take.

The `music` folder keeps `flash_v0.abc` (what was played), `flash_v0.own.abc` (what Flash wrote) and `flash_v0.shape.json` (the plan in bars, and why it was left alone if it was).

Flash plays a quiet part anywhere from as loud as the rest to a few dB under it, so the app lowers it the rest of the way, to about 3.5 dB, and never by more than that. The music eases down over the first bar and comes back over the last one, just as the next section starts. Before the big moment, that section has to be the chorus. The film's biggest moment is cut to [land on that chorus](../make/titles-maps-music.md#cuts-on-the-beat).

If the app can't find a section start for sure in the finished song, it leaves just that stretch alone. In `flash_v0.shape.json`, `quiet_parts` lists where each quiet part starts and ends and how much the app lowered it (0 dB if Flash already played it quietly enough). The music preview in the web app isn't rearranged.

| Mood | bpm | Mood | bpm | Mood | bpm |
|---|---|---|---|---|---|
| calm | 50 to 100 | nostalgic | 55 to 110 | happy | 75 to 145 |
| peaceful | 50 to 105 | mysterious | 60 to 115 | inspiring | 80 to 155 |
| sad | 50 to 105 | tender | 65 to 120 | uplifting | 80 to 160 |
| melancholic | 55 to 105 | romantic | 65 to 130 | exciting | 85 to 165 |
| dramatic | 85 to 170 | playful | 70 to 140 | energetic | 90 to 170 |

A film with a brief keeps its genre's own range instead (lo-fi stays between 70 and 92 bpm, drum and bass between 168 and 176); the table applies to a style the reader described in its own words. Each mood band runs from the slowest to the fastest tempo the app's caption tables give that mood across their styles. Drum and bass keeps 160 to 176 bpm and trip hop 65 to 100, whatever the mood.

### ACE-Step on a Mac

:::warning ACE-Step is deprecated
Every ACE-Step model is deprecated in 1.2.0 and goes away in the next major version. It still makes music: one song of up to 90 seconds, looped for a longer film. Cuts no longer follow its beat. A run and `immich-memories preflight` both say so.

Move to Flash: any machine that runs ACE-Step XL has room for it. If yours can't run Flash, point `flash_api_url` at [a machine that can](#flash-from-a-mac-for-other-hosts), or leave the generator off and films play the bundled library.
:::

A host that holds ACE-Step XL but has no Flash installed keeps generating with XL, and pinning `model_variant: xl-turbo` always uses it. From your checkout:

```bash
make install-acestep
make check-local-audio
```

Every checkout and worktree needs its own `make install-acestep`. The audio stack lives in `.venv-acestep` next to the checkout. The check generates and separates real audio locally; a bundled fallback does not pass it. It picks the model the same way films do: with Flash installed it generates with Flash, otherwise with the 4B XL model without a planner (about **21 GB free for resident weights** and **20 GB on disk**), and on a host below both bars it generates nothing and fails, since a pass on the 2B model wouldn't tell you anything about your films.

ACE-Step music is generated only when it comes from the 4B XL model, which sounds clearly better than the 2B one (in paired listening XL won 11 of 14). A Mac with 64 GB or more of unified memory, or an NVIDIA GPU with 16 GB or more, runs it. `turbo` and `base` still run the 2B model as written, with a warning once per run that names `auto`, `xl-turbo` and the bundled library.

The 2B profile without its planner needs about **7 GB free for resident weights** and **6 GB on disk**; XL needs about **21 GB** and **20 GB**. Larger profiles, supported platform versions and audio-environment repairs are in the [audio runtime reference](../reference/local-audio.md#memory-and-disk).

## Local on NVIDIA

Native Linux checkouts take the same `lib` configuration and `make install-flash`. Flash runs on a card with 4 GB or more and 16 GiB of host memory, staged, through its captured-graph runtime (no vLLM). Pascal and Volta cards get torch 2.14.1 (cu126), Turing cards run with compile off and a float32 decoder, and every host that has no C compiler gets one from `make install-flash`. A GTX 1070 and a T1000 each made a 30 s take, in 350 s and 313 s; Ampere and newer are untested. That is five to six minutes for 30 seconds of music, so a cluster should use [a Flash server on a Mac](#flash-from-a-mac-for-other-hosts). ACE-Step on NVIDIA still offloads to the CPU between audio phases by default; set `advanced.ace_step.cpu_offload: false` only when the GPU can keep ACE-Step's models resident. The setting does not affect Flash, Apple Silicon or API servers. See [runtime requirements](../reference/local-audio.md) before installing the native audio stack.

## Flash from a Mac, for other hosts

A host without Flash, a cluster or a container, can take its music from a Mac that has it. The Mac
runs a small service. It holds no model while
idle: each take runs Flash's worker, the same one a local film uses, and the model is freed when the
take ends. It makes one take at a time, with the mood's tempo band applied. A second request is
answered `409 busy` with a `Retry-After`, and the app waits and asks again until `timeout_seconds`,
plus 30 seconds for each second of music asked.

Give the service a folder of its own, on a release tag. Run from a checkout you also work in, it
changes under your films whenever you switch branch:

```bash
git clone --depth 1 --branch v1.3.0 https://github.com/sam-dumont/immich-memories ~/flash-service
cd ~/flash-service
make install-flash-service
FLASH_SERVICE_HOST=0.0.0.0 FLASH_SERVICE_TOKEN_FILE=~/flash-token \
  .venv/bin/python -m immich_memories.audio.generators.flash_service
```

That is about 1.2 GB on a Mac, plus the 10 GB of weights if this Mac doesn't have them yet.

`FLASH_SERVICE_HOST` defaults to `127.0.0.1` and `FLASH_SERVICE_PORT` to `8002`; port 8001 is
where ACE-Step's own server listens when it runs. Make the token with `openssl rand -hex 32` into a
file only you can read. Without one the service takes any request, so bind it to loopback or a
network you trust. Keep it off the public internet either way. Then, on the host that renders:

```yaml
advanced:
  ace_step:
    enabled: true
    mode: api
    flash_api_url: http://mac.example.lan:8002
    flash_api_key: "${FLASH_SERVICE_KEY}"
    timeout_seconds: 3600
```

With `model_variant: auto` or `flash`, a film asks the service for its music and plays the bundled
library when the Mac does not answer (asleep, off the network, or Flash not ready), refuses the key,
or a take fails. `immich-memories preflight` asks the service and says which. The ACE-Step server is not asked while `flash_api_url` is set; pin
`model_variant: xl-turbo` to use it.

### What the service knows, and when to update it

The service plays what it is asked and knows nothing about your film. The app works out what the
song should do, so most app updates don't need a new service. `GET /health` lists what the service
can do, and the app asks for nothing else:

| | the film's song |
|---|---|
| service from 1.3.0 on | shaped to the film, as on a Mac that runs Flash itself |
| service from 1.2 | a plain song: no quiet part, no peak on the biggest moment, no bar lines to cut on |
| service from before 1.2 | the same, and 5 minutes at most, so a longer film loops it |

With an older one the film still gets its music. The run log, the run report and `immich-memories
preflight` say what is missing. An older app keeps working with a newer service. To update:

```bash
cd ~/flash-service
git fetch --depth 1 origin tag v1.3.0 && git checkout v1.3.0
make install-flash-service
```

Then restart it (`launchctl kickstart -k gui/$(id -u)/com.example.flash-service` for the agent below).

A take is a job, not one long request, because a take runs from half a minute to several and a
proxy cuts a request that long. The app posts the take (caption, key, meter, duration, seed and the
tempo band) to `/v1/takes`, polls `/v1/takes/<id>` every few seconds, downloads
`/v1/takes/<id>/audio` and deletes the job. A song shaped to its film is two jobs: `score_only: true`
returns Flash's score without music, then `score` and `bpm` play the app's version of it. Another
film's song may come between the two. A field the service doesn't know is refused with `400` and
named. The service checks the bearer token on everything except `/health`.

To start it at login and keep it running, a launchd agent in `~/Library/LaunchAgents/`
(`launchctl bootstrap gui/$(id -u) <file>` loads it). It is a light process, so `KeepAlive` is all
the "on demand" it needs:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.example.flash-service</string>
  <key>ProgramArguments</key>
  <array>
    <string>/path/to/flash-service/.venv/bin/python</string>
    <string>-m</string>
    <string>immich_memories.audio.generators.flash_service</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>FLASH_SERVICE_HOST</key><string>0.0.0.0</string>
    <key>FLASH_SERVICE_PORT</key><string>8002</string>
    <key>FLASH_SERVICE_TOKEN_FILE</key><string>/path/to/flash-token</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>/path/to/logs/flash-service.log</string>
  <key>StandardErrorPath</key><string>/path/to/logs/flash-service.log</string>
</dict>
</plist>
```

A Mac that sleeps does not answer; films that render then play the bundled library. The weights
and Flash's memory needs are those of a local install ([Local on a Mac](#local-on-a-mac)).

## API server

This is the ACE-Step server, [deprecated](#ace-step-on-a-mac) with the rest of ACE-Step.

Use the upstream [ACE-Step 1.5 REST server](https://github.com/ace-step/ACE-Step-1.5/blob/v0.1.8/docs/en/API.md),
installed following its own server instructions. Its `acestep-api` entry point serves
`GET /health`, `POST /release_task`, `POST /query_result` and the returned audio download URL.
The app expects that API; a Gradio UI alone is not this server. The upstream default port is
8001; set `ACESTEP_API_PORT=8000` to use the example below. Bind a private address reachable
from the app and keep the service off the public internet. Then configure the app:

```yaml
advanced:
  ace_step:
    enabled: true
    mode: api
    api_url: http://music.example.lan:8000
```

The server owns its weights and GPU, so it picks the model. The app asks the server's `/health` which model it serves and generates only when that is an XL model; a server running the 2B model, or one that does not report its model, gets the bundled library instead, and the log names the reason. If your server runs XL but does not report it, set `model_variant: xl-turbo` to say so. Otherwise `model_variant` only applies to `lib` mode. A server that goes quiet for a moment, for example while it decodes audio, does not fail the film: the app retries a dropped poll or download with a growing delay for up to two minutes, and the run log names the reason when it gives up. The app asks the server not to run its 5Hz planner (`thinking`, `use_cot_caption` and `use_cot_metas` all false), because a server with a planner loaded would otherwise rewrite the app's caption before generating. Set `use_lm: true` to let it. Mastering stays in the app either way.

An app in Docker Desktop can reach a native Mac server through `host.docker.internal`. A Mac container cannot use Metal.

### Sharing one GPU with the worker

The app makes the film's music before the film is drawn, on every setup, so the
[cuts can land on its beat](../make/titles-maps-music.md#cuts-on-the-beat). Music and render never
run at the same time, so they never fight over one card. The take is made for the longest film the
cut can come out as and cut where the real one ends.

Tested sharing ACE-Step with the render worker on one small GPU card: both films completed
serially, with generated music and four-stem separation. See
[Measure your setup](./measured.md#render-worker-and-music-sharing-one-gpu) for the numbers.
Use a build containing the model-loading cleanup fix (see
[pinned ACE-Step image](../reference/local-audio.md#in-a-container)). GPU Operator time-slicing
provides access to one card, not separate VRAM pools or model unloading. The combined worker
releases its own models between phases; the separate ACE-Step service must manage its own
lifetime. Run one film at a time on a shared small card. A successful `/health` response does
not prove generation fits: check an actual generated track and its stem separation.

[MusicGen configuration](../reference/local-audio.md#musicgen) uses its own server and endpoint.

## Check the result

In Docker, prefix `immich-memories` commands with `docker compose exec immich-memories`
from the app's installation folder.

```bash
immich-memories preflight
immich-memories music preview RUN_ID
```

Preview before rendering. If generation fails, the app tries the next enabled backend and then a bundled track. The finished run reports the substitution.

Generated music can be separated into stems for ducking under clip audio. The configured inference service, a local Demucs install or an enabled MusicGen server can do that job. [Runtime and mixing details](../reference/local-audio.md).
