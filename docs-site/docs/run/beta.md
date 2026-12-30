---
title: Try the beta
---

# Try the beta

The next version comes out as a beta first, for people who want to try it and say what they think. On the
[releases page](https://github.com/sam-dumont/immich-memories/releases) it is a pre-release with a name
such as `1.3.0-rc.1`. The normal version stays the one in every install guide, and it is never replaced by
a beta unless you do that yourself.

Run the beta **beside** your normal install, on a copy of its data. You keep making your films as before,
you can compare the same film in both, and to stop you only stop the beta.

## With Docker Compose

You need room for a second copy of the app's data, and Docker Compose 2.24.4 or later.

1. Make a folder next to your normal one, with the beta's files and your own `.env`:

   ```bash
   mkdir -p immich-memories-beta/output && cd immich-memories-beta
   VERSION=X.Y.Z-rc.N   # from the releases page
   curl -fLO "https://github.com/sam-dumont/immich-memories/releases/download/v${VERSION}/docker-compose.yml"
   cp ../immich-memories/.env .env
   sudo chown 1000:1000 output
   ```

   In the copied `.env`, set `IMMICH_MEMORIES_VERSION` to the same version. Keep the rest, the
   `IMMICH_MEMORIES_SECRET_KEY` above all if you set one: saved keys can't be read without it.

2. Create `docker-compose.override.yml` in that folder. It gives the beta a name and a port of its own, and
   turns off uploads and daily films. Otherwise you would get every automatic film twice in Immich.

   ```yaml
   services:
     immich-memories:
       container_name: immich-memories-beta
       ports: !override
         - ${UI_BIND_ADDRESS:-127.0.0.1}:22831:8080
       environment:
         IMMICH_MEMORIES_UPLOAD__ENABLED: "false"
         IMMICH_MEMORIES_AUTOMATION__ENABLED: "false"
         # IMMICH_MEMORIES_EFFECTS__ENABLED: "true"
   ```

   If your normal install has changes in its own Compose file, such as a GPU or an Immich network, make them here too.

3. Copy the data while the normal app is stopped for a moment. The volumes are named after the two folders;
   `docker volume ls` shows yours.

   ```bash
   docker compose create
   (cd ../immich-memories && docker compose stop immich-memories)
   docker run --rm \
     -v immich-memories_immich-memories-config:/from:ro \
     -v immich-memories-beta_immich-memories-config:/to \
     alpine cp -a /from/. /to/
   (cd ../immich-memories && docker compose start immich-memories)
   docker compose up -d
   ```

The beta is now at port 22831, with your settings and films so far. What you do in one doesn't show up in the other. A browser
keeps one sign-in per address, so open one of the two in a private window.

A store on PostgreSQL isn't in that volume. Give the beta a copy in a schema of its own first, with the
normal app:

```bash
docker compose exec immich-memories immich-memories store copy \
  --to 'postgresql+psycopg://USER:PASSWORD@HOST:5432/DATABASE' --schema immich_memories_beta
```

Then add `IMMICH_MEMORIES_DATABASE_SCHEMA: immich_memories_beta` to the beta's `environment:` block.

## What to try

Everything new that changes how a film looks is off at first, so begin with a film you already have and compare
the pictures. Then turn on the effects under **Settings**, or with the commented line above, and make it again.
The [upgrade notes](./maintenance/upgrading.md) list what is different.

Say the fourth shot cuts off just before the jump. In **Runs**, open the film and expand
**What did you think of the film?** Enter `4` under **Shot number or time**, choose **What** and
**Why**, then click **Add mark** and **Copy text**.

From the command line in the beta's folder, find the film with the first command and use its
`RUN_ID` in both commands below it. Copy only the output of the last one.

```bash
docker compose exec immich-memories immich-memories runs list
docker compose exec immich-memories immich-memories feedback RUN_ID --at 4 --because badly-cut
docker compose exec immich-memories immich-memories report RUN_ID --feedback
```

The beta keeps your marks with the run. Nothing is sent. Your notes stay out of the text unless
you tick **Include my notes** or add `--include-notes` to `report`.

Paste the text into [Beta feedback](https://github.com/sam-dumont/immich-memories/issues/new?template=beta_feedback.yml).
Read it before you post it. The issue is public, so leave out family photos.

For the next beta, change the version in `.env` and run `docker compose pull && docker compose up -d`. To hear about
it, turn on the daily [update check](./maintenance/upgrading.md#finding-out-a-release-is-out) in the beta.

## Stopping

```bash
docker compose down --volumes
```

Run it in the beta's folder: it removes the beta and its copy of the data. Films you made stay in its `output`.

## If you upgraded your normal install instead

You can go back. The app keeps a copy of its store from before the first beta:
[Rollback](./maintenance/upgrading.md#rollback).
