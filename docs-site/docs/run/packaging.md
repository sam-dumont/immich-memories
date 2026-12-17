---
title: Packaging Immich Memories
description: The contract an app-store package or template must keep, for Umbrel, CasaOS, Unraid, TrueNAS, Coolify and the rest.
---

# Packaging Immich Memories

This page is for people who ship the app in an app store or a template (Umbrel, CasaOS, Unraid,
TrueNAS catalogs, Coolify and so on). It lists what a package has to get right so users keep
their settings, their films and their saved Immich connection across restarts and upgrades.
Everything here comes from the published image and the [Compose file](./docker.md); when the two
disagree with this page, the image wins and the page has a bug.

## The image

| | |
|---|---|
| Image | `ghcr.io/sam-dumont/immich-memories:<version>` |
| Pin | by digest: `ghcr.io/sam-dumont/immich-memories:VERSION@sha256:...` |
| Architectures | `linux/amd64` and `linux/arm64`, one multi-arch tag |
| Tier | Basic: CPU only, up to 1080p, no extra services |
| User | UID 1000, GID 1000 (`immich`), `HOME=/home/immich` |
| Port | 8080 inside the container, plain HTTP |
| Command | `immich-memories ui --host 0.0.0.0` (the default, leave it) |
| Healthcheck | built in: `GET /health/live`, 2 minute start period |

Read the digest of a tag with `docker buildx imagetools inspect ghcr.io/sam-dumont/immich-memories:VERSION`.
Replace `VERSION` with a release tag, such as `1.2.0`: version tags have no `v` prefix.

## Volumes

Two paths hold everything worth keeping. Both must be writable by UID 1000; on a bind mount,
`chown -R 1000:1000` the host folder before the first start.

| Container path | What's in it |
|---|---|
| `/home/immich/.immich-memories` | The store (`store.db`), `config.yaml`, the session signing key, downloaded models, caches and store backups |
| `/app/output` | Finished films and their run folders |

The image sets `IMMICH_MEMORIES_OUTPUT__DIRECTORY=/app/output`, and environment variables win over
`config.yaml`. Mount films at `/app/output` or they land in the container's writable layer and
vanish on the next recreate.

The image also points the detector cache at
`/home/immich/.immich-memories/models/huggingface`, so detector downloads land on the state
volume without you setting anything. Don't override `HOME`: every default path hangs off it.

## Minimal Compose example

```yaml
services:
  immich-memories:
    image: ghcr.io/sam-dumont/immich-memories:VERSION@sha256:REPLACE_WITH_DIGEST
    restart: unless-stopped
    ports:
      - "127.0.0.1:22830:8080"
    volumes:
      - immich-memories-data:/home/immich/.immich-memories
      - ./output:/app/output
    environment:
      TZ: Etc/UTC
      IMMICH_MEMORIES_DEPLOYMENT_TIER: basic
      IMMICH_MEMORIES_SECRET_KEY: ${IMMICH_MEMORIES_SECRET_KEY}
      IMMICH_MEMORIES_AUTH_USERNAME: ${IMMICH_MEMORIES_AUTH_USERNAME}
      IMMICH_MEMORIES_AUTH_PASSWORD: ${IMMICH_MEMORIES_AUTH_PASSWORD}
      # Only when every visitor arrives over HTTPS:
      # IMMICH_MEMORIES_SERVER__SECURE_COOKIES: "true"
    deploy:
      resources:
        limits:
          memory: 4G
volumes:
  immich-memories-data: {}
```

No `healthcheck:` block: the image's own one already probes `/health/live` and waits 2 minutes.
No `IMMICH_URL` or `IMMICH_API_KEY` either (see below).

## Environment

| Variable | What to do with it |
|---|---|
| `IMMICH_MEMORIES_SECRET_KEY` | Generate one per install (`openssl rand -base64 32`) and keep it for the life of the install, upgrades included |
| `IMMICH_MEMORIES_AUTH_USERNAME`, `IMMICH_MEMORIES_AUTH_PASSWORD` | The sign-in. Set both or neither; a password under 12 characters makes startup warn |
| `IMMICH_MEMORIES_SERVER__SECURE_COOKIES` | `"true"` when the store serves the app over HTTPS, and only then |
| `TZ` | An IANA name such as `Europe/Berlin` or `America/New_York`. The daily timer and log times use it |
| `IMMICH_MEMORIES_DEPLOYMENT_TIER` | `basic` |
| `IMMICH_URL`, `IMMICH_API_KEY` | Leave unset (see below) |

### The secret key

`IMMICH_MEMORIES_SECRET_KEY` encrypts the Immich API key and any other credential a user saves in
Settings. Without it, Settings refuses to save credentials at all. Change or lose it and the app
can no longer decrypt what's saved: Settings says so, and the user has to type the Immich key
again.

Keep it apart from the sign-in password. A package that derives both from one value breaks the
saved connection the day the user changes their password. Store it the way your platform stores
other app secrets, next to the volume, and include it in your backups.

