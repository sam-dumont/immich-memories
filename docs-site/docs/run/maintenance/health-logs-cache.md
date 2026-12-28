---
title: "Diagnostics and monitoring"
---

# Diagnostics and monitoring

Start with preflight when a film fails. Health endpoints are for monitoring the running web process.

## Preflight

The health endpoints say whether the web process is up. `preflight` says whether a film will work
on this machine:

```bash
immich-memories preflight        # one row per check: OK, WARNING, ERROR or SKIPPED
immich-memories preflight -v     # also fills in details for the OK rows
```

WARNING and ERROR rows always show their cause and fix in the Details column.
In Docker: `docker compose exec immich-memories immich-memories preflight`.

It checks the Immich connection and API key (and each extra account), the model files and their digests,
the title renderer, hardware encoding, the output folder, the home base, config paths that don't exist on
this machine, configured notification readiness and saved delivery health, the memory the box has,
and configured service endpoints: caption server, text model, render worker, and ACE-Step when
it is set to run on this machine. It does not send a notification. Its **Outside call** rows name
enabled geocoding and map destinations, not every outside endpoint ([Privacy](../privacy.md)).
A warning names what is missing and the cut still runs
without it, for example `Music (ACE-Step)` falling back to a bundled track. Any error exits 1, so a
script or a setup step can stop on it. Run it after an install, an upgrade or a config change.

The reader check waits up to 10 seconds per HTTP operation. If a connected reader times out while
sending its answer, its row says **Reader is slow to answer**; retry once the server is idle. This
changes only the preflight probe; `llm.timeout_seconds` still controls normal reader requests.
Other preflight checks keep their own timeouts.

For an explicitly requested local model check:

```bash
immich-memories capabilities --verify-local
```

This executes synthetic reader/vision and configured local audio checks. It does not download
missing models. Use it after installing local runtimes; ordinary `capabilities` reports the
configuration without this verification work.

## Health endpoints

| Endpoint | Returns | Use it for |
|---|---|---|
| `GET /health/live` | `200` while the web process answers, `{"status": "alive", "version": …}`. Never contacts Immich | liveness probe |
| `GET /health/ready` | `200` with `status: ready` when configuration and authenticated Immich access work; `503` with `status: degraded` otherwise | readiness probe, Uptime Kuma, blackbox exporter |
| `GET /health` | After host validation, always `200`: a ready payload is rewritten to `ok`, a degraded one passes through as `degraded`; an unaccepted host receives `421` | compatibility only, never a probe |

All three are unauthenticated, on purpose: a container runtime has no session. The Immich check is
bounded at 5 seconds, and the answer is reused for up to 10 seconds so a busy poller doesn't hammer
Immich. With login on, only a logged-in session sees configuration, Immich connection, automation
and run details. A probe gets the status and version; the detail fields are `null`. A degraded
status never stops the app: the UI still serves.

Example of `/health/ready` with login enabled and no authenticated session. Operational details
are present as `null`:

```json
{
  "status": "ready",
  "configuration": null,
  "immich_reachable": null,
  "immich": null,
  "automation": null,
  "last_automation_attempt": null,
  "last_successful_auto_run": null,
  "pending_delivery_count": null,
  "oldest_pending_delivery": null,
  "notification_health": null,
  "last_successful_run": null,
  "in_process_scheduler": null,
  "disk": null,
  "version": "<the running version>"
}
```


## Logging

`INFO` by default. `immich-memories -v generate …` logs at `DEBUG`; `--log-level WARNING` keeps
warnings and errors. Both are root options, so they go before the subcommand and work for `ui` too.
In a container, set `IMMICH_MEMORIES_LOG_LEVEL=DEBUG`. `generate --quiet` only changes what the
terminal shows. `auto run --quiet` turns logging off for the run and prints one JSON result line;
the generation's own output is still kept in the private attempt log.

Lines look like `2025-12-15 10:30:00,123 [INFO] immich_memories.generate [abc123]: Assembling final
video...`: the bracketed run id ties one run's lines together (`-` outside a run).
`IMMICH_MEMORIES_LOG_FORMAT=json` writes one JSON object per line with the same fields, so
`jq 'select(.run_id=="abc123")'` works. `IMMICH_MEMORIES_LOG_FILE=/path/to/file.log` writes the
same lines to a file as well; in Docker, point it at a mounted path.

