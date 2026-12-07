---
title: Special-day discovery
---

# Special-day discovery

## `discover-days`

Finds the days something happened on and keeps them in the special-days catalogue in the
[store](../run/database.md), so a film can arrive years later without you asking ("five years ago
today"). Run it once, then now and then. Films from it are the **Special day** type on
[Memory types](film-types.mdx#special-day).

```bash
immich-memories discover-days --since 2015
immich-memories discover-days --since 2015 --also-skip 09-14 --also-skip "ascension day"
```

Repeat `--also-skip` to add household dates (`MM-DD`) or holiday names to the calendar. They get the
holiday handling below, so a different occasion that happened on that date can still be kept.

A day ends when the pictures stop for five hours, not at midnight. Days inside a trip are skipped (the trip film
tells that story). A holiday spent at home has its own type, so with a reader it is judged like any day
and then asked one narrow question: was its occasion the holiday itself? A Father's Day lunch is the
holiday's, and stays out; a cycling race that happened to fall on that date is a special day. With no
answer, or on Basic and GPU, a holiday spent at home is skipped.

**On Basic and GPU** (no model reader) nothing is asked. A day counts when one recorded fact is loud: most of its
located pictures away from home, at least three favourites, at least three videos making half the day, or a
long day (20 pictures over six active hours) with your close family on it. Each year keeps its strongest
`advanced.automation.special_days_per_year` (6): days away first, the furthest first, then favourites, then
video share, then family presence. The title is "A day in" the place. Without roles in the people registry, a long
day at home is not found.

Titles are written in the film language (`title_screens.locale`) at scan time, and each catalogue entry records
which language that was. A film in that language opens on the entry's title as written. A film in another
language, or an entry from a scan that wrote English, gets its title written again in the film's language at
render time; the stored entry does not change.

A day one of your close family was born on is their birth: its title says so ("Naissance de Kit" on a French
install), on every tier, whatever else the pictures show. The date comes from the birth date in the people
registry, the same people that count as close family above. Such a day is always proposed and never thinned.

A title says birth or birthday ("Naissance", "Anniversaire de Kit") only when a birth date in the people
registry matches that day, or that day of an earlier year, for the person it names. Otherwise the day gets
its place as its title ("Une journée à Anytown"). A wrong birthday is worse than a plain title.

On every tier, a day is ordinary and not kept when all four hold: fewer than 30 pictures, taken at home,
with nobody on them but you, your partner and your children, and no occasion the library knows of (a birth
or birthday from the registry, a public holiday, or a celebration or performance on a fifth of the
pictures). A big day, a day away, a day with a grandparent or a friend on it is kept.

**On Full tier** (optional), every run of activity is read a month at a time as one line of recorded facts
(time, place, counts, who Immich recognised, close family by role, up to three captions), and the model names
distinct occasions rather than recurring everyday activity. It can miss a day that matters to you: pass
that day to `generate --day`, or add it to the catalogue. There is no yearly cap. Titles are checked
against what the day recorded: a title naming a place the day never went, or a claim nothing supports, is
asked for once more, then the day is dropped.

Once a day is confirmed, its title is written again from a short list of its facts: how many pictures over
how many hours and where, who is on the most pictures (close family by role), a birthday or public holiday
the library knows of, what the pictures show people doing, and four of its captions. That title goes through
the same checks. When the reader gives nothing usable, the day keeps the title the check gave it, or its
place when the check gave none. A birth day keeps its birth title.

Each proposed occasion is checked against that day's own evidence. The check names the day and finds its
window, but its "ordinary" verdict no longer drops the day: it called a house move and days abroad
ordinary. The rule above decides. An empty or unreadable answer is asked once more; a day still without a verdict stays unjudged, and the scan
prints why (nothing written about its pictures, the reader failed, or its answer could not be read). A
missing subtitle doesn't void a confirmation, and valid cached answers are reused.

The month reading compares a month's days and can miss one. So the scan also proposes, with no
model, the days whose own captions keep using words the rest of the year barely does: "race
track" and "Ferrari" on one day, where a cat or a baby written about every week cancels out. There
is no list of occasions or of words to skip. A word counts when it is written about ten or more of
the day's pictures and on at most 3% of the year's described days, and a day needs two such
words. A year with fewer than 34 described days proposes nothing this way. Every proposed day
still goes through the same day check.

A confirmed day is named by its moment when its name misses what made it stand out. A day that held
a baby at home and a concert that night came back "Baby's Day at Home": the reader named what came
first. The pictures that write the day's own unusual words, taken close together, mark its moment;
when the day's title names none of those words, the moment is asked about alone, and an occasion
found there gives the day its name and its window. The moment only renames: it never makes an
ordinary day an occasion.

A small reader can call a whole run of ordinary days occasions: a newborn's first months, every one a
"new beginning". So a confirmed day with four or more other confirmed days within fifteen days
of it has to show what the days before it did not: at least half its captions must write a word it
repeats and that no earlier day within those fifteen days writes. Only earlier days count, so the day a
run starts from stays: the birth itself writes the same baby as the weeks after it, but nothing before it
does. A day with nothing around it is never thinned (a pregnancy test is two pictures of an ordinary
day), nor is a day that stands out from its year, nor a birth or a close family birthday.

A picture stored as several files counts once. A shared album keeps the camera's file and a smaller copy
under the same name at the same instant; discovery reads the full-size one, with a star either file
carries, the same way the editor does.

Pictures forwarded to the library (sent by someone else or saved: stills with no camera in their
EXIF) are evidence, not material. They never make a day of their own and never count toward its
pictures, hours or film. On a day your camera already made, their words count for half toward
what stands out, and on a day that stands out a few of their captions reach the day check, marked
as forwarded. A day the month reading proposed is judged on its own pictures. Files saved in one
batch (three or more stamped with one exact second) count only inside the hours your own camera
was out that day, since their time is when they were saved.
A day that contains its occasion (most of its pictures at one place, a stretch the rest of the day
only frames) is asked once more about that stretch when the whole day reads ordinary, and a
description longer than asked for is cut at a word rather than voiding the answer.

Either way a day is kept only if a film of it can run 30 seconds, and a day can carry a window (the stretch at
the circuit inside a long day) when that window holds at least half its pictures.

The scan resumes by default: years already in the catalogue are skipped. `--rescan` starts over.
`--replace --since 2024 --until 2024` re-scans those years and replaces what they hold, which is how you clean
rows `days-due` marks `stale` (judged by an older version of the question). Without either flag the scan only
ever adds to the catalogue.

```bash
immich-memories days-due              # anniversaries within three days, roundest first
immich-memories days-due --on 2026-12-24
```

The catalogue is yours to edit: a day the scan missed, a title it got wrong, two occasions to merge.
`days-export` writes it as JSON, `days-import` puts an edited file back whole. Every record keeps
exactly what you wrote; a file that is not a list of records changes nothing. Editing a catalogue title
changes the film's title verbatim only in English films; in any other language the film still renders its
own translated or reworded title, not your edit.

```bash
immich-memories days-export --to days.json
immich-memories days-import --from days.json
```

An install upgraded from before the store keeps its `~/.immich-memories/special-days.json`: the
upgrade copies it into the store once and never touches the file again.
