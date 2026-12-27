---
title: "Track files"
---

# Track files

A watch, a bike computer or a phone app records where you went. The app keeps those recordings as
GPX, TCX or FIT files, in one folder on its own data volume. It reads each file once and lists its
start, sport, distance and duration.

Films don't use track files. Maps are drawn from the places of your pictures: see
[titles, maps and music](./titles-maps-music.md).

## Add files

There are three ways, and all of them end in the same folder:

- **Settings > Track files > Add track files** in the browser. Pick as many files as you like, a
  whole history included, or a zip file, or **Add a folder** with everything in it. The page counts
  along, then says how many were added, already there or skipped, and why. Keep the page open until
  it's done.
- Copy them into the `tracks` folder yourself. Subfolders are fine.
- `immich-memories tracks add` from a terminal, which also takes folders and zip files: see
  [the tracks command](./cli/tracks.md).

| Install | Folder |
|---|---|
| Python | `~/.immich-memories/tracks` |
| Docker | `/home/immich/.immich-memories/tracks`, on the config volume |
| Kubernetes | `/home/immich/.immich-memories/tracks`, on the `immich-memories-cache` claim |

With Docker, `docker compose cp ./my-rides/. immich-memories:/home/immich/.immich-memories/tracks/`
copies a whole folder. The page lists new files the next time you open it. A few years of
recordings take some minutes to read, about 0.2 seconds a file on a recent laptop, and that happens once.

## What is accepted

The content decides the format, whatever the file is called. A file is refused, or listed with its
reason when you copied it by hand, when it is:

- not a GPX, TCX or FIT file. Files packed one by one, such as `ride.fit.gz`, are fine;
- larger than 25 MB, packed or unpacked, or longer than 250,000 points;
- damaged or incomplete;
- without positions, like most indoor sessions, or without times, like a route planned on a map;
- an indoor or virtual ride. Some of them carry positions, in places nobody rode through.

A recording that ran for more than a day without a pause counts as one outing a day, cut at night.

The app reads up to 10,000 files. One bad file never stops the others. Adding the same files a
second time adds nothing, so after an interruption you can start over with all of them.

The same activity often exists twice, as the FIT file of the watch and the GPX export of a website.
An upload of an activity the app already has isn't stored again. Two copies you put in the folder
both stay there; the list marks the one it doesn't use.

## Delete a file

**Delete** in the list asks for confirmation, then removes the file from the folder. Nothing else
removes one: clearing caches, cleaning up runs and changing the store leave the folder alone.

If the page says that it can't open all of the folder, the files in it belong to another user of the
server: give them to the user the app runs as.

## Privacy

Tracks show where you live. The files stay on your server, exactly as you gave them, in a folder
only the app's user can open. The app reads times, positions, altitudes, the sport, the maker of
the device and its totals (distance, climb, time on the way). It skips heart rate, power and every other sensor, and the name you gave the activity.

Beside the files, `.index.json` remembers what was read: times, totals, and the start, end
and farthest point of each recording, rounded to about 100 metres. Deleting a track
removes its lines there too. You can delete the whole file; the app writes it again.

Logs and [diagnostic reports](./cli/report.md) contain no file names and no positions. The page and
the `tracks` command do show file names; demo mode blurs them.

## Back up

`store backup` covers the store, and track files aren't in it, with SQLite or PostgreSQL.
[Copy the folder as well](../run/maintenance/storage-backups.md#track-files).