Log lines go to stderr. Stdout only carries what a command prints, so `runs storage --json`,
`report --json` and `auto status --json` give you one JSON document you can pipe straight into
`jq`, whatever the log level. `docker logs` shows both streams.


## Traces

Set `OTEL_EXPORTER_OTLP_ENDPOINT` to your OpenTelemetry collector's HTTP port and every run is
traced there: the `run` span at the root, with preparation, discovery, selection and render under
it, the same spans `report` shows. Spans leave as they close, so a render that takes an hour shows
up while it runs, and a run that gets killed keeps what it had already sent. Unset, nothing is sent
and nothing extra is loaded.

```bash
OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
OTEL_SERVICE_NAME=immich-memories   # the default
```

- **Each command is one trace.** `immich-memories generate` (or any other command) opens a
  `cli <command>` span first, so startup, the run and what follows sit under it. The web server
  is the exception: each request is its own trace. Store queries and programs that belong to no
  work (startup reads, housekeeping) are not traced, so they don't bury the runs in a search.
- **One trace from what started the run.** A film started from the web page sits under its
  `job.<kind>` span; a scheduled one sits under `automation.generate`. The run itself runs in a
  child process, which inherits the trace through `TRACEPARENT`.
- The run span carries `run.id`, `run.status`, `run.source` and the run's LLM spend
  (`llm.prompt_tokens`, `llm.stage.<stage>.completion_tokens`, ...).
- **The trace starts in your browser.** With tracing on, the web page loads the OpenTelemetry web
  SDK (about 21 KB gzipped, fetched only then) and records the page load, each page change
  (`route /runs/[run_id]`, with the requests it makes under it), each action that sends something
  (`ui POST /cuts`) and every API call. The page sends its spans to the app server, which forwards
  them to your collector with its own address and token, after taking out query strings, ids and
  paths. The collector never has to be reachable from the browser. Browser spans carry the service
  name `immich-memories-web`.
- **Every hop is a span too.** Each web request is a server span named by its route
  (`GET /api/v1/films/{film_id}`), and joins the caller's trace when the caller sent one. Its path
  is the route too, so an account name or group label in the URL stays home. Each HTTP call
  (Immich, the reader, the render worker, the music service, map tiles) is a client span named by
  method and path, with ids and tile coordinates replaced by `{id}` and no query string. Each store
  query is a span with its statement, never its values. Each program the app starts (ffmpeg,
  ffprobe, ...) is a span with its exit code and its arguments, paths cut to the file name. The
  values that name people or carry your words (`--person`, `--ask`, `--title`, `--album`,
  `--birthday`, a caption drawn on a clip, ...) read `{redacted}` unless content capture is on. The render worker and the
  inference service trace their own side when the same variables are set on them, so a remote
  render shows up inside the run that asked for it.
- **Every selection decision is a span.** Each stage that narrows the pool is a
  `select <stage>` span with how many clips went in, how many came out, how many favourites
  survived, the stage's own reasons, and one `clip.dropped` event per clip it let go (the first
  50): its Immich asset id, the reason the stage gave, and what the clip is (file name, when it
  was taken, its score). An editorial pass adds the model that judged and whether the answer
  came from the cache. "Why isn't that clip in the film" is a search for its asset id.
- **The run span carries the film.** Memory type, how many days it covers, the target and real
  length, file size, clips analysed and selected, where the title came from, and whether it
  reached Immich. Names, album names and asset ids of the film stay in the store.
- **Every LLM call is a `chat <model>` span** that follows the OpenTelemetry GenAI conventions:
  provider, the model asked for and the one that answered, temperature, `max_tokens`, JSON
  output, the tokens in and out (cached and reasoning included), finish reasons, the reply's id and
  the server's address. Retries stay inside one span, one `gen_ai.attempt` event each, and the
  caption worker's calls and each answered batch line get a span too. Some backends have a
  GenAI view of their own (token cost per model, slow calls), and these spans feed it.