The session signing key is a different secret. Leave `IMMICH_MEMORIES_STORAGE_SECRET` unset and
the app generates one on the state volume on first start, so sign-ins survive a restart. If you
set it, it needs 32 random characters or more or the app refuses to start.

### Sign-in

With neither auth variable set, the first start generates a password and prints it once in the
container log ([where it lives](./authentication.mdx#the-generated-password)). App stores usually
have a better place to show a password, so set both variables from your own generated value.
Don't turn sign-in off: the app holds a key to the user's photo library.

### Behind your HTTPS proxy

Set `IMMICH_MEMORIES_SERVER__SECURE_COOKIES=true` when every visitor reaches the app over HTTPS.
Leave it off when some reach the plain HTTP port directly: a browser won't send a Secure cookie
over HTTP, so those visitors can't stay signed in. [Network and security](./network-security.md#https-reverse-proxy)
covers the trusted proxy and public URL settings.

### The Immich connection

Leave `IMMICH_URL` and `IMMICH_API_KEY` out. Users then enter the server and key in
**Settings > Immich Connection**, and the key is saved encrypted. A value set in the environment
wins over Settings and greys out the field, so a user who later rotates the key would have to edit
your template instead of the app.

Set them only when your store wires Immich itself, for example an Immich app in the same store
with a known address and a key the store manages.

### The Immich key

Point users at the [ten read permissions](./docker.md#the-api-key). That set makes films.
Uploading finished films back into Immich needs the extra upload permissions listed on the same
page, and only on the account that receives them. Don't tell users to pick **All**: that key can
change or delete the whole library, and preflight warns about it.

## Healthcheck

The image probes `GET /health/live` every 30 seconds and waits 2 minutes before counting failures:
a first boot migrates the store before the web server answers, and that takes a while on a small
ARM box or a NAS. If your platform writes its own healthcheck, probe the same endpoint and keep a
start period of at least 2 minutes. `/health/ready` checks the Immich connection too, so it reports
`degraded` until the user has entered a key; use it for monitoring, not for the container's health.
Both answer without a session ([details](./maintenance/health-logs-cache.md#health-endpoints)).

## Backups

Everything under `/home/immich/.immich-memories` is worth keeping except these cache folders,
which the app rebuilds by itself:

| Folder | What it is |
|---|---|
| `cache/scratch` | Temporary working files |
| `cache/thumbnails` | Previews, up to 30 GB by default |
| `cache/video-cache` | Downloaded clips, up to 10 GB |
| `cache/prepared-sources` | Cut segments a later render reuses, up to 10 GB |

`models/` can be fetched again with internet access. Exclude it too unless the install is
offline.

A live file-level copy can catch `store.db` mid-write and give you a backup that won't open.
Either stop the app before the copy, or run `immich-memories store backup` first and back up the
`backups/` folder it writes:

```bash
docker exec <container> immich-memories store backup
```

That runs safely while the app is up. [Storage and backups](./maintenance/storage-backups.md) has
the restore steps.

## Music

Films use the bundled tracks built into the image. To offer the user's own music, mount a folder
read-only at `/home/immich/Music/Memories`: that's the default `audio.local_music_dir`, so no
setting is needed.

```yaml
    volumes:
      - /path/to/music:/home/immich/Music/Memories:ro
```

One subfolder per mood (`calm`, `happy`, `tender`, `nostalgic`, `energetic` and so on). A mood the
folder lacks plays the bundled tracks. [Your own music folder](../make/titles-maps-music.md#your-own-music-folder)
lists every mood name.

## Models

The first film needs the model files. The user presses **Download models** on the Memory page, or
you run:

```bash
docker exec <container> immich-memories models fetch
```

That needs outbound HTTPS once (GitHub, plus Hugging Face for the optional detectors). The files
land under `models/` on the state volume and survive upgrades. For a store with no internet
access, fetch on a connected machine and copy the model folder over:
[Fetch once, then keep traffic local](./offline.md).

## Sizing

Put these in your store listing, on top of what Immich itself needs:

- 2 CPU cores, x86-64 or ARM64;
- 4 GiB of RAM for the app;
- about 25 GB plus 0.35 GB per 1,000 pictures and videos for the state volume, plus the image and
  the finished films.

[Requirements](./requirements.md#hardware) explains where the disk goes.

## Testing a package

To check a package end to end on a real Immich, seed our demo library into an empty one with
[the seeding script](../contribute/demo-assets.md#seeding-the-demo-into-a-real-immich): it gives
every picture its capture date, place and camera, so a film made with default settings finds the
demo's road trip and names its places.

## Support

Bugs in the app belong in [our tracker](https://github.com/sam-dumont/immich-memories/issues);
bugs in your package belong in yours. Link ours next to yours in the listing, and forward app bugs
when they reach you.

When you publish, open an issue with the store, the release and the hardware you tested on. We
list packages in the [deployment matrix](./tested-deployments.md) with the status their evidence
supports, and say there who maintains them.
