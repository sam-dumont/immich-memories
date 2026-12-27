---
title: "Track files"
---

# Track files

A watch, a bike computer or a phone app records where you went. The app keeps those recordings as
GPX, TCX or FIT files, in a folder on its own data volume, and also reads the folders you
[point it to](#use-a-folder-you-already-have). It reads each file once and lists its start, sport,
distance and duration.

Every film looks for its own recordings by itself: you never pick a file.
[What a film does with them](#what-a-film-does-with-them) says how, and what it writes down. The
picture doesn't change: maps are drawn from the places of your pictures, see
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
copies a whole folder. The web app [finds new files by itself](#when-new-files-are-found).

## Use a folder you already have

A folder that a watch, a sync tool or a NAS fills can be read where it is. Name it in **Settings >
Track files > Another folder on the server**, in `config.yaml`, or in the environment:

```yaml
tracks:
  folders: ["/tracks"]
  scan_minutes: 10
```

```bash
IMMICH_MEMORIES_TRACKS__FOLDERS='["/tracks"]'
```

You can name as many as you like, and folders inside them count too. The app only reads them: it
never writes, renames or deletes anything there, so mount them read-only. **Delete** only exists
for files in the app's own folder.

| Install | How the app gets to it |
|---|---|
| Python | Any path the app's user can read, such as `~/activities` |
| Docker | A volume line: `- /path/on/the/host:/tracks:ro`, then `/tracks` as the folder |
| Kubernetes | A volume and a `readOnly: true` mount in the Deployment, then the mount path as the folder |

The [Docker](../run/docker.md#track-files) and [Kubernetes](../run/kubernetes.md#track-files) pages
have the lines to copy. Every process that makes films needs the same mount and setting: the web
app, a CronJob, a container you run by hand.

The path has to be complete. The app refuses its own data folder, the whole disk, and a folder
inside another one of the list. The folder itself may be a link; links inside it are not followed.

A recording that is in two folders counts once.

### When a folder is not there

A share that isn't mounted, or that suddenly is empty, doesn't stop a film. The app remembers what
it read from there and doesn't use it until the folder is back, without reading the files again.
**Settings > Track files** says what is wrong with each folder and how many files wait for it.

An empty mount and a folder you emptied look the same, so an emptied folder also counts as gone. If you
meant it, take the folder out of the list: then the app forgets its files. A single file you delete
from a folder that is there is forgotten at the next look.

## When new files are found

The web app looks at all folders when it starts and every 10 minutes after that, `tracks.scan_minutes`.
It compares names, sizes and times, and opens only new or changed files. On a local disk a look at
30,000 files that didn't change takes well under a second. On a slow network share it can take a
minute or more. Each look can wake a sleeping disk: set a longer time, or 0 to turn the timer off.

**Look for new files now** starts a look right away, and so does a change to the list of folders.
Reading takes about 0.2 seconds a file on a recent laptop, once. It runs in the background at a low
priority, the page counts along, and it goes on where it was after a restart. A file is read once its
size and time stayed the same for 5 seconds, so a copy that is still running is left alone.

A film also looks first, for 10 seconds at most, and uses what has been read by then. Its summary line
says how many files are still waiting.

Without the web app, run [`immich-memories tracks scan`](./cli/tracks.md#scan-the-folders) after adding
many files, or put it on a schedule.

## What is accepted

The content decides the format, whatever the file is called. A file is refused, or listed with its
reason when you copied it by hand, when it is:

- not a GPX, TCX or FIT file. Files packed one by one, such as `ride.fit.gz`, are fine;
- larger than 25 MB, packed or unpacked, or longer than 250,000 points;
- damaged or incomplete;
- without positions, like most indoor sessions, or without times, like a route planned on a map;
- an indoor or virtual ride. Some of them carry positions, in places nobody rode through.

A recording that ran for more than a day without a pause counts as one outing a day, cut at night.

The app reads up to 100,000 files, all folders together. Past that, the page and the log say how
many it leaves out. One bad file never stops the others. Adding the same files a
second time adds nothing, so after an interruption you can start over with all of them.

The same activity often exists twice, as the FIT file of the watch and the GPX export of a website.
An upload of an activity the app already has isn't stored again. Two copies you put in the folders
both stay there; the list marks the one it doesn't use.

## What a film does with them

Before a film is rendered, the app matches its period against the folders. A recording belongs to
the film when at least one of its pictures was taken where the recording was at that moment. In a
trip, a recording near the trip's places counts too. When a camera was on the wrong time zone, the
places of its pictures give the difference.

A break doesn't split an outing: recordings of the same sport count as one when the next starts
within 2 hours and 500 metres of where the last one stopped. An outing over midnight belongs to both
days.

Then the app decides what the recordings are to this film:

| The film | What is kept |
|---|---|
| A journey: a hike or a ride from place to place, on at least 3 days that follow each other (2 when that is the whole trip) | Every day of the journey |
| A stay of up to 3 days around an event, such as a race | The event |
| Any other trip | At most one outing per 4 days, and 3 in all: events, then the longest and most photographed ones |
| A day, a month, a year | An event, or an outing that was exceptionally long for you: at most one in a month, three in a year, at least 60 days apart |

None is a normal answer. A commute, a loop you do every week, a stroll, a drive and a long walk
nobody photographed are left out. Two people who recorded the same outing count once.

"Long for you" compares an outing with all others of its sport in the folders. A file doesn't say
whose it is, so a household that shares the folders is measured together.

**An event needs evidence.** Many training runs measure exactly 10 km, so the distance only gives a
name to an event the pictures show: at least 10 captions about numbers, start or finish lines or
medals, or at least 10 pictures of the outing by somebody else's camera, 6 of them tied to the route
by time or place, with the film's person recognised. A camera is somebody else's when your library has pictures by it on fewer than 20 days.
The person is the one the film is about, or the library's owner as set on the People page.

Captions exist once the pictures were [prepared](./cli/prepare.md). Without them only the second way
is left, and it rests on the recognised face alone. When there is no way to know, the film's
summary line says so.

**Pictures are tied to the route** by a camera's own time or by their place on it. Official event
pictures often carry the time of an export, so those go by place. A picture with neither, such as
one received in a chat, stays off the route. It is in the film like any other.

The run prints one line, and its [report](./cli/report.md) has the same counts:

```text
Track files: 4 from this period, 1 matched to the film (left out: 2 few pictures on it, 1 short)
```

`tracks.private.json`, in the folder of the cut, remembers the files and minutes used and which
pictures belong where, those outside the film included. It has no positions. A route is kept from
start to finish, your front door included. For a film meant for people who shouldn't see that, use
privacy mode: it draws no route.

## Delete a file

**Delete** in the list asks for confirmation, then removes the file from the app's own folder. Nothing else
removes one: clearing caches, cleaning up runs and changing the store leave the folder alone.

If the page says that it can't open a folder, its files belong to another user of the
server: let the user the app runs as read them.

## Privacy

Tracks show where you live. The files stay on your server, exactly as you gave them, in a folder
only the app's user can open. The app reads times, positions, altitudes, the sport, the maker of
the device and its totals (distance, climb, time on the way). It skips heart rate, power and every other sensor, and the name you gave the activity.

The [store](../run/database.md) remembers what was read: file names and folders, times, totals, the
start, end, farthest point and extent of each recording, rounded to about 100 metres, and **the exact
route**, so that a film doesn't read your files again. A [store backup](../run/maintenance/storage-backups.md#track-files)
therefore contains your routes, front door included: keep it as private as the files. Deleting a
file removes all of this from the store.

To tell your cameras from somebody else's, the app asks your Immich server which days a camera was
used on. Nothing leaves your server.

Logs and [diagnostic reports](./cli/report.md) contain no file names and no positions. The page and
the `tracks` command do show file names; demo mode blurs them.

## Back up

`store backup` has the routes the app read, but not the files themselves, with SQLite or PostgreSQL.
[Copy the folder as well](../run/maintenance/storage-backups.md#track-files).
