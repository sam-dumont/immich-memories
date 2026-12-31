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
outings it keeps are [shown on a map](#the-route-in-a-film), and a trip also shows its way
[on the maps it has anyway](#the-maps-of-a-trip).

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
within 2 hours and 500 metres of where the last one stopped. A photo taken during the break counts as
taken there. An outing over midnight belongs to both days.

Then the app decides what the recordings are to this film:

| The film | What is kept |
|---|---|
| A journey: a hike or a ride from place to place, on at least 3 days that follow each other (2 when that is the whole trip) | Every day of the journey |
| A stay of up to 3 days around an event, such as a race | The event |
| One day or one event | The outing that stood out most that day, whatever it was |
| Any other film: another trip, a month, a year | Every event, then the outing that stood out most in each third of the film, when it stood out enough |

Four things make an outing stand out, and each counts as much as the others: how long it was for you,
how much of the film's pictures are from it, how much of its day it took, and how new its route is. There
is no distance to reach and no list of sports: a long walk can stand out for one person where a long
ride is ordinary for another. So a commute, a loop you do every week and a long walk nobody
photographed are left out by themselves, and none is a normal answer. Two people who recorded the same
outing count once.

"Long for you" compares an outing with all others in the folders that went about as fast. A file doesn't
say whose it is, so a household that shares the folders is measured together.

**The kind of outing comes from the file**, whatever it is: a FIT file names the sport, a GPX or TCX
file has a word for it. The app sorts it with walks, runs, rides or downhill skiing, by how one moves:
a hand cycle, skates and a horse go with the rides, a snowboard with the skis. Everything else, such as a
boat, a motorcycle or a train, and a file that says nothing or can't be right, is told in a general way.

**An event needs evidence.** Many training runs measure exactly 10 km, so the distance proves nothing.
What counts is at least 10 captions about numbers, start or finish lines,
medals, a race or a festival, with the film's person in one of them or spread over half of the way, or at least 10 pictures of the outing by somebody else's camera, 6 of them tied to the route
by time or place, with the film's person recognised. A camera is somebody else's when it took pictures on fewer than one in fifty of your library's other days around the film, counted from the first day it shows up, so a new phone is yours from the start. Before there is a later day to go by, it is somebody else's only when one of your usual cameras was used beside it that day. A picture that names no camera counts for neither side.
The person is the one the film is about, or the library's owner as set on the People page.

Captions exist once the pictures were [prepared](./cli/prepare.md). Without them only the second way
is left, and it rests on the recognised face alone. When there is no way to know, the film's
summary line says so.

**Pictures are tied to the route** by a camera's own time or by their place on it. Official event
pictures often carry the time of an export, so those go by place. A picture with neither, such as
one received in a chat, stays off the route. It is in the film like any other.

The run prints one line, and its [report](./cli/report.md) has the same counts:

```text
Track files: 4 from this period, 1 matched to the film (left out: 2 few pictures on it, 1 ordinary outing)
```

`tracks.private.json`, in the folder of the cut, remembers the files and minutes used and which
pictures belong where, those outside the film included. The only positions in it are those of the
towns and villages on the way. A route is kept from start to finish, your front door included. For a
film meant for people who shouldn't see that, use privacy mode: it draws no route.

## The route in a film

An outing the film keeps, such as a race day or a long ride, shows its whole route between two of the
film's photos of it. The marker rides from the start of the day to its finish while the camera pulls back, and the whole
route stands still for a few seconds with the day's figures. Then the next photo opens from the place
on it where it was taken. The film keeps its photos and their order, and ends on the last one.

It doesn't matter what kind of film it is. What gets a map is what
[the table above](#what-a-film-does-with-them) keeps: the race itself in a film of that day, up to three outings that
stood out in a month or a year besides the events, the best outings of a holiday, every day of a journey. Each day has its own
map, with the way and the figures of that day. A commute or your usual ride never has one.

The route fills its side of the map, a short circuit too. Only one so small that the satellite picture would
blur stays smaller.

The map stands late in the outing, just before the first photo taken in the last 600 metres. Without
such a photo it stands before the outing's last one. It needs two shots of the outing that follow each
other in the film, both at a place the app is sure of, with no title card between them. An outing
without them has no map.

A map takes 13 seconds or a little more, and [maps in between](#the-surface-of-the-way), which only a film
about one event has, take 8.5 each. The film pays for them without dropping a photo or video:

- When the app chose the film's length, the film gets longer, by at most 16% with everything in it and
  never past ten minutes. A short film may run up to 3 seconds past that 16% when it is enough for one map.
- What is still missing comes from the photos on their own, each up to half a second shorter.
- With `--duration` or `--short-form` the film stays as long as you asked, so only the photos pay, and a short
  film often has no map.
- The maps are never more than a quarter of the film.
- When that isn't enough, there is a map less, or none. The event comes first, then the most unusual outing.
- The maps are placed before the [groups of pictures](./photos-and-live-photos.md#groups-of-pictures),
  which get the time that is left: a group can be shorter in a film with a map, or missing.

The map is an [effect](../reference/config-reference.md#effects), and effects are off by default. Without
[`network.map_tiles`](#the-ground-under-it) it is drawn on plain paper. A [render worker](../better/gpu-render.md#effects) draws it too: the app sends it the lines of those
days, for that film only. The tilted map is
heavy: at a lower `effects.level`, or with `auto` and no graphics chip, it is seen from straight above. In privacy mode there is
none.

### The maps of a trip

A trip film opens on a map and flies from place to place
([maps](./titles-maps-music.md#the-map-fly-over)). When you recorded the trip, those maps draw
the way you really took, as a line that grows while the camera travels:

- **The opening** shows everything that was recorded. On a journey from place to place the camera
  comes to rest on all of it, with the days, the distance and the climb of the whole trip. The climb is left out when
  one of the days doesn't have a sure one. On a holiday with a few outings it rests on the first place, as always.
- **A move** shows the way between the last photo of one place and the first of the next. It stays
  as it was when the recording isn't the move itself, such as a walk before you took the train.

Where nothing was recorded the line is open. The maps last as long as before, and a trip without a
recording looks the same as ever. The line needs effects and `network.map_tiles` on, and
`title_screens.animated_background`: still map views have no line. A film
in privacy mode has none. No new host is asked for anything: the line is drawn on your server, or on
your [render worker](../better/gpu-render.md#effects), which gets it for that film only.

### The figures on it

The line is drawn as the marker moves, and one figure goes with it. Once the whole route stands
still, the map says up to three: the distance, and the two that say the most about that outing.

| Outing | With the marker | At the end, besides the distance |
|---|---|---|
| Ride | speed | average speed, top speed, climb |
| Run | pace | pace per kilometre, time, climb |
| Walk or hike | height, or distance on flat ground | climb, highest point |
| Ski or snowboard | speed | top speed, descent |
| Anything else | distance | average speed, top speed |

What kind of outing it was comes from the file. If the file doesn't say, a slow one is a walk and any
other is told as "anything else".

The device's own totals go first. Without them the app measures the distance twice, in two ways, and
shows it in whole kilometres when they agree. A figure in doubt is left out, so a recording with
holes or without heights shows fewer of them: without a sure distance there is no speed either. A walk
never shows a time: a slow climb looks like a stop.

### The towns and villages on it

The map names the places the film's photos of that outing were taken in. Each name stands where the
town or village is, on the line or beside it, and comes up when the marker is closest. The app asks
your own Immich server for the spot, by name, while it makes the film, and keeps the answer with
it. Nothing else is asked.

A place has no name on the map when Immich doesn't know it or doesn't answer, when two places share
the name and the photos don't settle which one it is, when it lies outside the picture, or when
there is no room for it. A name never covers the line, another name or the figures.

### The ground under it

With `network.map_tiles` off, the route is drawn on plain paper: the same line, marker, names and
figures, without hills, woods or water. Nothing leaves your server. With it on, the app fetches the
parts of four public data sets that the camera sees:

| Host | What it has |
|---|---|
| `server.arcgisonline.com` (Esri World Imagery) | the satellite picture the paper takes its detail from |
| `s3.amazonaws.com` (Terrain Tiles) | heights |
| `esa-worldcover.s3.eu-central-1.amazonaws.com` | forest, fields, water, towns |
| `esa-worldcover-s2.s3.eu-central-1.amazonaws.com` | light and dark of the ground from satellite pictures |

The requests name whole map tiles, so they tell the area of the route and never a position. A long
ride can take more than 100 MB the first time. The tiles stay in the `route-ground` folder of the
app's cache, which holds 1 GB at most and drops the oldest first. The ground of all of a film's maps
is fetched before the first one is drawn, in a minute at most. Without the satellite picture the ground
is only softer. If anything else is missing, all of the film's route maps are drawn on plain paper,
and the log says so. After a host failed, it isn't asked again for an hour.

### The surface of the way

The map can mark the part of the route that was on an unusual surface, and tell how long it was:
"31 km of cobbles" beside the climb. Where much of it lies between two photos, a film about one event with time left
gets another map there. It goes along with the marker, stands still for two and a half seconds, and
tells only that: "13 km of cobbles". The same surface gets one such map in a film. OpenStreetMap knows the surface of many roads and paths. The
app reads it through a server that speaks Overpass, OpenStreetMap's query language, and that you
choose:

```yaml
network:
  map_tiles: true
  overpass_url: http://overpass.lan/api/interpreter
```

It is off until you name a server. The public ones are shared by everybody, and their
[usage policy](https://dev.overpass-api.de/overpass-doc/en/preface/commons.html) asks apps to run
their own. The wiki explains
[how to install one](https://wiki.openstreetmap.org/wiki/Overpass_API/Installation).

The app asks about the longest outing the film's pictures are from, and about each route it shows on a map:
once for the surface of its roads, and once more when the map is close enough to print the streets, parks and railways of a town. A request names the squares of a tenth of a degree the route passes,
about 11 km from south to north. The server also sees your internet address and the time. It never
gets the route, its times, your photos or names. The answers stay in the `route-ground` folder, so the
server isn't asked the same thing twice. If it fails or needs more than 30 seconds, the map goes
without, and the server isn't asked again for an hour. A route that passes more than 80 squares
isn't looked up. The log says so each time.

What is shown is what is rare and went on for a while: the rarer a surface is on the roads of the
world, the less time on it is needed. On a ride or a run only the time you move counts, not a stop.
Tarmac never counts. A few minutes of cobbles don't, an hour does, and gravel
takes a few hours. A stretch counts from 300 metres, when at least 85% of it lies on such a road.
The app has words for cobbles, gravel, earth, sand and grass. A word covers every kind of it that
OpenStreetMap knows, such as compacted, fine and round gravel. On any other surface it says nothing.
OpenStreetMap doesn't know the surface of every road, so the real length can be longer.

### Credits

A map names its sources at the bottom of the frame.

- Land cover and satellite pictures: © ESA WorldCover project 2021 / Contains modified Copernicus
  Sentinel data (2021) processed by ESA WorldCover consortium, under CC BY 4.0,
  [doi.org/10.5281/zenodo.7254221](https://doi.org/10.5281/zenodo.7254221).
- Heights: [Terrain Tiles](https://registry.opendata.aws/terrain-tiles/), made from ArcticDEM
  (DigitalGlobe, Inc., funded under National Science Foundation awards 1043681, 1559691 and
  1542736); © Commonwealth of Australia (Geoscience Australia) 2017; © offene Daten Österreichs,
  Digitales Geländemodell (DGM) Österreich; Canadian data under the Open Government Licence, Canada;
  EU-DEM, produced using Copernicus data and information funded by the European Union; ETOPO1, U.S.
  National Oceanic and Atmospheric Administration; INEGI, Continental relief, 2016; Land Information
  New Zealand, Crown copyright 2011; © Kartverket; © Environment Agency copyright and/or database
  right 2015; and 3DEP, GMTED2010 and SRTM, courtesy of the U.S. Geological Survey.
- The surface of roads, and the streets of a town: © OpenStreetMap contributors, under the
  [Open Database License](https://www.openstreetmap.org/copyright).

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

To tell your cameras from somebody else's, the app asks your Immich server for up to 1,000 pictures
before the film and 1,000 after it, and looks at the days and cameras on them. Nobody else gets your files or positions. With `network.map_tiles` on, a film that shows the map of a route
asks public hosts for [the map tiles of that area](#the-ground-under-it). If you name a server for
[the surface of the way](#the-surface-of-the-way), that one learns the area too.

Logs and [diagnostic reports](./cli/report.md) contain no file names and no positions. The page and
the `tracks` command do show file names; demo mode blurs them.

## Back up

`store backup` has the routes the app read, but not the files themselves, with SQLite or PostgreSQL.
[Copy the folder as well](../run/maintenance/storage-backups.md#track-files).
