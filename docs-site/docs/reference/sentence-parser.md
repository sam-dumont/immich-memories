---
title: Sentence parsing and pool rules
---

# Sentence parsing and pool rules

:::caution[Highly experimental]
The parser is developed against one real family library and synthetic households. Those examples do not establish its accuracy on another library. Inspect the translation and pool before trusting a film.
:::

You type what you want to see ("the cars I drove", "at the park with kids", "the first picture
of each person") and get a film of it. The sentence picks the pictures; the same editor as every other
memory makes the film ([From library to film](../how-it-chooses/overview.md)).

```bash
immich-memories generate --ask "at the park with kids" --dry-run   # the translation, the pool and its rules
immich-memories generate --ask "at the park with kids"             # then the film
```

What it needs:

- **`tier: full`**: GPU preparation, captions and a configured text reader (`advanced.llm`). Every step is built for a small
  local model: it was tuned on Gemma 4 E4B. See [Add a reader](../better/reader.md).
- **A prepared library.** It reads the captions, faces and place names `immich-memories prepare`
  banked, plus the letters Immich's OCR found in your photos.
- **The WordNet dictionary** (11 MB), downloaded once by `immich-memories models fetch` and
  checked against a pinned digest. Nothing downloads it at run time.

Reading the sentence calls your configured reader and searches the prepared library facts. Making the
film can also use your configured caption, inference, music and rendering services;
[Privacy](../run/privacy.md) lists what each receives. The flags are on the
[generate page](../make/cli/generate.md#a-film-from-a-sentence). The web UI has the same thing as a box on
the **Memory** page, with a preview before any film: [The web UI](../make/free-text.md).

## How it works

The sentence becomes filters, the filters make a pool of pictures, and the editor chooses from the
pool the same way it chooses from a month or a trip. The model reads your words. Code links them
to what the library holds. No model looks at a picture to decide whether it belongs: the pool is
built from captions and facts the library already has.

Before any of that, a caption-dependent request pays for its own window: the run measures caption
coverage over the request's dates and, if anything is missing, warns with a count and an estimate,
prepares it the way `prepare` does, then answers. When the place is one the metadata settles alone
(home, home at the time, near home), only the pictures inside it are prepared; named places, printed
text and trips keep the whole window. A dry run shows the same warning and prepares nothing.

<Diagram name="seq-ask" headline="Ask for a film in a sentence. Pictures that aren't prepared yet get prepared first." />
1. **Reading.** The model splits the sentence into who, when, where and what. It can only pick
   phrases your sentence contains, and it does it three times in three orders. A word counts
   where two answers agree. A part you said nothing about sets no filter: say nothing about where
   and the film is from anywhere. A reply has to match the requested fields to vote. An
   unreadable reply gets one retry; fewer than two valid readings stops the request.
2. **Who.** Grammar and your people registry, no model:
   - "I", "me" and "my" are you, used for your age and your homes, never as a face in the photo
     (you are usually the one holding the phone: "the cars I drove" has no face in it).
   - "We" and "our" are you and the people whose registered role is partner, not the whole
     household: name the people when you mean a different group.
   - A name or a role from your people registry means that face, as Immich recognised it. A role
     word reaches the role it belongs to: "my son" or "my daughter" is the person registered as
     your son, your daughter or just your child (so a "child" matches both), "my sisters" is every sister, "my parents" is your mother and your father. In
     another language the model puts the words for people in English first, so "mon fils" and
     "min son" find the same person as "my son".
   - A relative, someone you call yours ("our neighbour") or a name that nobody in your registry
     has is **not possible**: "nobody in your people has the role daughter". It never becomes a
     film of anyone. "My son and my daughter" with no daughter registered is a film of your son,
     and the verdict says who is missing. Someone you leave out and nobody has can only be left
     out by the caption, and the verdict says that too.
   - Other words for people ("cyclists", "a fisherman") have to be in the caption.
   - A plural or a group ("friends", "kids", "the family") asks for company: a caption naming people, or
     the specific kind when the word is specific (children, teens, performers). A word list
     covers this in all 14 supported languages, because a dictionary lookup misses irregular
     plurals like "humans".
   - "No", "without" and each language's own negation word turn that company into an absence
     instead of a requirement: "landscapes, no humans" drops any picture with a face or a
     caption naming a person, "sans les enfants" drops children instead of requiring
     them. However you say nobody ("without anyone", "pas de monde", "bez nikogo"), it is the same
     check. A person in a caption is a word on a list kept by hand ("runners", "someone",
     "individuals", "a bride"), since the dictionary also files "fields" and "village" under
     people. Preparation only reads faces on pictures that name somebody, so a "no people"
     request reads the rest from Immich on the spot, once, and keeps the answer. A picture
     whose faces still can't be read stays on its caption alone, and the trace counts it. A
     person no face detector and no caption caught can still be in frame: the trace says so
     too. "No children", "no kids" and "no babies" also drop every picture with the recognised face
     of someone who was under 18 that day, by the birth date in your people registry, whatever the
     caption says. Without a birth date, a child's role ("son", "daughter") counts until something
     says otherwise: a partner or a child of their own, or 18 years since their first picture. A
     grown son stays in. The finished cut is checked the same way. A child your registry doesn't
     know can only be left out by the caption. A negated name ("without Alex") drops that person's own pictures the same way. The
     audience words carry the case a negation puts them in: Russian "без публики", "без толпы",
     "без зрителей" and Polish "bez publiczności" match. Each
     clause of the sentence is read for its own negation, so "with the kids, no rain" keeps
     the kids filter and a double negation ("not without the kids") cancels back to a
     requirement. A name right after a negation counts wherever the model filed it, and a list
     goes on ("without Alex and Sam"); "no cars at Alex's wedding" leaves Alex in.
   - "Only" narrows company to the kind named and excludes everyone else of that company:
     "only the performers" keeps musicians, singers, dancers and the rest of that cast, and
     drops a caption that also names another specific kind. The audience is the one exception
     for performers: a stage shot whose caption names the crowd too stays, and a shot of the
     audience alone never matched the performers in the first place.
3. **When.** Years you write are pattern work. An age ("in our 20s") is read by the model as
   numbers, and the calendar is arithmetic from the birth date in your people registry. A season,
   a month or a year works the same way: the model says which one you named and whether you meant
   this, last, next, a year's or every one, and code computes the days
   ([Seasons, months and years](#seasons-months-and-years)). Other dates ("on 4 July 2024", "since we moved
   in") are the model's own answer. Time words that give no dates are never dropped in
   silence:
   - "along the years" is any time, and the trace says so;
   - "at dusk" says how a photo looks, not when: the subject looks for it in the captions, and
     when no caption writes it, it filters nothing and both the trace and the verdict say so;
   - a visible modifier ("foggy days") still filters the captions;
   - a particular time nobody could date ("the day before the storm") is **not possible**. The
     verdict quotes the words it couldn't date, and the library isn't filmed as if you hadn't
     said them.

   A date with no end ("the birth of my son", from your people registry) is asked two questions:
   one occasion or many, and whether that occasion lasted one day. One occasion of one day
   ends on its own day before anything is prepared, so only that day's pictures are captioned
   and read. One dated only by its year ("our trip 2024") is looked for in that whole year. Many
   occasions, or one that lasted longer ("our honeymoon"), keep every day since.
4. **Where.** The model votes one place per phrase among the options code builds: anywhere, a
   home, near home, away on a trip. A place a photo can show ("at the park", "on the beach") is
   part of the subject, so captions prove it, not this vote. "Our garden" and "the snow at home"
   ask both, in every language. One
   particular place at home has to be proven by GPS. A trip or holidays with nothing else to show
   ("our trip in 2024") is the pictures taken away from home, no question asked.
5. **What.** The head noun of each phrase ("bread" in "bread making", "park" in "at the park with
   kids"). When that head only frames an occasion, the modifier carries the subject instead:
   "rainy weekends" offers "rainy" and WordNet's "rain"; "snowy days" offers "snowy" and "snow".
   Generic heads are WordNet time periods plus `day`, `walk`, `trip`, `moment` and `time`. Their plural
   forms follow the same rule. A picture phrase such as "rainy pictures" also keeps its modifier;
   measured qualities such as "best blurry pictures" still use the facts filter. "Best" does
   not become a subject just because the dictionary also lists it as a noun. Concrete heads such
   as "cat" in "black cat" keep their meaning. The trace names the modifier and the head it replaced.
   Captions are written in English, and so is the dictionary that finds the head. A subject
   phrase whose head no caption uses, or with a word the dictionary doesn't know ("la plage",
   "der Wald im Nebel"), is first put in English by the model, whole, and the head is read from
   that ("the forest in the fog": forest). One word in the request that no dictionary, caption or
   name explains does the same for every phrase. A function word ("just", "this", "last") is never
   the head, a word printed in the photos or something to leave out, and neither is a word already
   used for the date, the person or the place. "Photos in March 2024" has no subject: it is
   everything from that month. WordNet adds the other everyday names and the thing's
   own kinds and parts, and the model votes which one is the main subject. For a thing, the
   model also picks the caption subjects that name it too ("kitten" for a cat), kept when all
   three answers agree and the dictionary doesn't know it as something else ("apple" for
   strawberries, "pot" for flowers); a place or an
   activity keeps WordNet's names only, since the model offers the setting around it
   ("landscape" for a beach). A thing has to be what the caption is about ("a
   loaf of bread on a rack" yes, "a toddler holding toast" no). What a container, a group or a
   field holds counts as well: "a bouquet of flowers", "a vase with flowers" and "a field of
   flowers" are flowers, "a flower-patterned dress" and "a vase with flowers painted on it" are not.
   An act counts by the person doing it and by its verb: "mountain hikes" takes "a hiker on a
   mountain trail" and "two people hiking". So does a bike ("a cyclist"). A place, a scene or something
   people do counts anywhere in the caption, since captions put the people first ("kids playing
   in a park"). A name the model added only counts as what the caption is about: a scenery
   film takes "a sandy beach under a blue sky", not "a toy bucket on the beach". A word printed in the photos (a club's name on the jerseys, read by Immich's OCR)
   vouches for the whole episode it appears in.

   **Every other word a photo can show counts too**, wherever the model filed it. The head noun
   leads, and each picture's caption has to show the rest: "the city at night" is a city AND a
   night, "a dog on the sofa" needs both. WordNet's other names count ("a snowy street" is snow).

   | The other word | What it does |
   |---|---|
   | a thing, a place, the weather ("on the beach", "in the rain") | the caption must show it |
   | a time of day ("at night") | the caption must show it, unless none of your captions ever writes it |
   | a noun before a noun ("birthday cakes") | the caption must show it, once 3 captions say both |
   | where the camera stood ("from the bridge") | filters nothing |
   | a trip, holidays, a season, a number, "photos", "our" | never looked for in a caption |

   So "our mountain trip" is filmed by its mountains. When no picture shows everything, there is no
   film, and the verdict counts what it found: "none of the 14 pictures of horses also show
   beach". A few make a short film. Nothing gets added to fill it up, and a word that filtered
   nothing is named in the verdict.

   What follows a negation ("no", "without", "sans", "ohne") is read before any of this. The model
   picks which of those words you want left out, they are put in English when they aren't, and
   they never count as the subject, a place or a kind of picture to look for: "Christmas without
   the dog" is a Christmas film. In "nobody in the photos", the photos themselves stay. A picture whose caption shows one is dropped, in either number,
   and so is one from a place, a kind of picture or a sharpness you asked away ("except
   &lt;a town&gt;", "no videos", "not blurry"), or from the days of a season you
   asked away ("not in winter"). The trace has a LEFT OUT line. In Japanese,
   Korean and Chinese only people can be left out so far.
6. **What the library measures.** Some words link straight to fields the library holds, no
   caption involved:
   - a country, region or city Immich names on your photos ("I love &lt;a country&gt;");
   - the kind of picture ("screenshots", "documents", "maps", "videos");
   - "blurry": below the editor's own sharpness line (the softest 10 % of your library);
   - how often a face appears ("people with more than 35 pictures");
   - "farthest from home": the trip whose middle photo is farthest from where you lived then;
   - "first" or "last" picture of each person. The first is when they show up for good, never
     before their birth date, so a scanned childhood photo or a wrong face match stays out.
7. **The film.** The pool goes whole to the editor, filmed like an album whose written subject is
   your sentence: stories, standing, the family-viewing check, duplicates and length all apply.
   Forwarded pictures are kept (a club's photos tend to arrive through a group chat). One occasion
   of one day ("the birth of my son") goes to the special-day film instead, with two checks in
   code. The library has to agree it happened once: a wedding with its eve and the day after is
   one stretch of days holding most of the matching pictures, while "a sunset over the sea" is
   spread over dozens, so that is a pool. And nothing may be left out: a special day is filmed
   whole, so "our wedding without Alex" is a pool of that day's pictures without Alex. A season, month,
   year or range you wrote is filmed whole. An empty pool makes no film, with one exception: an
   occasion your sentence dates to one day ("the birth of my son", dated by your people
   registry) is still that day's film when the day has pictures, since no caption has to say
   "birth". The trace's FILM line says so. What the sentence
   excluded travels with it as a hard rule of the editorial brief, so the run's report can name
   a shot that still showed it, not only filter the pool by it.

## Seasons, months and years

A season in a sentence is the calendar's, with the same days every year:

| Season | North | South |
|---|---|---|
| spring | 20 March to 20 June | 23 September to 20 December |
| summer | 21 June to 22 September | 21 December to 19 March |
| autumn | 23 September to 20 December | 20 March to 20 June |
| winter | 21 December to 19 March | 21 June to 22 September |

A [season film](../make/memory-types.mdx) covers other days: three whole months, so its summer is June
to August. The two differ on purpose. If you type "summer", you mean the beach in September too. The
`WHEN` line of the preview shows the days your sentence got.

The hemisphere comes from your home base (`trips.homebase_latitude`), or from the home your pictures
show when it isn't set.

| You write | It covers |
|---|---|
| "this winter" | the latest winter that has begun |
| "last winter" | the latest winter that is over |
| "next winter" | the first one that has not begun, so there is nothing to film yet |
| "winter 2023", "winter 2023-2024" | 21 December 2023 to 19 March 2024 |
| "winter two years ago" | the winter that begins in December, two calendar years back |
| "summers 2019 to 2021" | 21 June to 22 September of each of those years, nothing in between |
| "the lake in winter" | 21 December to 19 March of every year |
| "since last winter" | everything from the first day of that winter |

"This winter" on 25 December is the one that began on the 21st. It isn't over, so the verdict is
**not yet** until 3 days after it ends, unless you allow it for this one film. From April to 20
December, "this winter" and "last winter" are the same one: the winter that ended in March. In
October some people mean the winter ahead, but it has no photos.

Months follow the same rules: "the market in December" is every December, "last July" is the latest
July that is over.

A written year is closed at both ends, in any language:

| You write | It covers |
|---|---|
| "the lake in 2024", "der See 2024" | 1 January to 31 December 2024 |
| "from 2022 to 2024", "2022-24" | 1 January 2022 to 31 December 2024 |
| "since 2024" | everything from 1 January 2024 |
| "until 2020" | everything up to 31 December 2020 |
| "before 2020" | everything up to 31 December 2019 |
| "last year", "this year" | that whole calendar year |
| "Easter 2022", "the week after my move in 2019" | the model's own answer |

The model puts the time words in English and code reads "since", "until" or "before" in them.

Known misses: "every summer since 2019" keeps everything since that summer, winters included,
"the winter garden in 2023" can take "winter" for the time, and "trams in the snow" can take the
snow for winter. The Swedish "under 2020" (during 2020) and the Czech "do roku 2021" (until 2021) are misread too. The
`WHEN` line shows them all.

## Reading the trace

Every run prints how it read you before anything else runs, one line per decision. A real dry run:

```text
"At the park with kids"
READING  the model split your words 3 times; a word counts where 2 answers agree -> who: kids; where: the park; what: at the park | kids
WHO      your words "kids" -> children must be in the photos, no one in particular (a plural word for children; a caption naming children shows it)
WHEN     nothing said -> any time (no time words, years or people to date)
WHERE    your words "the park" -> anywhere (nothing beyond the subject's own nouns)
WHAT     your words "at the park | kids" -> subject words park (...)
POOL     library 76367 -> kind of picture 74466 -> subject 1197 -> company 457
VERDICT  possible: 457 pictures in the pool; ...
FILM     the engine films the pool as an album whose written subject is your words: 457 pictures (the pool is the film's whole reach)
```

The opening title's language follows `title_screens.locale`, the film's own setting, not the
language you typed the sentence in: an English sentence in a French-titled film still gets a
French title.

`POOL` is the funnel: how many pictures were left after each filter. When a film is wrong, this
line usually says where. Words no part took are listed under `READING`, and nothing guesses at them. A subject count of 3 means the captioner never writes your word. A count
that barely moves means the filter did nothing.

`VERDICT` is one of five:

| Verdict | Meaning | What happens |
|---|---|---|
| possible | 12 pictures or more in the pool | the film is made |
| thin | fewer than 12 | a short film is made, and the run says why |
| not possible | the pool is empty on a window that has been read, or your time words gave no dates | no film; the trace names the filter that emptied it, or the words it couldn't date |
| needs preparation | a caption-dependent request's window has not been read yet | the run warns, prepares the window, then answers with one of the other three |
| not yet | the pool fits, but the period the request asks for is not over | no film until 3 days after it ends, unless allowed for this one film (`--allow-unfinished-period`) |

A computed selection ("the first picture of each person") is never called thin, however short.
The run does not pad a request it cannot show with something else. `needs preparation` is never
reported as `not possible`: an unread window is not known to be empty, only unread.

## Which rules would drop pictures

The pool is what your words mean. The editor then refuses some pool pictures on rules that protect
every film: a screenshot, a second file of a picture it already has, a picture held for review. A
dry run asks those rules about the pool before anything renders, and prints them as `RULES` right
after `POOL`:

```text
RULES    451 of 457 pictures pass the rules checked before cutting
         another file of the same picture: 3 (the full-size file of the same picture plays instead) id-6c1f0e2a9b4d7e31, id-...
         screens and documents: 1 (a screenshot, a screen or a document is never a source) id-...
         held for review: 2 (a detector or you marked it never_auto; only your clearance lifts it) id-...
         decided while cutting: who sees it (...); look-alikes (...); capture spacing (...)
         not applied to a film you asked for: provenance (...); standing (...)
```

These are the run's own checks, called on the same banked facts, so the preview and the film
agree. It reads the pool's pictures from Immich first, like the film run does: one search call
per 1,000 pictures between the pool's first and last date, never one call per picture. Each picture
counts once, under the first rule that drops it. The ids are hashed the way
[`report`](../make/cli/report.md) hashes them: the terminal never prints a real one.

What it checks, in the run's order:

| Rule | Drops |
|---|---|
| hidden in Immich, a film this app made, long video | archived, locked or deleted pictures, uploaded memories, recordings over the source cap |
| another file of the same picture | the smaller copy (a shared album's downscale, a chat's re-send) |
| screens and documents | screenshots, screens, documents, by the document head, the screen head, the caption or a phone's screen size |
| held for review | a `never_auto` flag on the picture or its Live Photo clip, until you clear it |
| close-up of a face part, medical care, sheet of identical portraits | pictures that need an explanation |
| video frames miss the subject | a video whose sampled frames mostly miss the subject, unless starred |

Three rules depend on the shots around a picture or on a model reading, so they are only known
while cutting and are named without a count: **who sees it** (the reader checks each chosen shot's
caption for your sharing level; a detector hold keeps a picture out of shareable films),
**look-alikes** (a shot repeating one already in the cut) and **capture spacing** (two shots of
one moment within five minutes). Two rules do not apply to a film you asked for, and the block
says so: **provenance** (forwarded and saved pictures stay) and **standing** (a pool picture stands
on your subject whatever its score).

A picture `prepare` has not read yet has nothing for the rules to read, so it is not counted as
passing: the first line then reads "17 of 18 prepared pictures pass ...; 12 not prepared yet". The
run reads those pictures before applying the rules. There is no switch to turn a rule
off. Held pictures come back one at a time, when you clear them on the pool page.

With `--dry-run` the command stops after the trace and the rule preview. The model's answers are
banked in the store, so asking the same question twice does not ask the model twice. Translation
timing is on [Measure your setup](../better/measured.md).

## What it can read

A request only finds what the library already says. Captions name subjects and activities, Immich's
metadata names people, dates and places, and OCR names printed words. A concept none of them names
can't be found, however you phrase it.

- **Captions decide the subject.** If the captioner never writes your word, the pool comes back thin
  or empty. Company ("with kids") is read from captions too, not from the faces' ages.
- **Occasions need a date or a caption.** A wedding the captions never call a wedding can't be found;
  a birth works, dated by the people registry.
- **Words have several senses.** "Races" finds running races AND track days. Say which one you mean.
- **WordNet is the 2006 dictionary.** It has no "screenshot" or "app", and some first senses are
  odd ("dashboard" is a carriage's mud panel).
- **The model votes on some parts**: the main subject, the place, the kind of film. Three votes soften
  a bad answer; they don't remove it.
- **The editor still decides the film.** A list of one picture per person is cut to the film's
  length, so not every person is guaranteed a shot, and blurry pictures still lose to sharp ones.
- **Words are taken as they are.** "The city at night" doesn't find "a village street at night": a
  town or a street is not a city to the dictionary.
- **English reads best.** Other languages go through the model and can lose meaning.

Wrong results help: report them as below, and check the
[issue tracker](https://github.com/sam-dumont/immich-memories/issues) for what's known.

## When a result is bad

Mark it on the run, then paste the report into an issue:

```bash
immich-memories report <run-id> --wrong <asset-id> --wrong <asset-id> --missing "the red bike"
```

Each photo marked wrong gets the filter that let it into the pool and whether the editor picked
it. The missing words are checked against the run: did the reading keep them, were they offered
or picked as the subject, and does any caption in the pool say them.

In the web UI, open the film's run and use **Copy report**, or **Download report** for the ZIP
with the whole log. Same report, same redaction. A film made from the web UI is cut first, then
rendered as a run of its own: the report of either run carries your sentence.

The report carries the sentence, the trace, the translation as data (the same JSON `--ask-trace`
writes), the funnel, the rule preview, the editor's picks and the run's logs. Before anything is copied:

- IDs become hashes that only match inside that one report;
- the names of people the sentence linked become their roles ("the owner's son"), and a birth
  date the trace dated from becomes `[private]`;
- place names become "area A", and words read by OCR become "text-1", in your sentence too;
- captions stay out unless you pass `--include-flagged-captions`, and then only those of the
  photos you marked. Pictures never.

The rest of the report and its privacy rules: [report](../make/cli/report.md) and
[Privacy](../run/privacy.md#diagnostic-reports).
