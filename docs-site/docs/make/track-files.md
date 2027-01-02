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

[Discover special days](./cli/discover-days.md) also reads these files. A hike that starts at
your front door can get a film of its own. It has to stand out by the same rule the map uses,
with a picture along the way and enough material during the outing for a 30-second film.
Recording the usual loop every morning won't fill your catalogue with it.

When you ask for a special day by date and no outing stands out, the app checks the outing
with the most pictures. It gets the film if more than half the day's pictures belong to it
and it's at least as long as half your recordings at a similar speed. It needs at least 3 km
on foot (running included) or 10 km any other way, even if it's your only recording.
A birthday keeps its party.

The ride film sticks to the ride. Outside the recording, a photo within 150 metres of the
route counts up to 2 hours before the start or after the finish. A race photographer can
export pictures late, so a camera the app knows is somebody else's gets 5 hours. Your dinner
at the hotel 4 hours later stays out, even if the ride ended at the door.

## Add files

You can [download from Garmin Connect or Intervals.icu](#download-recordings-for-a-film) or add the files yourself.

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

## Download recordings for a film

**Make a new cut to download recordings.** The app asks for activities that started on the
film's dates, saves the originals alongside your uploads and checks them against the pictures
in that cut. The folder timer, **Look for new files now** and `tracks scan` only read files
on disk. Rendering a saved cut uses the routes it already picked.

### Get a personal key

Use your own account on a private installation. One service is enough. If your Garmin rides
already reach Intervals.icu, try that key first. With both connected, the same ride counts once.

- **Garmin Connect**. Sign in to [Personal API Key](https://connect.garmin.com/app/settings/personalApiToken)
  in a browser. Choose **Create Key**, read and accept the terms, pick an expiry and press
  **Create**. Copy the key before pressing **Done**. [Garmin shows it once](https://developer.garmin.com/gc-developer-program/personal/personal-api/).
  Note the expiry date too. The app gets its own access token from the key.
  Garmin allows [personal, non-commercial use](https://developer.garmin.com/gc-developer-program/personal/personal-faq/).
- **Intervals.icu**. Open [Settings](https://intervals.icu/settings), scroll down to
  **Developer Settings** and generate an API key. You can leave the athlete ID out.
  [Activities from Strava are left out](https://forum.intervals.icu/t/api-access-to-intervals-icu/609/1).
  [Multi-user apps need OAuth or another approved sign-in](https://www.intervals.icu/api-terms/).
  Keep any attribution required by the original source when you share a film.

### Connect the account

In **Settings**, scroll past the list of track files to **Configuration**. Expand **Track files**,
paste the key in the field for that service and press **Save** there. For Garmin, fill in
**Garmin key expiry** (`tracks.garmin.expires_on`) as `YYYY-MM-DD` for a warning in the last week.
**Test Connection** at the top checks Immich only.

A greyed-out field tells you where its value comes from. Saving keys in the browser needs
[`IMMICH_MEMORIES_SECRET_KEY`](../run/config-file.md#secrets-in-the-database).
You can also put the key in the [environment](../run/environment-variables.md#the-pattern)
of the process that makes the cut, or refer to it in `config.yaml`. Keep only the services you use.

```yaml
tracks:
  garmin:
    api_key: "${MY_GARMIN_KEY}"
  intervals:
    api_key: "${MY_INTERVALS_KEY}"
```

With Docker Compose, put the keys in `.env` and [pass them to the container](../run/environment-variables.md#env-and-exampleenv).
For the example above, add the lines you need to the service's existing `environment:` block
and run `docker compose up -d`.

```yaml
      MY_GARMIN_KEY: ${MY_GARMIN_KEY}
      MY_INTERVALS_KEY: ${MY_INTERVALS_KEY}
```

### Check one outing

Pick an existing Immich album from one day with several pictures taken along a recorded
ride, run or walk. Under **Memory**, choose **Album**, pick it and press **Cut**.
In **Runs**, open that cut and press **Download report**. Unzip it and look for `tracks` in `report.json`.

Or replace the album name below and run the same check in a terminal.
`--no-render` makes the cut and stops before encoding. `--dry-run` skips the download.

```bash
immich-memories generate --from-album "Sunday ride" --include-photos --no-render --no-upload-to-immich
immich-memories report --json
immich-memories tracks list
```

Read [the report](./cli/report.md) of the **cut**. A separate render has its own run ID.
If you already rendered it, use `immich-memories report RUN_ID --json` with the cut's full ID.

1. **Did the service answer?** Look under `tracks.sync.garmin` or `tracks.sync.intervals`.
   `failed: ""` means the service finished without an error. `added: 1` means one new recording.
   `duplicates` counts downloads already on disk. A second cut can show zero for both because
   the app remembers which files it fetched. `skipped` counts files it couldn't read or use.
2. **Did the cut pick it?** `tracks.found` counts recordings in the period, `tracks.used` the
   ones it picked. If it found one and used none, look at `tracks.not_used`.
   A custom date range can give `ordinary_outing` even for a single day.
   To see the [map](#the-route-in-a-film), set [`effects.level`](../reference/config-reference.md#effects)
   to `auto` before making the cut and render it with privacy mode off. The map still needs
   two suitable shots and room in the film.

Each service gets about 10 seconds per cut. A failed download leaves the local files available.

| What you see | What to check |
|---|---|
| No entry for the service | Check the key on the server that made the cut. Make a new cut after saving it. |
| `authorization` | Check the key and, for Garmin, its expiry. Replace it if needed. |
| `rate_limit` or `busy` | Wait for the service to allow requests again or for the other cut to finish. |
| `timed_out` or `unavailable` | Try another cut later. It keeps what it already downloaded. For years of files, [use a folder](#use-a-folder-you-already-have). |
| No new files and no error | Check the activity's local start date, the [file list](./cli/tracks.md#list-them) and whether the recording has outdoor GPS points. |

### Disconnect

Remove the key from the environment or file. Revoke it at the service if nothing else uses it. A blank password
box in Settings keeps a saved key. To override a saved key, put `api_key: ""` under that
service in `config.yaml`. Disconnecting leaves the files in place. If you also want to
delete a recording, disconnect first or another cut covering the same day can fetch it again.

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
places of its pictures give the difference. A photo or video without a place counts as taken where the
recording was at that time, when Immich knows its time zone. When Immich doesn't, or when the file names a
camera that isn't your household's, it doesn't count.

A break doesn't split an outing: recordings of the same sport count as one when the next starts
within 2 hours and 500 metres of where the last one stopped. A photo taken during the break counts as
taken there. An outing over midnight belongs to both days.

If you record a 9 km warm-up and a 40 km race separately, a film of that event can show just
the 40 km on the map and use that distance to find the race. The app compares speed and distance
with the longest recording, then average power or heart rate when it has them. A slow climb where
you worked harder stays in. So do both halves of a hike at the same pace.

Then the app decides what the recordings are to this film:

| The film | What is kept |
|---|---|
| A journey: a hike or a ride from place to place, on at least 3 days that follow each other (2 when that is the whole trip) | Every day of the journey |
| A stay of up to 3 days around an event, such as a race | The event |
| A special day or an album covering one day or two consecutive days | The outing that stood out most, whatever it was |
| Any other film: another trip, a month, a year | Every event, then the outing that stood out most, when it stood out enough, and others that add something to it: three at most |

Four things make an outing stand out, and each counts as much as the others: how long it was for you,
how much of the film's pictures are from it, how much of its day it took, and how new its route is. There
is no distance to reach and no list of sports: a long walk can stand out for one person where a long
ride is ordinary for another. So a commute, a loop you do every week and a long walk nobody
photographed are left out by themselves, and none is a normal answer. Two people who recorded the same
outing count once.

For a second or third map the app looks first for a different kind of outing. A walk on the coast
counts as different from one in the mountains. Of several alike, a month or a year keeps the best
one. A holiday can keep more than one if each stands out on its own and there's room.
So a sporty holiday shows its hike, its ride and its run, and one where the bikes were for getting around
shows fewer or none. What comes second needn't fill its day, a run never
does, but it isn't among your shortest, nor done over and over.

"Long for you" compares an outing with all others in the folders that went about as fast, and its hours with all of them. A file doesn't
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

An outing the film keeps, such as a race day or a long ride, gets a map between photos.
When the map plays in one go, the marker rides from start to finish while the camera pulls back, and the whole
route stands still for a few seconds with the day's figures. Then the next photo opens from the place
on it where it was taken. The film keeps its photos and their order, and ends on the last one.

It doesn't matter what kind of film it is. What gets a map is what
[the table above](#what-a-film-does-with-them) keeps: the race itself in a film of that day, up to three
outings that stood out in a holiday, a month or a year, every day of a journey. On a holiday, different
kinds of outings come first. A second or third big ride or hike gets a map when there is a place left.
Each day has its own map, with the way and the figures of that day. A commute or your usual ride never has one.

The route fills its side of the map, a short circuit too. Only one so small that the satellite picture would
blur stays smaller.

A map in one piece stands late in the outing, just before the first photo taken in the last 600 metres. Without
such a photo it stands before the outing's last one. The app looks for two shots in a row that it can
place on the route, with no title card between them.

When the route is the subject of the film, two shots from that day will do. If the app can't place
a shot, it cuts straight to or from the map on that side. A recorded day can have no shot in the cut.
On a hike, for example, the full route for that day plays between the previous and following days,
before the next day's card. Both sides use a plain cut. A side trip still needs two known positions.

In a film about one outing, such as a race or a day's hike, the map comes back through the whole film.
The marker stops where you took the next photo or video, which then fills the screen. If you took
several shots close together, they play one after the other. The map picks up at the same spot.
With less time the map comes back less often, never faster. All the pieces together
take less time than the photos and videos. An outing without shots
on the way has its map in one piece.

The marker goes on to the finish in the first gap without a title card after your last shot on
the route. If there's no such gap and your film ends at km 6 of a 10 km run, the marker stops at
km 6 too. From km 9 on (90% of the route), it goes all the way.

Everywhere else an outing has one map. A journey from place to place gets one per recorded day
when the app sets the length, even if you filmed more at the stops than along the way.

Other films are about their outings if they fill at least half the screen time. For a single event,
more than half the shots or more than half the day's pictures will do too. If you took 22 of
40 pictures along the course, the race can get its map even if only 5 of the film's 10 shots
show it. A short walk in the middle of a party gets at most one brief map.

A map in one piece takes 13 seconds. In a film about its outings it takes 15, with 2 more for each
part the marker pauses to name. The film keeps every photo and video.

A special day, a short album or a trip about its outings, at the length the app chose, simply gets
longer. Every photo and video keeps its time. The app allows half the length of the cut or a minute
extra, whichever is more. If that leaves out a day, it makes room for 15 seconds per map and the
time the two shots would have overlapped. Five days can use 75 seconds of maps. The film only takes
the time it needs and stays within ten minutes.

At a length you set yourself, the maps take the time its pictures leave free, and a film whose photos
and videos already fill a short length has no map. When they leave too little, and in any other film:

- When the app chose the film's length, the film gets longer, by at most 16% with everything in it and
  never past ten minutes. A short film may run up to 3 seconds past that 16% when it is enough for one map.
- What is still missing comes from the photos on their own, each up to half a second shorter.
- With `--duration` or `--short-form` the film stays as long as you asked, so only the photos pay, and a short
  film often has no map.
- The maps are never more than a quarter of the film.
- A map loses its photos and stops first, then its view at the end gets a little shorter.
- When that isn't enough, there is a map less, or none. The event comes first, then the most unusual outing.
- The maps are placed before the [groups of pictures](./photos-and-live-photos.md#groups-of-pictures),
  which get the time that is left: a group can be shorter in a film with a map, or missing.

The map is an [effect](../reference/config-reference.md#effects), and effects are off by default. Without
[`network.map_tiles`](#the-ground-under-it) it is drawn on plain paper. A [render worker](../better/gpu-render.md#effects) draws it too: the app sends it the lines of those
days, for that film only. The tilted map needs Heavy and a working GPU on the machine that
draws it. With hardware acceleration off or at a lower level, you see the route from above.
In privacy mode there is no map.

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

The line is drawn as the marker moves, and so are the figures: how far it has come, and what changes
along the way, each with a small graph under its number. The app picks the graphs from the recording itself:

- **Height**, when the recording has heights and the way goes up or down by 10 metres or more. The app skips
  impossible heights and keeps the positions. A ride below sea level still gets its graph.
- **Speed**, unless it was the same all the way. On foot it is the pace, and faster is higher in the graph.
- **Power**, when the file has it for nearly the whole way. A FIT, TCX or GPX file can
  hold it (a GPX file as `power` or `PowerInWatts`), and a foot pod adds it to a FIT file of a run. On a run with both Stryd and watch power, the app uses Stryd for the whole run when it has enough good readings. Otherwise it uses the watch. Form power and air power stay out. The watch’s average and power zones belong to the watch alone.
  Seconds coasting at zero watts count. A missing reading doesn’t. When the readings disagree with the device’s own average, the map leaves power out.
- **Heart rate**, when the file has it for nearly the whole way. One that stays on a single number, or leaps up
  and down as a loose strap does, isn't used.

On a ride or run, speed or pace shares the map with power. Heart rate takes its place when
there’s no usable power. A recording pause ends a run of identical heart readings.

On an ordinary bike, a very low average gets a second look. It has to be below **35 W** and
below half the estimate for a 55 kg rider on a 10 kg road bike at the recorded speeds.
A sustained climb can clear the meter. If it recorded enough work to lift that rider and bike
up the slope, the map keeps the readings. Otherwise it hides power for the recording.
The estimate never appears on screen. E-bike rides and runs skip this check.

When the map comes back between shots, it keeps the same figures each time. If it shows speed or
pace, the curve picks up where the marker stopped. On a long ride or run the live readings cover
about 200 metres around the marker, so the fast approach doesn’t set the speed on a short climb.

On a map shown in one piece, a steady pace or speed gets a bar per kilometre, or per 5 or 10 km on a
longer outing. The number above the bars gives the average for the stretch the marker is on. The fastest
bar is the darkest. If the pace changes a lot within each stretch, you get a curve instead.

When speed or power changes the most, the route itself has four shades, from light for the slowest or
easiest quarter of that outing to dark for the fastest or hardest. The graph on top has the same.

If you climbed three passes, the map can name all three. If you crossed a fourth on the way
down, you get its name without a fourth climb. A stretch of gravel gets its own row. With the
film length on Auto and the outing as the subject, the map gets two extra seconds per named
climb, pass or cobbled sector.

On a day without those names the map picks up to two parts that stood out, such as a climb,
a descent, the fastest stretch or the hardest effort. A climb has its length, how steep it was and
the time to the top without the stops, such as "Climb · 6.2 km · 8% · 32 mins". Above 50% the map
leaves the percentage off a climb or descent. The label gives the average grade.
While the marker climbs, a percentage beside it follows the local slope. It disappears
where the heights are unreliable or the words won’t fit. A summit finish can show the climb
without guessing its name. For a climb of at least 3 km with
300 m of gain, you can ride up to 2 km past the top. The highlight still ends at the crest.

The greatest effort has its time
and average, such as "Hardest part · 6:30 min · 255 W": the part that stood out the most for its length, by the
power, or by the heart rate when there is no power. It can be half a minute or an hour. The label
appears just before the marker reaches that stretch and fades as it leaves. Only what is sure is told: a climb or a descent from 100 metres of height, and no fastest part for a walk
or where the way rolled down. The line and its graph are marked there. A map without room for the
words has no mark, and so has an outing whose length is in doubt. The line has no such mark where it shows the surface already.

An outing with more than one has two graphs, the one that changes most on top. They share one distance, so a
climb stands right over the speed it cost. What is missing, in doubt or a flat line has no graph, and a stop
is no dip. A walk keeps its pace when the recording supports it. When there’s a choice for a free graph,
the app prefers one that tells you something different.

The recording has to show a climb before the map looks for its name. With
[the road lookup](#the-surface-of-the-way) on, the app checks OpenStreetMap for a pass or saddle at
the top. Next comes a summit, only if you reached it at its height. Otherwise you can see the name of
the road you followed for most of the climb. Two roads beside each other can leave it unnamed.
For a single mountain summit the marker can sit up to 50 metres off the path. The recorded
crest must still agree with its height. A pass or a competing peak rules out that extra room. It can correct a watch that reads too high or too low when two
other markers on that stretch show the same error.
The map uses the film's language where it can, then the local spelling.

If the lookup is off or has no answer, the app checks the list of passes, mountains, ski resorts and
climbs that ships with it, from [Wikidata](https://www.wikidata.org/) (CC0). On walks and runs the
map skips places listed only as road climbs. A pass or mountain keeps its name even when it's also
a cycling climb.

On skis you can see the resort and how high you got. If the height jumps by more than 50 m
and by more than the distance between two points, the map skips the highest point. A named
peak keeps its own height. A lift never gets a climbing time. A circuit
needs two laps of the right length.

A cobbled street can have three names and still be an ordinary street. The map checks that you
followed the cobbles and looks for a sector name. A local or alternate name needs another source,
such as a sector on the same stretch in the bundled list. A crossing doesn't count.
The map tries the better known sectors first, then the longer ones. How hard you rode breaks a tie.
A long name can take two lines. Once it fades, the next name can use the same space. A label
that would cover the route stays off the map.

Zones are one thin bar with the share of the time in each, from easy to hard. They take the place of a heart rate
or power that hardly changed, and only when the device wrote its own zones into a FIT file: the app
doesn't guess them.

Once the whole route stands still, the map says up to three totals: the distance, and two
more. What belongs to a graph on the map comes first, beside it. The rest are taken in this order:

| Outing | Totals besides the distance |
|---|---|
| Ride | average speed, climb, average power, top speed |
| Run | pace per kilometre, climb, average power, time |
| Walk or hike | climb, highest point |
| Ski or snowboard | average speed, descent, top speed |
| Anything else | average speed, top speed |

The top speed goes before the average when it was two and a half times as fast. Less than 5 metres up for each
kilometre is no climb, and a walk that never goes 100 metres higher than its lowest point has no highest point.

What kind of outing it was comes from the file. If the file doesn't say, a slow one is a walk and any
other is told as "anything else".

The device's own totals go first. Without them the app measures the distance twice, in two ways, and
shows it in whole kilometres when they agree. A total between the two is right, and so
is one without a part nobody recorded, such as a lift.

If the GPS jumps a kilometre in a second or the clock runs backwards, the map leaves out the distance,
time and speed or pace. The same goes for a stretch above 45 km/h on foot, 130 km/h on a ride
or 160 km/h on skis. You still see the route. A walk never shows a time because a slow climb looks
like a stop.

The app checks the device's climb total against the heights it recorded. A point every 100 m
can miss a few hills. On 25 km of flat readings the map accepts 640 m of climbing and leaves
out 2,000 m.

### The photos on it

A photo you took on the way, and that the film has no room for, can stand on the map. The marker
stops at its place, the photo grows out of it, stands still beside it for two and a half seconds, whole,
and goes back before the marker rides on. The map is 3.6 seconds longer for each. It shows up to three
in a film about the outing, from different parts of the way, and one in any other film. A photo with a star comes
first. A film without the time, a photo in doubt of its place, or a map without room for it beside
the figures: then the marker rides on. Videos aren't shown this way.

### The camera

The camera does one of two things, and the film's maps take turns:

- **It stands still.** The whole route fills the frame from the start, and only the marker, the line
  and the graphs move. North is up, even on a long, thin route. The figures stand in the corner the
  route leaves free.
- **It follows.** The camera looks ahead in the direction of travel over the last part of the way.
  As it rises, it turns back to put north at the top. You see the whole route and its totals.

A route that doesn't suit the second gets the first: one too short to go closer to, one that would
make the camera spin, or one where the line would run under the figures, and one with two or three photos to stop for.

### The towns and villages on it

The map names the places the film's photos of that outing were taken in. Each name stands where the
town or village is, on the line or beside it. Names appear as the marker reaches them, stay long
enough to read, then fade. That goes for a climb or a cobbled sector too. There are two town names
at most, and the route fills the frame first: a name that would make it much smaller stays away. The app asks
your own Immich server for the spot, by name, while it makes the film, and keeps the answer with
it. Nothing else is asked.

A place has no name on the map when Immich doesn't know it or doesn't answer, when two places share
the name and the photos don't settle which one it is, when it lies outside the picture, or when
there is no room for it. A name never covers the line, another name or the figures.

### The ground under it

With `network.map_tiles` off, the route is drawn on plain paper: the same line, marker, names and
figures, without hills, woods or water. No map request leaves your server. With it on, the app fetches the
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
is fetched before the first one is drawn, in a minute at most. Close to the camera the ground is drawn
finer than further away, from tiles of the satellite picture about 200 metres wide. Without that picture
the ground is only softer. If anything else is missing, all of the film's route maps are drawn on plain paper,
and the log says so. After a host failed, it isn't asked again for an hour.

### The surface of the way

The map can mark the part of the route that was on an unusual surface, and tell how long it was:
"31 km of cobbles" beside the climb. With the climb and the fastest part that makes three things at most. OpenStreetMap knows the surface of many roads and paths. The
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

The app asks about the surface of the roads on the longest outing the pictures are from and on
each route it maps. It can ask for names along a climb or a cobbled stretch, and on skis for resorts
and summits. The app groups lookups across mapped days and reuses squares it already has. A close view can also ask for streets, parks and railways. A request names the kinds of
places to look for and the squares of a tenth of a degree the route passes,
about 11 km from south to north. The server also sees your internet address and the time. It never
gets the route, its times, your photos or names. The answers stay in the `route-ground` folder, so the
server isn't asked the same thing twice. If it fails or needs more than 30 seconds, the map goes
without, and the server isn't asked again for an hour. If a reply exceeds 32 MB, only that
request waits an hour. The app can still ask about other routes. It skips a route that passes
through more than 80 squares. The log says so each time.

The marked part looks like what it was: light beads for cobbles, dark ones for gravel and sand, a bright line
for earth and grass. A strip in the corner has the whole way with the same marks, under how far you have come on it. The rest of
the line is tarmac, or a surface nobody has written down.

What is shown is what makes up at least an eighth of the way, and what is rare and went on for a while: the rarer a surface is on the roads of the
world, the less time on it is needed. On a ride or a run only the time you move counts, not a stop.
Tarmac never counts, and nor does a surface that was nearly all of the way. A few minutes of cobbles are too little on a long ride, an hour is enough, and gravel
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
the device and its totals (distance, climb, time on the way, average power), and the power and the heart rate along the way for the map of
that outing. It skips every other sensor, and the name you gave the activity. Power and heart rate are
about your health: they go into no log, no error and no report, and to no outside service. A
[render worker](../better/gpu-render.md) of your own gets them with the route of the
outing it draws, holds them in memory for that film and writes them nowhere.

The [store](../run/database.md) remembers what was read: file names and folders, times, totals, the
start, end, farthest point and extent of each recording, rounded to about 100 metres, and **the exact
route** with its power and heart rate, so that a film doesn't read your files again. A [store backup](../run/maintenance/storage-backups.md#track-files)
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
