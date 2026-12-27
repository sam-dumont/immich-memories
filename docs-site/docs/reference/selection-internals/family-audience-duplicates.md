---
title: Family, audience and duplicates
sidebar_position: 5
---

# Family, audience and duplicates

`generate --include` steers a new cut and goes through the checks on this page. A tick in the web UI's
pool saves an owner revision without scoring or choosing pictures again.

Once the draft is cut, a few passes make sure it's a film you'd show to the people you cut it for. Your partner, who is on 300
pictures of the month and starred in none, gets a shot. A picture the family-viewing gate refuses
leaves and another frame of the same moment takes its place, unless the refused picture was that
moment's favourite: then the whole moment goes and another moment gets the slot. Two near-identical photos of the same
sunset, or the same hiking trail filmed twice twenty minutes apart, become one. Then the finished
cut is checked against everything the passes promised.

Basic runs these passes with rules and the eight heads over the shared DINOv2 encoder, including
`screen`, `frame_kind` and `uncovered_person`. Marqo and Docling are off on Basic, so it sees less than
GPU and Full, which add both detectors and Laya over the selected shots' captions. No tier asks the
prose LLM to decide sharing.

## After the draft

The order, as `_select` in `structure/planner.py` runs it: draft and optional
refinement, family seats and owner includes, fit timing, sharing and duplicate review, finished-
cut check.

Each pass writes what it did to the run's attempt record, and `runs why <asset-id>` reads it back.

## The family seat

Shots follow favourites and stories, so someone photographed all month and starred in none of it can
end up in no shot. The seat fixes that on every tier (`structure/family_seat.py`).

- **Who is owed one.** A close family member (partner, child or parent, as confirmed in
  the people registry) on at least 20 of the period's pictures, or 5 % of them, and in none of its shots.
  Both numbers are fixed. Only
  pictures the film could show count: someone whose every picture is refused as a shot is owed
  nothing, and the record says so.
- **In a film about a person**, close family is relative to that person as well as to you: for example, in a film
  about a partner, their parents count too. The same set drives big
  stories, the duplicate review and the model polish.
- **Which frame.** Their best frame by standing, in the story that holds most of their pictures,
  that clears the story's standing bar and that no hold refuses. Equal standing favours your
  starred frame. If admission refuses it, the next eligible frame gets its chance.
- **Whose place.** Added when the film has a slot and the time for one more shot. Otherwise it
  replaces the weakest shot of that story, or else the film's weakest shot in a story that keeps
  another one. A favourite, another seat, or someone's only close-family shot is never displaced. In
  a film that shows every year, neither is a year's only shot, except by a frame of the same year.

The seat survives the passes after it. The duplicate review never removes a close family member's
only shot: of two look-alikes, the other one leaves, and a refill must still show them. When
everything has run, anyone who lost their only shot anyway (to the gate or the trim) is seated
again, through the same rules plus the gate's verdict on the new frame. The record names people by
relation only, before and after the review passes.

Setting roles takes five minutes: [Home and people](../../get-started/who-is-who.md).

## The family-viewing gate

These are cautious automatic defaults. They don't judge bodies, caregiving or what your household
considers private. Review the cut, and use per-picture decisions to set what may be shown.

Every shot gets one of four verdicts, and the strictest reading wins:

| Verdict | Meaning |
|---|---|
| `share` | eligible for Shareable under the automatic checks |
| `family_only` | eligible for Family under the automatic checks; held back from Shareable |
| `just_us` | a private moment of the household: only a just-us film plays it |
| `do_not_show` | leaves every film |

### Sharing levels

Each film is cut for one of three levels. You pick it per film (**Who may see it** in the web
brief, `generate --sharing`), and `defaults.sharing` is the default, `family` unless you change it.

| Level | Who watches | Plays |
|---|---|---|
| **Just us** (`just-us`) | the household | `share`, `family_only`, `just_us` |
| **Family** (`family`, the default) | grandparents, siblings, the group chat | `share`, `family_only` |
| **Shareable** (`shareable`) | anyone | `share` only, with `strict_sharing` |

