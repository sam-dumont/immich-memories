---
title: Length, quiet weeks and filler
sidebar_position: 4
---

# Length, quiet weeks and filler

`generate --include` steers a new cut and goes through the checks on this page. A tick in the web UI's
pool saves an owner revision without scoring or choosing pictures again.

A film's target length is where it starts, not a promise. A month with three photographed days gets
far less than its minute, and a quiet month with a week of nothing in it spends no shot on that week. When a film runs out of pictures worth showing, it ends early. A shorter film with
every shot earned beats a full one padded with the fridge, the ceiling and a screenshot.

Taken to the end, a period can hold nothing worth a film at all: three pictures of a floor
being laid, say. Then no film is made, the run says `Nothing worth a film in February 2019` and
exits 0. That's an answer, not a failure. But one shot worth showing is a film: a special day that
keeps two good clips gets a short film, not nothing. The only exception is on this day,
which is about a day coming back, so it needs two years that hold something, or the one year
`--years-back 1` asked for. Automation is stricter with the films it picks itself: a cut under
half its type's length is passed over for the next candidate
([Automatic films](../../make/automate.md#when-a-film-comes-out-too-thin)). When a run declines, the line says why: `Nothing worth a film in Jul 11,
2024 - Jul 13, 2025: only 1 of the 2 years asked for holds pictures of the day, and a film about
the day coming back needs 2`. A period with no pictures in it at all (a wrong date
range, a filter, Immich unreachable) still ends in an error and exit 1.

How the target itself is set (per memory type, per active day, `--duration`) is on
[Film lengths](../film-types.mdx#how-long-a-film-runs).

## How long a shot is held

The constants live in `analysis/clips/budget.py`.

| Shot | Hold |
|---|---|
| A still, no-model draft | 4.0 s when starred or someone Immich knows is in it, 3.5 s otherwise |
| A still, model-planned film | 4.0 s |
| A video | its length, up to 6.0 s; to the end of a sentence when someone is talking at the cut, never past 12 s from the start |
| A video under 2.0 s | not a shot at all |
| A Live Photo playing as motion | its clip, up to 6.0 s |
| A Live Photo playing as its still | 3.5 s in the rules draft without a favourite or known person; 4.0 s after motion measurement |
| The film's first and last still | +0.5 s, never past 5.0 s |

## Fitting the length

A film has more candidate shots than seconds, so three passes fit it.

They share one measure. A story's weight became a number of shots, and those shots are its share of
the time: three shots of fourteen, three fourteenths of the seconds (`selection/story_time.py`).
Three talking videos can run far past that while a week away gets four stills, so the story furthest
above its share pays first. It's no cap. A month that was one event gave that event nearly every shot,
so nearly all the time is its own. When the film is short instead, the videos of stories below their
share grow first, and whatever is left goes to every video that can still play.

**The shorter cut** (`structure/story_recuts.py`) comes first, and only when shaving can't fit the film,
so a shot would have to leave. A sentence is never cut, which means a clip placed on a nine-second talk
can't be shaved. The videos of stories above their share are placed again, the story furthest above
first: on a silent stretch that moves or sounds at least as much as the last cut did, or on the clip's
shortest full sentence. Full means 3.5 s or more, long enough to be a shot: nine seconds of talk never
give way to a stray word. The shorter cuts stand only when the film keeps more shots with them, otherwise
every clip keeps its talk.

**The trim** (`trim_to_timing_budget`, run after the draft and again once motion and speech are
measured) drops whole shots, in this order:

1. An unstarred shot of a story above its share that has another one, the story furthest above first.
   It gives its longest, and never its only moving shot while a still can go.
2. A starred shot of such a story, while the story stays above its share without it.
3. By weight, lightest story first: `none` and `glimpse` stories, then the extra shots of the lightest
   story, then its only shot, and the heaviest story's only shot last. When every story is level with its share, this is the whole rule.
4. A starred shot of a story below its share, last of all.

Inside the story that gives, shots leave evenly along its days. A day keeps its only shot while another
day has several to give. After that an unstarred shot goes before a starred one, the fullest day gives
first, and in that day the shot closest in time to its neighbours goes. A sixteen-day trip that has to
lose ten shots still shows its last day.

A picture passed with `generate --include` is never dropped, and a favourite is never
dropped while a shot nothing vouches for (no star, no recorded video, nobody Immich knows, not included with `--include`)
is still in the film. In a film that gives every year a shot (a long person film, a custom film over
several ranges), a year's only shot goes after every other one.

**The shave** takes 0.5 s off the longest hold of the story furthest above its share, over and over,
while the film is over length. It
never takes a hold under 3.5 s (or under the shot's own length, if that was shorter) and never
cuts through a sentence. A video is never dropped for being long on its own, only as one of several
shots of a story that is over its share.

A video can play longer than the plan asked for, because its part runs on to a pause. When the film has
to get shorter, those extra seconds go first, before any photo gives time. The video then keeps the best
of the part it had (`clips/inside_part.py`): whole sentences, with the loudest moment in them where that
fits. A long exchange may be parted between two of its sentences, never inside one. It stays longer than
asked only when the one sentence it shows needs that.

A shot that can only give a whole sentence waits until no other shot can give. When a sentence does go,
the seconds it gives too much go back to the shots that gave before it. A part you set yourself in the
web page keeps its start.

## Quiet weeks get no shot

On the no-model path, a happening with no indicator of its own reads as background, and background
weighs `none`, which is 0 slots (`GATE_WEIGHT` and `weight_caps`, see
[Moments, episodes and stories](./moments-and-stories.md#how-much-a-story-weighs)). An indicator is
any of: a favourite, a video, close family in it, a day four times busier than your median day, being
away from home or outside your 12 usual cities, or being the only happening of a part the film must
cover. A favourite, video, close-family presence or required-part indicator reads `maybe` (a glimpse, one shot); a busy day or being away reads `remarkable` (a minor story). Album happenings also read `remarkable`.

A week of ordinary evenings at home with no star, no video and no close family is exactly that
case. Three favourites or a big close-family story still lift a story to `major`, so a quiet week
that holds something you care about is never quiet to the editor. On this day is the exception:
every year of it gets a shot, however quiet
([Every year gets a shot](./moments-and-stories.md)).

### Mostly quiet is a different household

That rule assumes the film has plenty of indicated weeks to carry it, and a quiet week here or
there just steps aside. A library of a cat, with a weekly photo and nothing else, has no stars, no
videos, no close family on any of it: every week would read `none` and the film would come out
empty.

So when at least two thirds of a period's at-home weeks have no indicator at all, the no-model
path stops treating that as the ordinary case and funds each of them with its own best picture
instead: sharpest frame, no SOFT, DARK or BLOWN OUT warning, not a screenshot or a document, not
on hold. A week whose only pictures fail every one of those stays unfunded, and the reason is kept on
the record. Below two thirds, the ordinary rule applies: a quiet week among mostly indicated ones gets
no shot.

## Filler nothing vouches for

A quiet month can still have more slots than shots anyone vouches for, and the leftover slots go to
whatever stands. So every film drafted from the rules gets one last removal pass
(`drop_filler_nothing_vouches_for`), after the duplicate review. In order: read the settled
shot, keep every indicator and protected shot, check the empty-frame evidence, then remove
unsupported filler without refilling the slot.

It runs on the no-model film and on a polished one alike. The polish refines the no-model film,
so it never keeps what that film would drop: a caption that misreads a printed recipe as a posed
child does not get it past this pass. A screen that plays as a Live Photo, or shows someone Immich
knows, still stays. So does one shot of a year this pass would leave empty, in a film that gives
every year a shot: the one that stands best. The run record keeps what this pass left out; see
[what a run leaves behind](./overview.md#what-a-run-leaves-behind).

An album handed over with a written subject (`--from-album ... --subject ...`) skips this pass. Every
picture in it was picked for that subject, so a loaf in a bread film is the film, not filler
([Picking each shot](./picking-shots.md#what-a-frame-must-pass)).

## Going short, on purpose

The draft tries to reach its length before it gives up the seconds:

<Diagram name="decide-length" headline="A film is as long as its distinct shots can carry. It's never padded." />
- **Depth.** When the film still has content seconds free after every pass, it spends them
  inside the moments it already shows (`selection/depth_fill.py`): first moments no pick
  took, then further frames of each chosen moment, one round at a time, round-robin across
  every funded story so one story never drains a round meant for its neighbours. A 36-minute
  moment of laps on a track can fill a short film this way. A frame only counts once it is its
  own shot: a video counts once its window clears every kept video's window, anything else
  counts once it is a real five minutes from every kept shot of the same capture group, and a
  heap of frames sharing one timestamp (a placeholder date, a burst, a pile of scans) is one
  shot, not many. A big event is the exception to the five minutes: a capture group of ten
  pictures or more earns about one shot per five of them, however close in time (at least five
  pictures and thirty seconds from every kept shot of it), and a story that reads as a glimpse
  still deepens that way. Twenty-one obstacle-course pictures from one afternoon make four
  shots, not one. A film about one event (a special day, or an album of one day or two in a row)
  goes further: a frame that looks clearly different by its thumbhash is its own shot from five
  seconds away, up to four in five minutes. Its length was counted by the same rule
  (`planning/event_shots.py`), so it is filled to its budget, without the 15% tolerance below.
  Capacity is distinct shots, with no flat per-day or per-moment ceiling: a dense day is not held
  to the same cap as a quiet one. Videos come before stills, frames are
  spread across the moment's time, and the story's place bound grows with the slots it now
  spends. Eligible favourites come first; equally preferred frames spread furthest in time from
  those already in. Every one must stand and must not look like its neighbours. The fill stops
  once the film's content seconds reach the budget, minus the usual 15% tolerance; when distinct
  shots run out first, the run logs how many distinct shots it found and how many seconds short
  of the budget the film landed. A film of one repeated scene stays short. A person film never takes a further frame of a
  moment it already shows, whatever the spacing or the size of the group, and no story of it
  deepens past what its weight grants (`story_shares`).
- **Readmission.** A frame refused for looking like another, or for crowding its place, comes back
  when nothing else can fill the slot. A favourite refused for crowding its place comes back sooner.
  While the film has a free slot it takes that one and nobody leaves. Once the film is full, it comes
  back before a shot nothing vouches for keeps the slot it freed. That shot leaves (the weakest
  first, a story's only shot last, and never a year's only shot in a film that gives every year one).
  The run record keeps which shot was displaced for a favourite.
- **Waiting moments.** A finished film still more than 15 % short takes the moments left out for a
  `SOFT` mark alone, when their subject is sharp or has no face to ask
  ([Picking each shot](./picking-shots.md)).
- **With a model**, a film still short by S seconds reads up to 2 × ceil(S / 3.5) episodes it never
  reached, and seats the ones whose reading records something
  ([What a model adds](./what-a-model-adds.md#a-short-film-gets-one-more-look)).

What never happens: a slot filled with a frame nothing vouches for, a filler frame dropped by the
pass above refilled, or a film padded with a still repeated for time.
The final scene-duplicate check also accepts a shorter film: falling below the target's 15 %
tolerance does not protect a repeated scene. Owner-required shots and someone's only family
appearance keep their existing protections.

The run record says how it landed: `near_target` when the film is within 15 % of its content length,
`search_limited` or `editorial_shortfall` when it ran shorter, with the seconds behind it.
