---
title: Try the beta
---

# Try the beta

The next version comes out as a beta first, for people who want to try it and say what they think. You can
switch your install to it and back whenever you like. Your films, runs, marks, settings, accounts and people
stay where they are, and what you make in one version is there in the other.

## Start

In the `.env` beside your `docker-compose.yml`, set:

```bash
IMMICH_MEMORIES_VERSION=beta
```

Then:

```bash
docker compose pull && docker compose up -d
```

That one line in `.env` also switches the inference image, if you run it. A GPU worker on another machine has
an `.env` of its own: set the same version there. On 1.2, the app only works with a worker of its own version.

## Update

```bash
docker compose pull && docker compose up -d
```

`beta` is always the newest version there is: a candidate such as `1.3.0-rc.2`, then 1.3.0 itself once it is
out. A fix for the normal version never moves it back.

To hear about a new one, turn on **Check for updates daily** under **Settings**. It is off at first, because it
[asks GitHub](./reference/privacy-egress.md#update-check). The next candidate then shows up as a banner.

## Go back

Set the normal version again in `.env`, **1.2.1 or later**:

```bash
IMMICH_MEMORIES_VERSION=1.2.1
```

```bash
docker compose pull && docker compose up -d
```

There is nothing to restore. The older version leaves alone what it doesn't know, so it is there again when you
return to the beta:

- A setting only the beta has is ignored, with a warning that names it. Its value is kept.
- A film made in the beta plays and downloads as usual. Rendering its cut again gives the film without
  [effects](../better/gpu-render.md#effects). If the cut needs something the older version can't do, the app says so for that film.

1.2.0 is the exception. It came out before this was possible, so it refuses the store with `was
upgraded by a newer version` and changes nothing. Set 1.2.1 and it opens.

## Kubernetes, Terraform, uv and pip

These name an exact version, so take the newest candidate from the
[releases page](https://github.com/sam-dumont/immich-memories/releases).

- **Kubernetes:** set `newTag` to `X.Y.Z-rc.N` for the app, and for the inference overlay if you use it
  (`X.Y.Z-rc.N-cuda` for CUDA), then apply. Don't use `beta` here: Kubernetes keeps an image it already has under that name.
- **Terraform:** set the same version in `image_tag`, then apply.
- **uv or pip:** use the [install command for your platform](./maintenance/upgrading.md#uv--pip) with
  `==X.Y.ZrcN`. Python writes `1.3.0-rc.1` as `1.3.0rc1`.

Going back is the same step with 1.2.1 or later.

## What to try

Effects are off by default. Pick a film you know and make it again for the same dates. Even with
effects off, the beta can pick different pictures and HDR photos can look brighter in a standard
film. The [upgrade notes](./maintenance/upgrading.md) cover the changes.

Now turn on effects under **Settings** and make the same film again.

We picked the first rules for effects by watching films from one library. Tell us what went wrong
in yours. Give us the shot number and a bit of context, such as whether you mostly take photos
or videos and whether you name people in Immich. Keep the pictures private.

Say the fourth shot cuts off just before the jump. In **Runs**, open the film and expand
**What did you think of the film?** Enter `4` under **Shot number or time**, choose **What** and
**Why**, then click **Add mark** and **Copy text**.

From the command line, find the film with the first command and use its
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