- **Prompts, replies and names stay out unless you ask for them.** They carry people's names and
  captions. Set `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=true` to record them as
  `gen_ai.input.messages` and `gen_ai.output.messages`, to keep the names and free text in
  program arguments, and to keep an error's own message. Pictures are never recorded, only how
  many went in. Paths and keys are cut either way.
- A failed stage is an error span with its exception: its type and the app's own frames. So is an
  error a hop records (a refused connection, a route that failed, a store write the database
  refused) and one the web page forwards. The error's message reads `{redacted}`: it quotes
  whatever failed, and a store error quotes the values it was writing, a person's name
  included. With content capture on, the message is kept, with paths cut to the file name and
  secrets redacted. A reason the app writes itself ("the job exited with status 3") is always
  kept.
  Logged warnings are span events, the first 20 per span: the logger that wrote each one, and
  its line only with content capture on, since a log line can quote a name too.
- Export is OTLP over HTTP (protobuf). `OTEL_EXPORTER_OTLP_PROTOCOL=grpc` is refused with a
  warning: point the endpoint at port 4318 instead.
- The standard variables apply: `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` (used as-is),
  `OTEL_EXPORTER_OTLP_HEADERS` for a token, `OTEL_EXPORTER_OTLP_TIMEOUT` (milliseconds, as the
  spec says), `OTEL_RESOURCE_ATTRIBUTES`, and `OTEL_SDK_DISABLED=true` to switch it off.
- A run sends a lot of spans: tens of thousands of store queries for a year film. The export queue
  holds 65,536 by default (`OTEL_BSP_MAX_QUEUE_SIZE` changes it); a collector that can't keep up
  makes the SDK drop the overflow, never slows the run.
- A collector that's down costs one warning. The run itself is never failed by it, but a process
  waits up to the timeout (10 seconds by default) for the last spans before it exits.

With `IMMICH_MEMORIES_LOG_FORMAT=json`, every line written inside a span carries its `trace_id` and
`span_id`, so a log backend can jump from the line to the trace. That includes the server's
progress lines for a scheduled run. Scheduled runs start as child processes of the server and
inherit its environment, so setting the variables on the server container covers them.


## Model files

```bash
immich-memories models fetch
```

The app's **Download models** button runs this same command during installation. Run it after
an upgrade to verify the new pins. Basic fetches the encoder and WordNet; GPU/Full also
fetch detectors and Laya. With effects on, every tier also fetches an optional outline model
(RF-DETR-Seg-nano, 38 MB, Apache-2.0) for [one person through
time](../../make/photos-and-live-photos.md#groups-of-pictures): if that one download fails, the
command says so and goes on. An enabled app-owned local reader also fetches its pinned model and projector; custom GGUF paths remain your responsibility. Matching pinned files are reused. `--force` downloads again;
`--detectors` fetches detectors even on Basic. `--no-detectors` skips them, but does not make a
GPU/Full cut work without required models.

## Where a run's output goes

Docker:

```bash
docker compose logs -f immich-memories
```

Kubernetes:

```bash
kubectl logs -n immich-memories deploy/immich-memories -c immich-memories -f
```

Web jobs keep their own output under `cache/web-jobs/`; daily automation uses
`cache/automation-output/`. These are on the persistent data volume.
For selection-model costs, inspect the attempt's `llm-usage.json`; token totals are a lower bound
when a provider does not report usage.

## Model usage records

Selection attempts record model calls, cache hits and token counts in `llm-usage.json` beneath
`cache/editorial-runs/`. [Reader setup](../../better/reader.md) explains service behavior.

## Caches

- Disk growth, sizing and safe cleanup: [Storage and backups](./storage-backups.md#caches), and
  [clear only disposable caches](./storage-backups.md#clearing), while idle.
- Moving an install: [config, keys and the store](./storage-backups.md#moving-an-install).
- What a second cut reuses: compatible facts are reused, and new inputs or changed producers are
  prepared again ([detector versions](../reference/detector-facts.md)).
- The facts a cut measures: [selection internals](../../reference/selection-internals/pixel-evidence.md).
- Downloaded video files are checked before reuse; an incomplete download is never a cache hit.
