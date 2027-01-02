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

A day ends when the pictures stop for five hours, not at midnight. Two kinds of date are never special days,
whatever their pictures show:

- **A trip's days.** The trip film tells that story.
- **A holiday.** The holiday film owns it: the same dates it is made for (Christmas, New Year and Easter, your
  home country's public holidays and family days, and your `automation.extra_holidays`). A race on Father's
  Day goes in the Father's Day film. Repeat `--also-skip` to keep more dates out (`MM-DD` or a holiday name).

A day is proposed only when it has an occasion, and every occasion comes from something the app already
knows. In order:

1. **A birth.** A day one of your close family was born on, from the birth date in the people registry. Close
   family is you, plus the partner, children and parents you confirmed there. Title: "Naissance de Kit" on a
   French install.
2. **A birthday.** The same date in a later year. Title: "Kit's birthday". Nobody else on the pictures gets named.

   Both need the person on that day's pictures: Immich has to recognise their face on at least one, the same
   per-picture rule a person film uses. A registry date alone is not a birthday. Without them, the day can
   still be an event below, titled without anyone's name.
3. **An event the pictures show.** Either a stretch at one place that holds at least half the day's pictures
   (the circuit inside a long day out), or a day where most of the located pictures sit further from home than
   `trips.min_distance_km`. The reader names it.
4. **A recorded outing.** The same rule that picks outings for [maps](../make/track-files.md)
   picks these, even near home. The outing needs a picture along the way and enough material
   during it for a 30-second film. It gets the event's name if known, otherwise the date.

A day with none of these is not proposed, and registry dates win over the pictures. Titles use first names,
like person films: "Kit", not "Kit Example". Turn `title_screens.use_first_name_only` off for full names.

The film is the event and nothing else. The day splits into stretches, the editor's own groups by time and
place (a new one starts after 90 minutes without a picture, or somewhere else). The reader (Full tier) gets one
small question per stretch a 30-second film could be cut from, built from that stretch's facts only: how many
pictures over how many hours, near home or away, the towns, what the activity heads saw people doing, and four
captions. Nobody's name is in it. It answers whether that was an event (a race, a concert, a wedding) or an
ordinary stretch (play, meals, a walk with family), and if it was an event, a title of up to six words. The
stretch it calls an event becomes the entry's window: the title comes from it and the film is cut from it, so a
birthday party after a long walk gets a film of the party. If no stretch was an event, a recorded outing can still count. If
two were, the entry keeps the one with more pictures and the scan log names the other. So is a title that names someone or claims a place or a fact the pictures don't hold: there is
no "a day in `town`" fallback. When the reader can't be reached, the day stays in the catalogue unjudged, and
the scan prints why.

**On Basic and GPU** (no reader) the scan keeps births, birthdays and recorded outings, in that order,
up to `advanced.automation.special_days_per_year` (6) a year. Events from pictures need a reader.

Titles are written in the film language (`title_screens.locale`) at scan time, and each entry records that
language and its occasion. A film in another language names a birth or birthday again in its own
language, with no model. An event's title is reworded by the model, without anyone's name; with no model the
film is titled by the holiday it fell on ("Noël · 2021") or by its date ("24 juin 2021").

A picture stored as several files counts once. A shared album keeps the camera's file and a smaller copy
under the same name at the same instant; discovery reads the full-size one, with a star either file
carries, the same way the editor does.

Files Immich keeps off the timeline (archived, hidden, the video half of a Live Photo) don't count either.

Pictures forwarded to the library (sent by someone else or saved: stills with no camera in their
EXIF) never make a day and never count toward its pictures, hours or film. Files saved in one batch (three or
more stamped with one exact second) count only inside the hours your own camera was out that day, since their
time is when they were saved.

Either way a day is kept only if a film of it can run 30 seconds.

The scan resumes by default. With recordings, years scanned before outings counted get another look. `--rescan` starts over.
`--replace --since 2024 --until 2024` re-scans those years and replaces what they hold, which is how you clean
rows `days-due` marks `stale` (found by an older version of the scan). With no text model,
the scan checks births, birthdays and recorded outings again. Other rows stay as they were unless it finds a
birth or a birthday on the same day. Without either flag the scan only ever adds to the catalogue.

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
