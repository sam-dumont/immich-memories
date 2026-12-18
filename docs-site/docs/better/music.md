---
title: Generate a soundtrack
---

# Generate a soundtrack

Your film already gets music: a bundled track, or an audio file you choose. A generator makes an original track for the film's mood and length. It is optional and off by default.

The music reads the season in your home base's hemisphere, the same way titles do (set the home base in Settings, or `trips.homebase_latitude`). The mood follows what the film is. A birthday or a trip gets a lively mood, an ordinary month moves with how many of its shots play, and a quiet month of still photos gets calm. A text reader can choose it from the cut's text; without one, the film's own facts do. [How the music is picked](../reference/output-rendering.md#music) has the table.

The generator picks a style from the film's mood, and the pick follows what was kept in listening tests on real films. Each mood has its own short list: calm leans on solo piano, lo-fi, neo-soul, downtempo and trip hop; tender on lo-fi, piano and neo-soul; nostalgic on lo-fi, neo-soul, piano, post-rock and trip hop; happy on city pop and lo-fi; energetic on funk, lo-fi, post-rock and drum and bass. A style that was kept in fewer than four takes out of ten for a mood is left out of that mood. Acoustic folk, jazz trio, indie rock, orchestral, ambient and metal exist in the caption matrix but the app never picks them by itself. When the reader names a genre or a style for the film, that wins over the list.

A generated soundtrack plays as one piece. With ACE Music V1 Flash or ACE-Step, a film up to 82 seconds gets a single take asked 8 seconds longer and cut at the last frame, so the take's closing bars and the silence after them never play over the ending card; a longer one joins up to 3 takes of at most 90 seconds that share one style, tempo and key, on a bar line, and repeats them past 270 seconds. Every take gets a key and a 4/4 meter chosen with the mood, because the models left to guess did worse in every style.

Without a generator, a film plays one bundled track, looped onto itself where its own music repeats, so it never jumps to a different piece. The bundled mix is mastered to the same loudness as a generated one.

Choose the route for your machine:

| Setup | Route |
|---|---|
| Apple Silicon checkout | Local ACE Music V1 Flash, in a separate audio environment. |
| Native NVIDIA checkout | Local ACE Music V1 Flash, or an ACE-Step API server. |
| App container, cluster | A [Flash server](#flash-from-a-mac-for-other-hosts) on a Mac, or an ACE-Step API server. |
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

### Tempo

Music steps down with the hardware, all the way to no generation. A film starts on the best rung its host can run: Flash as the host allows (streamed before staged), then Flash's low-memory configuration (the INT4 language model, every low-VRAM switch, a float32 decoder, compile off), then ACE-Step XL where it fits, then the bundled library. A take that fails on a rung (out of memory, a CUDA error, a worker that dies or times out, silent or non-finite audio) is tried once on the next one, and the log says which rung failed and why. The film itself never fails because of its music. `immich-memories preflight` and `capabilities` show the rung a host starts on.

The film chooses the key and a 4/4 meter, as for every generator. Flash plans the tempo itself, and left alone it once wrote 167 bpm for a serene solo piano. The app asks Flash for its plan first, moves a tempo that falls outside the mood's band to the nearest edge, and generates the take at that tempo. A tempo inside the band is kept as Flash wrote it. The log line of a take shows both numbers.

| Mood | bpm | Mood | bpm | Mood | bpm |
|---|---|---|---|---|---|
| calm | 50 to 100 | nostalgic | 55 to 110 | happy | 75 to 145 |
| peaceful | 50 to 105 | mysterious | 60 to 115 | inspiring | 80 to 155 |
| sad | 50 to 105 | tender | 65 to 120 | uplifting | 80 to 160 |
| melancholic | 55 to 105 | romantic | 65 to 130 | exciting | 85 to 165 |
| dramatic | 85 to 170 | playful | 70 to 140 | energetic | 90 to 170 |

Each band runs from the slowest to the fastest tempo the app's caption tables give that mood across their styles. Drum and bass keeps 160 to 176 bpm and trip hop 65 to 100, whatever the mood.

### ACE-Step on a Mac

ACE-Step 1.5 stays supported. A host that holds ACE-Step XL but has no Flash installed keeps generating with XL, and pinning `model_variant: xl-turbo` always uses it. From your checkout:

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
runs a small service from the checkout where `make install-flash` is done. It holds no model while
idle: each take runs Flash's worker, the same one a local film uses, and the model is freed when the
take ends. It makes one take at a time, with the mood's tempo band applied. A second request is
answered `409 busy` with a `Retry-After`, and the app waits and asks again until `timeout_seconds`.

```bash
FLASH_SERVICE_HOST=0.0.0.0 FLASH_SERVICE_TOKEN_FILE=~/flash-token \
  .venv/bin/python -m immich_memories.audio.generators.flash_service
```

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
library when the Mac does not answer (asleep, off the network, or Flash not ready) or a take fails.
`GET /health` on the service says which: `503` when Flash is not installed there. `immich-memories
preflight` shows the row. The ACE-Step server is not asked while `flash_api_url` is set; pin
`model_variant: xl-turbo` to use it.

A take is a job, not one long request, because a take runs from half a minute to several and a
proxy cuts a request that long. The app posts the take (caption, key, meter, duration, seed and the
tempo band) to `/v1/takes`, polls `/v1/takes/<id>` every few seconds, downloads
`/v1/takes/<id>/audio` and deletes the job. The service checks the bearer token on everything except `/health`.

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
    <string>/path/to/immich-memories/.venv/bin/python</string>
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

When the music server and the render worker are on different machines, the app starts the
music as soon as the worker has the film, so the two run at the same time. The take is made for
the longest film the worker may return and cut where the real one ends. The app keeps it only if
the film that comes back asks for the same music (same scenes, moods and cadence) and is no
longer than the take; otherwise it makes the music again. Stems are separated after the film is
back, because the separator often runs on the worker's GPU. A take that fails while the worker
renders is made once more after the film is back. On a three-minute film with an XL server on
another machine and an NVENC worker, the run's wall time went from 376 to 433 seconds down to 289
to 345 ([numbers](./measured.md#gpu-render-path)).

The app only overlaps them when they can't fight over one card:

| Setup | Music starts |
| --- | --- |
| ACE-Step (and MusicGen, if on) in `api` mode on another host than `render.worker_base_url` | While the worker renders |
| ACE-Step in `api` mode on the worker's host (same name, or both on loopback) | After the film is back |
| ACE-Step in `lib` mode, inside the app | After the film is back |
| No render worker | After the film is back |
| A film that plays a bundled track (no XL server) | Nothing to start |

The app compares host names. Two services on one card under different names, like time-sliced
Kubernetes pods or two containers on one GPU, look like two machines to it. Render and music running together on one small card
haven't been measured: a take that runs out of memory is made again after the film, but the
render itself could fall back to software encoding.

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
