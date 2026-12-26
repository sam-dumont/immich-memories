---
title: "Track files"
---

# Track files

A watch, a bike computer or a phone app records where you went. The app keeps those recordings as
GPX, TCX or FIT files, in one folder on its own data volume. It reads each file once and lists its
start, sport, distance and duration.

Every film looks for its own recordings by itself: you never pick a file.
[What a film does with them](#what-a-film-does-with-them) says how, and [the route on a
map](#the-route-on-a-map) what you see. The maps between the towns of a trip are something else and
need no files: see [titles, maps and music](./titles-maps-music.md#the-map-fly-over).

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

## What a film does with them

Before a film is rendered, the app matches its period against the folder. A recording belongs to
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

"Long for you" compares an outing with all others of its sport in the folder. A file doesn't say
whose it is, so a household that shares the folder is measured together.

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

## The route on a map

A route goes on a short map, in place of photos of the film that were taken on it. The route draws
itself from place to place. At each one a photo comes in beside it and stands still for at least 2
seconds, and at the end the whole route is there with all its photos.

The marker moves the way you did: slower uphill, faster downhill, always at the same fraction of
real time. Long stops are shortened. Where the next photo is close by, the marker waits for it.

- **A journey** is told day by day: "Day 3", its kilometres and metres climbed, the other days
  quietly around it. The first day, the last one and the most special ones in between get their map
  first. The last map ends on the whole journey.
- **An event** shows up to 5 pictures: its start, its way and its finish before a second picture of
  any of them, and the film's person before anybody else.
- **A holiday** gets one map, of the outing that stood out. A film of one outing gets the map of it.
- Photos stay in the film's order. Starred photos and videos stay shots of their own. A map can add
  pictures the film left out when they pass
  [the same checks as every picture](../how-it-chooses/overview.md).
- A day without a photo on its route gets no map. Neither does one the film has no time for: all
  its effects together make it at most 8% longer.

There are four looks, and the film picks among them, never the same twice in a row: from above,
tilted behind the marker, with the climbs under the map, or drawn on paper with contour lines. The
first three use satellite pictures, which are off until you allow
[`network.map_tiles`](./titles-maps-music.md#the-map-fly-over). Without them everything is drawn on
paper, and nothing about the route leaves your server.

The tilted map is for a machine with a graphics chip, or for `tier: gpu`. A film in 4K or HDR
made by processors alone gets its maps on paper.

Separate recordings are drawn as separate lines, never joined across a gap. A film in privacy mode
draws no route. `effects.enabled: false` turns the maps off with all other effects.

## Delete a file

**Delete** in the list asks for confirmation, then removes the file from the folder. Nothing else
removes one: clearing caches, cleaning up runs and changing the store leave the folder alone. A
route whose file is gone is on no later render, one of an older cut included.

If the page says that it can't open all of the folder, the files in it belong to another user of the
server: give them to the user the app runs as.

## Privacy

Tracks show where you live. The files stay on your server, exactly as you gave them, in a folder
only the app's user can open. The app reads times, positions, altitudes, the sport and the maker of
the device. It skips heart rate, power and every other sensor, and the name you gave the activity.

Beside the files, `.index.json` remembers what was read: times, distance, climb, and the start, end
and farthest point of each recording, rounded to about 100 metres. The hidden folder `.lines` holds
the routes themselves, so that a film doesn't read your files again. Deleting a track removes it
from both. You can delete the file and the folder; the app writes them again.

To tell your cameras from somebody else's, the app asks your Immich server which days a camera was
used on. Nothing leaves your server.

Logs and [diagnostic reports](./cli/report.md) contain no file names and no positions. The page and
the `tracks` command do show file names; demo mode blurs them.

## Back up

`store backup` covers the store, and track files aren't in it, with SQLite or PostgreSQL.
[Copy the folder as well](../run/maintenance/storage-backups.md#track-files).