A caption that explicitly describes a person wearing only underwear holds the picture to
**Just us**. Swimwear and babies
in nappies are separate; an uncovered-person flag alone does not identify underwear. A Basic run
without that caption cannot make this distinction. Use **Never use** for a picture you want out
of every future film, or clear its hold yourself after reviewing it.

The attempt's `request` records the level, `runs show` and `runs story` print it (`Sharing: family`),
and `runs why` reads the gate's verdicts against it.

A shot that leaves is replaced from its own moment first, then from a moment of the same story the
film doesn't show yet, then, once its own story has nothing left, from another story's moment that
never took a slot (in the planner's own funding order), never within five minutes of a shot of
the same moment, and each replacement is judged by the same gate before it takes the slot. When
every offer is refused, the slot stays empty.

A moment you starred something in is only ever shown by a favourite. If the gate holds that
favourite (or every favourite of it, when you starred two), no plain frame of the same moment
stands in: the moment is dropped and the slot goes to a moment the story doesn't show yet. With two
favourites and one held, the other one plays. The same rule applies to every later refill: the
duplicate review, the family seat and the polish.

Each shot is checked in this order: source eligibility, then owner clearance or an existing hold,
then the tier's own audience evidence, then the strictest verdict wins, and the film keeps or
replaces the shot at the sharing level you chose.

**On GPU and Full**, the `nsfw_marqo` detector on the still, on up to eight frames spread
across a video, and on a Live Photo's clip; the `uncovered_person` head as a second opinion; and the
exposure chain: a five-minute capture run is held whole when at least half of it and at least three
of its captures are flagged (`audience/exposure_chains.py`). All of these give `family_only`.
Nothing a later reading says lifts a detector's hold. The holds live in the store's audience bank
(`audience_holds`), one per picture and per source: a detector's or a rule's is permanent, a text
reading's lasts as long as the audience prompt it answered. Only you lift one, one picture at a time, after
looking at it (see [Your word on a picture](#your-word-on-a-picture)). A false positive costs a shot
in a wider film; a false negative puts the wrong picture in front of the wrong people.

**On Basic**, the answer is `family_only` for every
shot, with the finding that holds it: the heads can't see the private moments only a written
description names. So a just-us and a family film on Basic are the same film, and what leaves them
is what the carrier rules catch. A shareable film is the one exception, under `strict_sharing` (on by
default): a shot is `share` when its evidence is clean, which means all of these:
- every member has clean exposure evidence: a negative Marqo answer, or the complete cheap-head evidence described below;
- `uncovered_person` didn't say yes;
- no enabled document detector objected;
- the venue head didn't place it in a bedroom, a medical room or another private facility;
- no flag of any kind is on it;
- no flagged capture run surrounds it.

For the cheap-head route, `uncovered_person` and `screen` must both say no, and `frame_kind` must name a people moment, scenery, a meaningful record or an everyday object.

Anything else stays `family_only` and leaves the shareable film (`clean_evidence` in
`audience/tiers.py`). A private moment that no detector sees and no caption names can
still pass. Captions and Laya add an activity check, but cannot guarantee that every private
moment is recognised.

A Live Photo's clip is judged apart from its still. In a shareable film, a Live Photo whose clip no detector read plays as its still (Basic reads no clips, so there it is every one); family films keep the motion.

**On GPU and Full**, Laya answers the activity question from each shot's caption, acquired when
needed and then banked. This works with either reader: a prose LLM is never asked about sharing.
- Four findings are a household's private moments and give `just_us`: breastfeeding, bathing,
  toileting or changing, and intimate hygiene. They play in a just-us film automatically.
- Four give `do_not_show` and never play at any level: a graphic medical procedure, an identifying
  record, sexual content, and an adult changing.

The v17 checks (`audience-evidence-v17-every-finding-needs-its-activity`) hold a finding only when
the caption states the activity: a pool or the sea is never a bath, a race bib never an identifying
record. A detector or exposure flag holds the shot without a further model question. A missing
caption or missing Laya answer stays `family_only`; nothing falls back to the prose reader.

**Laya** is a 0.4B local text classifier reading the compact caption. GPU and Full enable it
automatically. `immich-memories models fetch --laya` downloads the pinned checkpoint for the
platform; see [Laya setup](../llm-providers.md#the-laya-audience-pre-screen) for the runtime.
It runs on the GPU rules route too, without a polish step. Detector and owner holds still apply.

Cached Laya answers belong to the checkpoint's file contents, runtime and threshold. Changing
any of those makes the next cut read the captions again. Existing detector, owner and private
activity holds still apply; a new checkpoint cannot silently clear a previous hold.

Detector and exposure holds apply to shareable films even with
**`advanced.editorial.strict_sharing: false`**: a caption cannot clear them. Your explicit
clearance on a picture can lift a hold. `strict_sharing` (on by default) also allows the Basic
clean-evidence `share` above; turning it off removes that route. Just-us and family films don't read it.

**The review list.** Every run keeps, in its attempt record, the shots whose exposure probability
sits between 0.2 and 0.5 that nothing else already holds.
Nothing in the cut changes. The run summary prints the count, and `runs why` shows the note.

## Your word on a picture

These decisions govern automatic selection. Editing a saved cut is a separate owner revision: its
pictures follow your review choices, as long as they can be rendered.

You answer a hold per picture, in the media pool or with `pictures` in the CLI.
The walkthrough with screenshots is on [Edit the cut](../../how-it-chooses/overrule-it.md#your-word-on-a-picture). The
rules:

- **Clear hold** is offered where something holds the picture: a detector flagged it or its Live
  clip, or an earlier cut banked a hold (a caption that names a private moment, most of its capture
  run flagged). You clear it for a level: just us (`just_us`), family (`family_only`, the default) or
  anyone (`share`). A cleared unit gets that verdict in `AudienceGate.verdict_of` before any check
  runs, on every tier, and no banked hold or earlier refusal within that level comes back. A unit is
  cleared only when you cleared every picture it shows, at the strictest of their levels. A carrier
  rule still refuses first.
- **Never use** writes `never_auto`: the picture stays evidence that its moment happened and is
  never an automatic carrier. An explicit web pool tick can include it in a saved revision; that does not erase the persistent decision.
- **Undo** forgets the decision, and the banked holds apply again, since clearing never deleted them.

Nothing clears a hold by itself: no reading, no model, no bulk action. The decisions are
`source='owner'` rows in the library's annotation store (`store/owner_decisions.py`), one per
picture, so they last across runs and scopes. The latest decision replaces the earlier one, whether set in the web page or CLI. They stay off the line a reader sees, so a decision re-asks no reading. `runs why ASSET_ID`
prints yours last.

## Duplicates

Sameness is decided in four places, from Immich's own metadata (checksums, file names, capture times, stacks) and what ingest banked (the preview hash and the scene print).
No tier asks a model to compare two pictures.

1. **Copies, at the source.** Three folds run before the editor sees the pool, in this order.
   - *Same bytes* (`corpus/exact_copies.py`). Files with an equal SHA-1 and the same kind are one picture:
     your partner's phone uploaded it as well, or a second account of a `generate --accounts` run
     holds it. A Live Photo copy stands for it before a plain one, then a starred copy, then the
     primary account's, then the smallest (owner id, asset id). A video whose bytes are a Live
     Photo's own motion folds into that Live Photo. A star on any copy stars the kept one, and an
     `--include` or `--exclude` naming a folded copy names the kept one.
   - *Same picture, other file* (`corpus/picture_copies.py`). A shared album carries no originals, so a
     curated shot arrives twice: the camera's file and a ~2048 px downscale. An iOS edit arrives
     twice too: Immich has no replace endpoint, so the edit lands next to the original. Files with
     the same file-name stem, kind and capture instant (EXIF's own, to the millisecond) are one
     picture, and where EXIF carries a camera model it has to match as well. So is a file
     forwarded back under a UUID name on the same second, when both cached previews sit within 2
     bits (a received batch shares a second too, so the pixels have to agree; burst frames hash
     alike, so the name has to say it was forwarded). A file under half the pixels of the group's
     largest is a shared-album downscale and never plays; among the rest, the newest
     `fileModifiedAt` plays, then the higher asset id on an exact tie. A star, the people
     recognised on any file, and an `--include` or `--exclude` naming any file carry to the kept
     one. The others are left out as "another file of the same picture".
   - *Immich stacks* (`corpus/stacks.py`). `GET /stacks` is read once per account per run. Every member
     of a stack is left out as "another file of the same stack" and the stack's primary (the top
     picture) plays; a star on any member stars the primary. Only the star moves: people stay on
     the file they were tagged on, and an `--include` naming a member does not carry to the
     primary. A member whose primary is outside the pool stays a
     candidate. The read needs `stack.read`; a key without it, or a server with no stacks
     endpoint, logs one warning per account and the run folds no stacks.
2. **Bursts, before the editor.** Photos within 300 s of each other
   **and** within 8 bits on a preview hash are one burst; the
   favourite survives it, else the best frame. A photo with no hash is kept.
3. **Inside a story, while the cut is built.** A 10-bit hash check against the shots around it (see
   [Picking each shot](./picking-shots.md#what-a-frame-must-pass)). A further frame of a moment the
   story already shows (depth, spent only when the film is still short) also has to clear the
   finished-cut's own scene print check below: a frame that would only be removed there is never
   added here either.
4. **Over the finished cut** (`review_cut_by_cached_hashes`):
   - a preview hash within 6 bits, inside the same story or the same day. More than 10 minutes apart
     the scene print below has to agree too, at a cosine of 0.90: the hash is only light and dark, and two different
     views under one grey sky share it. Without a scene print the hash decides alone;
   - a scene print (the pooled DINOv2 vector of the preview, banked in `scene-prints.sqlite`) at a
     cosine of 0.65 or more, within 14 days, across stories. That catches the same trail at dusk
     shot twice from different spots, which produces different hashes. On one day it only counts inside
     one moment (10 minutes): a scene print says what kind of scene a picture is, and a concert or
     a wedding is one kind all day, so two sets hours apart are two moments of the event, not a
     repeat, starred or not. On different days two favourites are the same scene only within 2 days
     of each other: the same pose in the same place on consecutive days is one moment you starred
     twice, and further apart it is two moments.

A film about one event (a special day, or an album of one day or two in a row) asks less of its
favourites: two of them are a repeat only when they are the same picture, a thumbhash that looks the
same within 5 minutes (`own_pictures` in `planning/event_shots.py`). Its length counts them by the
same answer.

Which frame stays: one passed with `generate --include`, then the favourite, then the one that moves (a video before a Live
Photo), then a close family member's only shot, then (between two favourites) the one with more
faces Immich found and then the sharper, then the earlier one. A moving frame is never a
repeat of a still. A scene repeat leaves even when no distinct replacement remains and the film
is short of its requested duration. Its slot goes to an eligible refill when there is one.
When the review leaves the film more than 15% short of its length, each slot it emptied is offered
once more, to further frames of the same story (`structure/freed_slots.py`): five minutes from every
shot, through the same gates, and nothing the review would call a repeat. A film about one event is
offered them until it reaches its length, since that length counts only shots it can find. A person
film skips this, since it never shows a second frame of a moment.
In a film that shows every year, a repeat that is a year's only shot leaves only for another picture
of that year; without one the film can hold, it stays, starred twin or not. Apart from that, a starred
twin stays unreplaced only when the film would otherwise hold no shot at all, the only point where it
makes no film. The record names each such pair under `collapsed_favourites`. Every
replacement passes the family-viewing gate first. The `final_duplicate_review` record lists each
removal, the distance or cosine behind it, and who kept the slot.

## The finished-cut check

Each pass keeps its promise when it runs, and a later pass can undo it without knowing. So after
the last pass the cut is read once against all of them (`structure/cut_invariants.py`):

1. every close family member the seat owes a shot has one, or the seat recorded why not;
2. no non-favourite carries a moment whose favourite could have carried it (a favourite folded into
   its starred twin counts as shown by the twin);
3. in a film split into years or ranges, every one with a story has a shot;
4. a Live Photo whose clip lasts at least 2.5 s and measured at least 1.5 with its subject in frame
   plays as motion;
5. nothing a carrier rule or the gate refuses, and nothing the gate never judged, is in the cut;
6. the cut is in capture order.

It changes nothing and asks nothing. Each broken promise is a warning in the log, naming the pass
that last touched the picture, and a row in the run record. `runs show` prints the count. The draft a
model refines is checked the same way, but what only the draft broke is a line in the log, not a
warning of the run.
