---
title: Render on a GPU box
---

# Render on a GPU box

On a plain NAS the render is the long part of every run: what the editor read is banked, the
encode is not, so a second cut of the same month still encodes the whole film on the NAS's cores.
The render worker takes that one stage to a machine with a GPU: NVIDIA, Intel or AMD. Selection stays on the
NAS, and so does the upload back to Immich. Music generation stays with its configured backend;
Demucs stem separation can share the inference worker.

The [combined CUDA worker](../run/reference-setup.md#one-gpu-service) puts this render service,
picture inference, captions and Demucs in one container on port 8092. Its render URL ends in
`/render`; the standalone setup below keeps port 8093.

The render API requires a bearer token, including its health endpoint. The combined worker's
inference, caption and stem routes are unauthenticated. Bind the service to loopback when the app
runs on the same machine; otherwise use a private network and firewall rules that allow only
the app. Keep these ports off the internet.

```mermaid
flowchart TD
    app["App: selection and timing"] -->|"Cut and Immich key"| worker["Trusted NVIDIA worker"]
    immich["Immich originals"] --> worker
    worker -->|"Rendered film"| finish["App: verify, music, upload"]
```

## What it holds

Every job carries the app's own Immich API key, the same one with the same permissions, so the
worker can fetch the selected originals itself. It keeps the key in memory for the job and redacts
it from its messages, but anyone who controls the worker process can read it. Run the worker
somewhere you trust as much as the NAS. If the app never uploads back, give it a read-and-download
key, and that is then all the worker holds.

## Set it up

Use the same app version on both sides. An older worker still renders, back to 1.2.0, but without
what it doesn't know, such as [effects](#effects). The app refuses a worker that is newer than itself
before it sends any footage. On the GPU box, with the NVIDIA container toolkit installed, copy
[`services/render-worker/compose.yaml`](https://github.com/sam-dumont/immich-memories/blob/main/services/render-worker/compose.yaml)
into an empty directory with this `.env`:

```bash
IMMICH_MEMORIES_IMAGE=ghcr.io/sam-dumont/immich-memories:YOUR_APP_TAG
IMMICH_URL=https://photos.example.com
RENDER_WORKER_TOKEN=replace-with-openssl-rand-hex-32
RENDER_BIND_ADDRESS=192.168.1.50    # the worker's LAN address; 127.0.0.1 behind a reverse proxy
```

The worker refuses to start with a token under 32 characters or one with a placeholder word like
`change-me`; `openssl rand -hex 32` gives one that passes. `docker compose up -d` starts it on port 8093. For Kubernetes the same folder has
`kubernetes.yaml`: it wants a Secret with `token` and `immich-url`, one NVIDIA device and the
`nvidia` runtime class. Every worker setting is in the
[worker's README](https://github.com/sam-dumont/immich-memories/tree/main/services/render-worker).

Then on the NAS:

```yaml
render:
  worker_base_url: http://192.168.1.50:8093
  worker_token: ${RENDER_WORKER_TOKEN}
  allow_insecure_http: true
  fallback_to_local: false
```

The request carries your Immich key. The example explicitly trusts this private LAN with
`allow_insecure_http: true`. For HTTPS, configure a reverse proxy, use its URL and omit that opt-in.

On Kubernetes, `deploy/kubernetes/overlays/render-sidecar` runs the worker as a second container
in the app's own pod instead of its own Deployment: the two share a network namespace, so the app
reaches it at `http://127.0.0.1:8093`, loopback, with neither HTTPS nor
`render.allow_insecure_http` needed. See
[the Kubernetes page](../run/reference/kubernetes-operations.md#render-worker-as-a-sidecar).

## How long a render may take

A long film takes far longer than a short one: the worker's time goes into animating photos and
encoding, and both grow with the cut.

On the card, a clip stays in GPU memory from decode to encode: scaling, turning a sideways phone
clip upright, the blurred fill behind a portrait clip, HDR and SDR conversions, photo moves, title
cards and the encode all run there. Each GPU step is checked once against the CPU result and falls
back to the CPU when it doesn't match or isn't available. Crossfades and captions stay on the
worker's CPU, so its CPU limit still sets the pace. Give the worker 8 CPUs, or at least 6: a
4-CPU limit throttles long films. The worker sizes its FFmpeg, OpenCV, OpenMP and BLAS thread
pools from that limit. The standalone worker manifest and the sidecar component request 2 CPUs
and set an 8-CPU limit.

The worker picks its encoder the way the app does: NVENC, then Quick Sync, then VA-API, the first
that encodes a test frame. To pin one, set `IMMICH_MEMORIES_RENDER_WORKER_HARDWARE_BACKEND` to
`nvidia`, `qsv` or `vaapi` (`none` encodes in software). A pinned backend the host can't use falls
back to the next one that encodes, as in the app: `/health` stays ready, names the backend in use
and gives the pin in `reason`, and the app's `preflight` shows that as a warning. An Intel
or AMD worker needs `/dev/dri` and its render group, as in [Hardware
encoding](../run/hardware.md#intel-quick-sync-and-amd-vaapi); the shipped Compose file and manifest
ask for an NVIDIA device, so swap that block.

HDR and SDR conversions on the card need Vulkan, which the NVIDIA runtime only mounts with the
`graphics` driver capability. The shipped Compose file and manifests ask for it; without it those
conversions run on the CPU. [Measure your setup](./measured.md#gpu-render-path) has the before
and after numbers.

Both sides size their deadline from the film itself: 60 seconds per clip plus 10 seconds per
second of film, capped at 12 hours. An effect counts as five clips, and each extra picture as one. The app's `render.timeout_seconds` and the worker's
`IMMICH_MEMORIES_RENDER_WORKER_JOB_TIMEOUT_SECONDS` (both 3,600 seconds by default) are the least
any film gets, so a short film keeps the hour and a 155-clip, ten-minute film gets about four and
a quarter hours. Raise either setting only when your worker is slower than that or its queue is long:
the app's wait includes the queue and the download.

A render that stops moving fails sooner: when a running job reports no progress for 20 minutes,
the app stops waiting and says so. An app timeout does not cancel an active worker job.

Active rendering keeps ownership of its scratch workspace after a deadline. A stuck native
renderer can still require a worker restart. Increasing the deadline does not stop that job.

The app names every place in the film (captions, location cards, the stops on a trip's opening map)
and sends those names with the cut, so a film shows the same places whichever machine renders it.
The worker draws the names it gets and never geocodes: `network.geocoding` and
`network.geocoding_url` are app [network settings](../run/privacy.md). The worker does follow the
app's `network.map_tiles` switch and fetches the tiles itself. Its log and traces leave place names
out. In privacy mode the names and stops it gets are the invented ones.

## Effects

With [`effects.level`](../reference/config-reference.md#effects) set, a worker draws the same [effects](../get-started/choose-your-setup.md#effects-by-machine)
as the app: groups of pictures, drawn joins, speed ramps and route maps, in standard
films and in HDR. The app asks the worker which ones it draws, and whether a graphics chip draws
them, and plans the film for that. It then sends the finished plan with the cut, so the worker chooses
nothing itself. What comes back has to be the planned film, shot by shot, or the job fails.

With `auto`, the app keeps the [estimated extra time](measured.md#effect-times) for effects
together under 20% of the time to generate the same film with effects off. Route maps count
separately. The worker reports which effects it can draw and whether it has a GPU, but no
CPU or memory limit. The app uses the two-core NAS times for both estimates and leaves its
own CPU and memory limits out of the decision. The worker checks its own memory before drawing.
A tilted map needs a working GPU and at least 4 GB of memory when the limit is known.

- An effect the worker can't draw is left out alone: its shots play plainly, and the run log says why.
- A worker from before effects renders the film without them. The log says it once: `The render worker
  is older than the app and draws no effects`.
- A worker that doesn't answer while the film is planned gets effects a plain processor can draw.

A [route map](../make/track-files.md#the-route-in-a-film) needs the way you took, so the app sends
the worker that line: real positions with their times, from the first one recorded to the last, which can be
your own door. Only the days a map in the film shows are sent, without the name of the
track file. The worker holds the line in memory for that film, writes it neither to disk nor to its log,
and drops it when the job ends, also when it fails. A film in privacy mode has no route map, and
no line is sent. The worker fetches the ground of the map itself, from the
[same hosts](../run/reference/privacy-egress.md) as the app.

## Check it

In Docker, prefix `immich-memories` commands with `docker compose exec immich-memories`
from the app's installation folder.

```bash
immich-memories preflight -v
curl -H "Authorization: Bearer ${RENDER_WORKER_TOKEN}" http://192.168.1.50:8093/health
```

It reports the worker's reachability, version, encoder backend, title kernels and encoders. The
worker's own `/health` says `accelerated: true` only when the title kernels run on a GPU (CUDA,
Vulkan or Metal) and a hardware encoder opened; false on an NVIDIA box usually means
`NVIDIA_DRIVER_CAPABILITIES` lacks `video`
([NVIDIA prerequisites](../run/hardware.md#nvidia)).

The worker logs each job to its own stderr, so `kubectl logs` or `docker compose logs` shows it.
`IMMICH_MEMORIES_LOG_LEVEL` sets the level, `INFO` by default. Two lines are worth looking for after
a film comes back short or slow: `Frame underrun`, a clip that ran out before its slot ended and was
held on its last frame (FFmpeg's own error follows it), and `Photo move on the CPU`, a still the
card could not take. A clip that gives no frame at all isn't held. A Live Photo's motion is
replaced by the photo itself for the same seconds (`plays as its still`); any other clip leaves the
film (`it leaves the film`, with FFmpeg's error), as does a Live Photo whose still fails too. On a
render worker a clip leaving changes the cut, which fails the job; with `fallback_to_local: true`
the same cut renders locally instead. A film that comes back shorter than planned, or up to 3% longer, is kept and logged; longer than that, it fails. A worker busy with another film makes captioning
wait, up to 25 minutes, instead of failing the pictures.

## What to expect

- A worker failure fails the run. `fallback_to_local: true` renders the same cut on the NAS instead
  and says so.
- A worker on `auto` that can't open a hardware encoder still renders, in software, and reports it on `/health` and in the
  job record. A dropped clip is a failed job, never a different film.
- The worker downloads from Immich itself, and [waits for an Immich that restarts](../make/automate.md#when-immich-restarts-during-a-film)
  like the app does.
- Worker output is H.264 or H.265 MP4. MOV and ProRes require `fallback_to_local: true`
  to render on the app host; with the example's `false`, those requests fail.
- When the film the NAS downloads matches the worker's digest, the NAS keeps the worker's decode
  check instead of decoding the film again, unless music was mixed in.

Use [Measure your setup](./measured.md) to compare a local render and a worker using the same cut.
