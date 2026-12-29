---
title: The user survey
---

# The user survey

Immich Memories has no telemetry, so there is no other way to learn how people use it. The
survey is a short, anonymous form, asked once per version and easy to refuse for good.

## What it asks

- Your version, and whether you use the web UI, the command line or both.
- Whether you use the scheduler, or didn't know it existed.
- Which kinds of films you make: period, people, trips, albums, special days.
- Your rough setup, in ranges: install tier (Basic, GPU or Full), whether films get generated
  music, CPU cores, the type of acceleration (Apple, NVIDIA, Intel, AMD, something else or none),
  RAM, and how it runs (Docker, macOS, Linux or Windows). No GPU models, no video memory, no exact
  numbers, no operating system versions. The app reads the acceleration from the hardware
  detection it already runs for rendering, on your machine.
- Four free-text questions, all optional: what you like most, what you miss most, what got in
  your way, anything else.

## What is sent, and when

The app makes no network call for the survey. The link and the survey's ID ship in the release.
The setup ranges are worked out on your machine when the link is built.

Nothing leaves until you open the link and press **Send**. The form shows exactly what will be
sent before you do, and every step has a way out that sends nothing. Opening the link loads the
page from the survey server, with your version, interface and setup ranges in its address; the
server does not log them.

The server keeps your answers, the day you sent them (not the time) and nothing else: no IP
address, no headers, no cookies, no name, no email. Its access log is off. A proof-of-work
challenge, a honeypot field and an in-memory rate limit keep bots out, and none of them
identifies you. The rate limit does hold a salted hash of your address and of its wider network
blocks in the server's memory, for 10 to 15 minutes after your last request, and never writes it
down. A daily quota per network block (your /24 or /48) keeps a count of stored answers under a
salted hash of that block, also in memory only, until midnight UTC.
The server also counts refusals by reason (a bad proof, a full day, a rate limit) for the
operator's monitoring: a few totals, with no address, hash, time or answer in them.

## When it asks

- **Command line:** once per version, at the start of a command, and only in an interactive
  terminal. Never for `ui`, `survey`, `--help`, `--version`, `--json` or `--quiet`, scheduler
  and automation runs, or CI.
- **Web UI:** a banner on the main page you can dismiss.

You choose **take it**, **later** (it asks again after the next update) or **never ask again**.

## Turning it off

Any one of these is enough:

- `DO_NOT_TRACK=1` in the environment.
- `IMMICH_MEMORIES_NO_SURVEY=1` in the environment.
- `immich-memories survey --never`.
- **Don't ask me again** on the banner.

`immich-memories survey --status` says what this install did with the invitation:

```console
$ immich-memories survey --never
Done. It won't ask again.
$ immich-memories survey --status
You chose never: it will never ask again.
```

`immich-memories survey` prints the link without opening it.
