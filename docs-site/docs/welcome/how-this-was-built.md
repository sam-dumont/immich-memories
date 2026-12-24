---
title: How this was built
description: Ten months of building Immich Memories, the experiments that failed, and why the product took its current shape.
---

# How this was built

This is the project's history up to the 1.0.0 release, in late October 2026. It includes retired tools, failed experiments and measurements from those versions. For the current product, start with [what it does](./introduction.mdx); for the current code, see [the architecture](../contribute/architecture.md).

> "what was supposed to be a weekend project became a 9 month constant refactor but I’m getting where
> I want"

That's me, on September 28, 2026. Cutting 30 pictures out of 400 into a film sounds
like a weekend of Python around FFmpeg and a model. It took nine months, three web UIs, four
assembly engines, four music backends, a pile of trained models that mostly got thrown away, and two
AIs writing the code. A year holds
tens of thousands of pictures, choosing them is editing (not ranking), it has to run on the box that
already runs Immich, and the default path has to keep the library local.

This page is the short version, in order. Every quote is mine unless it says otherwise, copied from
the project's own logs.

## December 2025: a film of my son's first year

It started in French, in a chat with Claude, three days before the new year: "je voudrais créer une
vidéo souvenir des VIDÉOS de mon fils". Videos only, reusable every year. By the end of that chat
there was a plan (Streamlit for a UI, MoviePy for the cut, face recognition for the people), and on
December 29 the first day of code produced 22 commits: the pipeline, four hardware encoders,
Kubernetes and Terraform, and music ducking. It looked almost done. It wasn't.

## January to March: FFmpeg

The films stuttered: a clip would jump back a few frames at every transition. A few weeks in, I
found the cause by comparing frames by hand, "OKAY I FOUND SOMETHING, look at this clio: image 1 =
last frame of the trimmed clip, image 2 first frame of transition". The same source frame, encoded
by two different FFmpeg processes, comes out different. Knowing that took a day; fixing it took
until early March.

In between, a debug log grew to 27 GB ("I AM GOING MAD, my laptop is FULL FULL FULL FULL I CANNOT FIND
WHY THE DRIVE IS FILLING UP !!!") and nothing got committed for 56 days. When I came back, the
assembly went through its last versions in one afternoon: the concat demuxer garbled the video, MPEG-TS
dropped two frames at every join, the concat filter kept the stutter, and one long crossfade chain
over twelve 4K clips was perfect until "the RAM EATS EVERYTHING, SWAP, FILLS THE DISK". Crossfading
in chunks of four clips peaked at 2.2 GB. "OH YES IT'S PER-FECT". Three weeks later that engine was
replaced too, by a streaming one built to stay around 550 MB at 4K: "WHAT WE SHOULD HAVE IS MAX 2GB
(go for 4GB) for FFMPEG, which means STREAMING".

## The music, round one

Music had one rule from day one: "So it has to be very cheap like less than a dollar". No commercial
API came close, so it became MusicGen on the 8 GB card in my cluster, as its own service, at 2 to 4
minutes per 30 seconds of music. The songs were fine and the joins were not: "the transition between
scenes can be 'felt' (beat unaligned etc)".

ACE-Step replaced it in March, and sounded like a keyboard demo: "why ALWAYS futurebass ?", then "still
very MIDI. I thought we fixed this by using the 1.7b model". To get the better model to load, the
server had to be told the 8 GB card had 20 GB. What finally fixed the sound was the prompt, not the
model: with a generic prompt, "oh wow the AUDIO SUCKS !"; with the key, the tempo and the instruments
spelled out, "OH WOW THIS IS AMAZING :-o THE SOUND IS INSANE".

It came back in August, at 108 GB of memory for one song ("but wait 108 GB OF RAM ????", fixed to
1.2 GB idle), and again in a listening test: "it feels like a compressed old school video game music,
too "plastic"", and "black metal is VERY BAD". By September the default was a set of hand-picked bundled
tracks, and generated music is an add-on.

## The gates, and what they bred

Getting ready for the first public release, I found mypy errors parked behind
`continue-on-error`: "NO NO THE APPROACH IS TO FIX ALL ! I am releasing this for the first time it
needs to be clean". The next day the gates went in: security scanners, complexity limits, dead-code
detection, and a 500-line cap per file.

The cap worked the way caps work: every time a file got too long, the answer was another mixin. A
week later a skeptic review graded the code B-, with 23 mixins, 11 of them on the video assembler. The
refactor that followed touched 267 files, took the mixins to zero and moved the cap to 800 lines. The
gates are still what keeps two AIs writing code from making a mess, and they are why this codebase
still reads like one.

## Photos, and bugs you can count

In March I gave in: "I know I'm getting into slurm coding mode but _WE SHOULD_ support plain
photos. I KNOW I KNOW I KNOW I'M FEATURE CREEPING". Photos needed Ken Burns moves (I pasted the
Wikipedia article in), HDR that didn't come out red, and a pool where photos and videos compete. A
2023 film had no pictures before May until they shared one pool.

A few of the bugs from those weeks, because the numbers say more than a description:

- Immich's width and height were never read, so **0 of 1,100** pictures survived the resolution
  filter. After the fix, 985.
- The scoring weights added up to **1.15**, and the language model was *lowering* scores: a clip it
  never looked at scored 0.98, a favourite it did look at 0.47.
- A title's "black" background came out **green**, because in YUV, black with U and V at zero is
  green. "NOOO STILL GREEN !!!!!", then "NO GREEN. PER-FECT !".
- A full-year film had **zero clips**: a transition allowance of 12 × 2 s × 1.3 = 31.2 s came out of a
  26 s budget.
- Audio drifted out of sync from five causes at once: duplicated crossfade audio, a rounding of
  0.017 s per clip (**1.19 s** over 70 clips), loudness normalisation eating 35 ms a clip, a double AAC
  encode, and a 64 KB pipe that deadlocked the encoder. It took a week: "I was working on a very difficult PR and
  it's now done".

## Three web UIs

The first UI was Streamlit, and it died of silent crash loops in February. NiceGUI replaced it and
brought its own problems ("since we moved from streamlit to nicegui it's issues after issues after
issues..."), and was reskinned twice on Immich's own design. It lasted until late September:
"the more time passes the less I like it it’s clunky and a bit old school" (that one I wrote to
Codex). The third, the SvelteKit client you use now, replaced it in
one pull request in late September.

## April: a finish line, then nothing

April 8 was the biggest release day of the first era: nine pull requests, five patch builds, 26
issues opened and closed in one sitting, 3,902 tests. Two days later came the last commit. Then
nothing for 127 days.

Not quite nothing: the nightly scheduler kept running. When I came back in August it had tried 96
times, failed 79, and reported 12 fake successes that handed back the previous run's file. "oh wow I
did not even see that it was generating all this !!!"

## August: from scores to an edit

The relaunch opened with a speech detector (picked by a research survey) that heard nothing in a
toddler shouting, because a phone's noise suppression leaves almost no energy below 300 Hz: "no no I
think you're using it wrong or missing something. this is not possible to have a specialized model be
SO BAD." Then CI collapsed: "EVERY CICD job fails because one job getting error 137". Two memory leaks
stacked on each other, 22 GB down to 868 MB once found.

The selection at that point was a scorer: every picture got a number, and the film took the best
numbers. Nobody had set a temperature on the model calls, so a whole sheet could be culled by a dice
roll. Asked whether it would show a picture to someone else, the model kept 36 of 36, a washing
machine included. After 51 builds in three days of tuning, the scorer dropped a photo of a positive
pregnancy test, in a film about my son's first year, because it scored 0.455 against a 0.53 bar. "pic
7 is one of the most important one ever : positive pregnancy test". The ruling that followed threw
scoring out:

> "ANY PICTURE IN THIS SHOULD BE ABLE, IN ITSELF, TO BE ON THE MEMORY."

I studied photography, and that is how a photographer edits: cull, group, pick, sequence. Selection
became an edit.

## Training models, and throwing them away

The plan was a large vision model doing everything. It could classify a picture but not rank pictures
against each other (0 of 12 when asked which picture was the peak), and comparing a year's pictures in pairs
cost about 8 hours. So I tried to train smaller ones:

- Flipping one worked example in a prompt took a 2B model from 0 positive verdicts in 119 pictures to 107 in
  107. Those counts describe its answers, not accuracy. It wasn't reading the picture; it was copying the example.
- A distilled 0.5B describer looked great until it turned out human captions had leaked into its
  validation set.
- Small classification heads on a frozen picture encoder trained cleanly and then failed their own
  bar: 96.76% at 70.88% coverage, against 97% at 85%.
- The last one, Laya, took about 34 hours, 18 GPU hours and 27,318 calls to a 30B model to label its
  data. A free rule over facts already stored beat it: 0.821 against its 0.745. "analyze this disaster
  and understand what can be salvaged".

What survived at that point was small: one frozen encoder with a few heads on the CPU, a caption model, and Laya as an
off-by-default pre-screen. And one rule for all of it: "we can't say 'you need to train your own model
for hours' it has to be an option for enthusiasts".

## September: pixels to text, days to stories

A cut built only from text already banked about each picture reached 22 of 30 graded
days, against 18 for the version that looked at the pixels again, at half the cost. The direction became: look at pictures once, cheaply, then let the edit read the banked text.

A few days later three rules I had already ruled on broke again in one night, and a month I had graded
"perfect" came back as one picture per day: "Respectfully […] This was litigated weeks ago". The fix
was to stop coding, write the pipeline out in plain words, and move the weight from
days to stories that span days: a holiday, a festival, a week away. Graded films went from 23 good and
8 bad to 27 good and 1 bad, and the old clip scorer was deleted: 47,528 lines in one pull request.

The bugs got stranger as the data got real:

- Geotagging old photos put 46 of them in the wrong village because of a name printed on a
  cheesemaker's apron, pinned a mountain to Manhattan, and placed 1,616 forwarded WhatsApp pictures
  where I was standing. 1,667 writes were rolled back, and what I typed next doesn't belong in
  the docs.
- A medical-content rule refused 1,445 pictures because the pipeline's own tag for Live Photos says a
  still "stitches" to a clip. It surfaced because a relative who is in a lot of my pictures had
  vanished from a film.
- The Immich client had only ever seen 500 of 2,601 people.
- A hardware check initialised the GPU encoder and the real render never did, and the image shipped
  no GPU drivers at all. Films went from about 280 MB a minute to 12 once both were fixed.

## Not overfitting to my own library

The hardest discipline was not making the product work for me only. The rulings kept coming:

- "No no no you're overfitting. You should not say explicit number of moments"
- "Be careful not to overfit! It needs to work for any library and content"
- Codex, caught choosing the pictures itself instead of the product doing it: "IF I DID NOT CAUGHT YOU I
  WOULD HAVE THOUGHT THE PRODUCT WORKS"
- "we’re entering over fitting territory on my own library. A person without kids but dog owner or
  horse rider"
- And for the free-text memories, fresh prompts every round with the expected result written down
  first, until: "we stop overfitting now", and a few days later, "the design is finally behaving like
  it should".

## A model first, then the NAS

Running on my Mac was easy. A launch audit in September found that a stranger following the docs
could not finish a first cut: "running on docker compose / nas (what 99% of people will do) is
currently not ready for prime time". That turned into `models fetch`, an inference service modelled
on Immich's own machine-learning container, and a matrix of real installs.

Then someone
rendered a 75-minute film on a two-core Synology with no model at all. A wrong check marked it failed
after 25 hours (the file was fine), and they still wrote it was "genuinely impressive how well it
handles transitions between clips" and "feels smooth and well-paced even with zero LLM involvement,
purely metadata-driven."

Four days later a 10-minute year written by the model failed after 31 minutes and 270 calls, with no
film, while the rules alone cut complete 10-minute years in 14 to 82 seconds. "Okay good honestly this
is the best case : degraded mode is good enough and only improved by the models." The plain NAS became
the product and the model a polish on its draft: "just remove the 30B. The gain is so low that it makes
no sense to recommend that." The verdict on the NAS-only films a few days later: "the results on nas
only is excellent considering it does not look at the pictures".

## Stop refining, then ship

By late September there were more open pull requests than anyone could review by hand. The rule
that followed wasn't a freeze: land what's already open, fix anything touching performance or
security right now, and turn everything else into a scoped GitHub issue instead of a new PR.
Multi-account support (one
film built from two Immich accounts on the same server) closed under that rule the same day the
rule was issued.

Then the project set itself a harder bar than "it looks right": films rendered start to finish on
the real NAS, a physical Mac and a Kubernetes GPU box, not a selection comparison on prepared data.
The first pass came back three working out of nine. That got ruled a blocker, not a target, and
grew to fifteen successful films across five lanes before anything else was allowed to move. What
closed it was unglamorous: a NumPy thread pool fighting itself on an older Quadro T1000 (4.7x
faster, no new hardware), a NAS memory ceiling hit by preview images nobody released after
selection, and title rendering on NAS cut from 180 seconds to 13 by swapping its software fallback
for something built for that CPU.

October 1 and 2 ran without a single Claude session: every pull request in that window came out
of Codex alone, 118 of them. Two threads mattered. One took the render engine apart for speed once
the hardware gate was clear, 4K HDR assembly and trip
maps both closing with wall-time cuts of 40-51% on a 14.5 s fixture and 62-72% on a 68.5 s one, measured
separately on both Macs and two older Linux GPUs, a ten-year-old GTX 1070 and a Quadro T1000, with
the report explicit about what it didn't prove
(different fixture lengths, gains that don't add up across components). The other was nine audit
agents going over all 103 public pages, every CLI example checked
against the real `--help` output, every config key checked against the actual schema, a disposable
Postgres cluster used to test backup and restore for real. It came back with 256 findings, 5 of
them release blockers, and landed as one change: least-privilege API keys,
forwarded-header rejection, session invalidation on sign-out, and a public-docs voice pass. The
docs now say plainly the product assumes nothing about family shape. It was written by one
household's worth of assumptions, and it needs people outside that household to say where it's
wrong.

## The day the cut mattered, not just the choice

On October 3 I watched my own rendered films and found the selection right and the editing wrong:
a bike race's finish line played only the empty road before the riders arrived, and a joke on a
walk got cut mid-breath, dropping the punchline. Claude traced both to one commit three weeks
earlier,
deleting the code that chose *where
inside a clip* to start playing. The story-first rewrite had replaced the old scorer, and nothing
called that code anymore, which was true and also missed the point: nobody had picked the job
back up. The fix reads
a clip's own loudness and speech once, by byte range, and prefers a motion peak, then a loud
moment starting 1.5 seconds early, then the stretch with the most speech. On the NAS, cold, 15
clips took 18.3 seconds total, 0.46-2.6 seconds each; a 36-second 4K60 clip took 6. Measured
before and after, the finish line's riders moved from "0-6 s, empty road" to the 14-to-32-second
window they're actually in frame. It shipped with a sibling fix for
conversations that stayed intact unless a full second of quiet separated them.

That evening I finally let the thing I'd been putting off actually run:
30 real free-text requests rendered
through both the plain and the full selection tier, 60 outcomes, on one shared cache so the only
variable was the tier. Codex ran it overnight and logged every defect rather than fixing anything
live, exactly as asked. The worst one: a people filter that checked "are these people somewhere in
this 90-minute episode" instead of "are these people in *this picture*", which is how a waterfall,
a food photo and a document with readable text ended up in a film gated on two named people. Of
162 candidate pictures for that request, only 41 actually satisfied it. My ruling on reading
that was the same one I've made before about scoring: better lose a good picture than keep a wrong
one. Six more defects followed in the same list: FULL-tier titles dropping the year on six cases,
English headlines surviving inside French films, long place names clipped on portrait map cards,
a stripped Greek administrative label left in the wrong grammatical case, audio peaking above full
scale with silent gaps at music seams, and `has_music` dead since the same commit that broke the
cut. I drew the release line that morning: only what a rendered film actually shows has to be right
before anyone outside my house sees it. Translation of the UI and the CLI became its own set of
issues, filed on purpose, not blockers, because fixing forever is also a way of never shipping.

Every one of those fixes went through an Opus review before it counted as done, and in 8 of the 9
film-defect PRs that review caught something real. The people filter took four rounds. Round one: the
new safety check compared display names against the fetch's resolved face IDs, which would have
flagged every picture in good films made with saved groups or ID-based people, a false alarm, not
the bug it was meant to catch. Round two: dropping a picture after the film's timeline was locked
made the renderer refuse the whole film. Round three: a re-plan could pick a violating picture the
first pass hadn't. The final design applies the rule to the whole pool before planning starts. The
audio fix looked done until review found
its own silence trim cutting every generated track at its *first* internal pause, not the dead air
at the seams: a 9.6-second block with a half-second pause inside it came out at 2.22 seconds
instead of 5.80. The map-label fix shrank long place names to fit a portrait card, then its own
reviewer found the first version was dropping whole words at some widths instead of just shrinking
them. None of those three showed up in the green test suite the fixer had already run.

In parallel, a second session ran the actual install gate: NAS on Compose, Kubernetes and
a Mac, each following only the public docs. What failed became an issue and a fix: the wheel
shipped without its web fonts, a setup-builder config the app itself rejected,
cancelled renders stuck showing "Running" forever. A dev rehearsal built from the fixed
main was published and verified. Midway through, a one-line tag used for an internal dry run
quietly broke every version computation on `main`; the install-gate session and
the film-fixer session found it independently within the hour and coordinated over a single
message instead of shipping two competing fixes. By the afternoon of October 4, main carried every
fix from the defect list and the install gate, and the campaign resumed on the fixed code to check
its own worst finding: the same people-filter request that had matched 41 of 162 pictures on the
old build matched 88 of 88 on the new one.

## Two defects, one bug, and a line in the sand

Reading the campaign's actual rendered films, not just its logs, found one more thing the
selection checks couldn't see: a title model free to invent a relationship nobody had claimed. Given
only a birth date and an age, it filled the gap with the likeliest story and called a close family
friend someone's child. The fix made the title model state only what the household's own records
actually say, and nothing it doesn't.

The sharper bug looked like two separate problems until I read them side by side. One film buried
43% of its length in near-identical frames of a single photo pile it had already shown once. Another,
from a day with plenty of real footage to choose from, stayed capped at a flat 30 seconds like it had
nothing left to say. Both came out of the same step: a pass that tops up a thin moment with more
material, counting how many pictures it had added instead of how many seconds, with no limit on
repeating the same shot. Fixed, it counts distinct shots and real seconds, and a film is now allowed
to come out honestly short when the material actually runs out, with one line in the log saying so
instead of papering over it.

That fix landed, and so did the ruling that closed the list: fix it now only if it breaks something,
a crash, a wrong or unsafe video, a privacy problem; everything else becomes an issue for later. Nine
months of "just one more pass" needed exactly one sentence to end: *polish gets after release, or we
never stop*.

## What actually works, checked

The first pass at "is everything working" was an inventory, not a test: of 165 advertised features,
78 had evidence they worked, 21 hadn't been touched in a while, and 61 had never been exercised for
real at all. I called that out, and the next pass ran every row for real, on my own library, on the
exact code about to be tagged: 246 checks, every film type, the web app driven in a browser, two
full 4K renders with music, an upload back to Immich. 181 came back right. 8 were broken and 27
gave the wrong output, including a config error that printed every secret in the file and a
`--photo-duration` flag that did nothing at all, all with 12,000 green tests behind them. The
security problem and every broken or wrong flow outside the experimental free-text feature got fixed, or ruled expected,
before the tag. The lesson went into the backlog too: tests that check each advertised feature's real
output, not just the functions underneath it.

The sharpest finding had nothing to do with video: the scheduler. The automation that's supposed to
make a film every week on its own hadn't had a real run on my own Mac since August, switched off
after it was caught running from a stale copy of the code during two unrelated crashes. Linux's
version of the same job had never been tried even once. Both got run for real before anything shipped.

One advertised gap got closed properly instead of papered over: nothing had ever caught a finger
over the lens. The project's own rule is that a trained model only ever learns from public pictures,
never the library it runs on, so the fix trains on public "finger over the camera" photo sets instead
of mine. Tested read-only against real footage, it still isn't accurate enough to drop a shot on its
own say, so it ships as a warning, not a verdict: a flagged shot loses only to a clean version of the
same moment, and a favourite still wins outright regardless.

Even this page went through its own round: an early rewrite of the whole docs set still reads like a
build log, commit numbers and dates on a page a stranger reads before deciding whether to install
anything. The fix was the same discipline as everywhere else in this project: every page answers the
one question its own reader actually has, and this is the one page that gets to keep its dates.

That round of fixes, and the one before it, became **1.0.0-rc.1**, the project's first public release
candidate.

## Release candidates: install what is about to ship

The first candidate was followed by seven more. The awkward part was getting the installed product
to match the checkout that had passed its tests. One Python matrix said “3.11” on the job while
`uv` actually ran 3.12. A successful test under the wrong interpreter proves very little.

By rc.8 I wanted the candidate frozen before another round of installation tests: two native Macs,
Linux Compose, a Synology NAS over SSH, and Kubernetes with a GPU. The final source replay used the
same wheel on all five routes, with existing dependencies where the report said warm upgrade. That
was source acceptance. The release workflow then built, checked and signed the public artifacts.
Those are two different claims, and both need evidence.

One old audio bug made the point nicely. At 30 fps, a quarter-second video fade is seven frames:
0.233333 seconds. The audio still overlapped a full quarter second. That tiny disagreement took 800
extra samples at every join and could put the sound more than a second ahead by the end of a film.
The fix gave both tracks the same duration. A test film with 40 flashes and beeps then held between
14.0 and 14.7 ms of offset, instead of drifting farther apart with every fade.

The release also had to survive the boring end of a real night: title the film with the right year,
upload it, and send a link that opens outside the cluster. A birthday recap means birthday to birthday;
earlier birthdays belong to an explicit compilation. An internal service address is useful to a pod
and useless in a notification on my phone.

Deployment still found something the generated manifests could not test: my older custom health
probe. It called an endpoint that rejected the pod's Host header. The dedicated liveness and readiness
endpoints were already in the shipped examples. My deployment needed to use them, and the upgrade
docs needed to say so. The first automatic film after the upgrade uploaded successfully, with its
public link and notification checked against the delivered file.

## From rc.10 to 1.0.0

rc.9 and rc.10 went out on October 9 and 14. After rc.10 the rule changed: every known bug ships
fixed in 1.0.0, and 1.0.1 is only for what slips through. That made the last nine days a cleanup
pass, not a feature push.

- **The cleanup itself.** `analysis/` was one flat folder of 229 modules, 146 of them named
  `editorial_*`. On October 15 it became 18 packages, one per stage, each importing only the stages
  below it, and 173 imports of another module's private names went to zero. The same day, sign-in
  went on by default (a request naming `localhost` used to reach an open server on the LAN), the
  four tier knobs became one `tier` setting, and the internal tuning keys left the documented config.
- **Music.** The bundled tracks became a library fetched and pinned by checksum like the model
  files, grew to 40 tracks, then to 76 after a blind listening batch of 76 takes rated per mood and
  style. The current library, music-v5, is 79 tracks made with ACE Music V1 Flash, 30 of them about 4 minutes long. Generated music now comes only from the XL model: a host that can't hold it plays the
  library instead of a worse model.
- **Rendering.** Films render at 30 fps unless most of the footage is faster. On the render worker
  and on a Mac, a clip now stays in GPU memory from decode through scaling and the blur fill, and
  tone mapping, transitions and photo moves run there too.
- **People.** Immich retires a person's id when you merge two records of them. Every film naming
  that person then came back "nothing worth a film", and the next scan gave them a second entry. The
  app now follows them to the new id by itself, and the family tree suggests the relationships it
  implies.
- **Models going away.** With the reader's host switched off, a film ended 23 minutes into
  selection on a connection error. Now the run gives up on a reader once, says so in one line, and
  ships the rules draft: the same film a NAS without a model makes.

The last change was for my own cluster: a film asked for by hand through the trigger now skips the
daily cooldown and no longer pushes back the scheduled one.

## Ten months at a glance

| Period | What changed |
|---|---|
| December 2025 | A birthday recap became a project. |
| January 2026 | Frame comparisons exposed the FFmpeg stutter. |
| March 2026 | Streaming assembly, photos and code quality gates. |
| April 2026 | A burst of work, then a long pause. |
| August 2026 | Selection became an edit; model experiments got tested and discarded. |
| September 2026 | Stories replaced day quotas, the plain NAS became the baseline, and the third web UI arrived. |
| Late September - early October 2026 | Launch triage, a real-hardware control gate, a render-speed pass and a 256-finding docs audit, then a strict people filter and a restored in-clip cut. |
| Early October 2026 | A feature-by-feature check of everything the docs advertise, a finger-over-lens warning trained only on public photos, and a rewrite of these docs: **1.0.0-rc.1**. |
| October 7–9, 2026 | Five routes on the frozen rc.8 source, a clapper test for accumulated audio drift, public delivery links and a production upgrade. |
| October 9–23, 2026 | rc.9 and rc.10, then the 1.0.0 cleanup: sign-in on by default, one tier setting, a music library pinned like the models, frames kept on the GPU, faces that follow Immich's merges, and runs that finish when a model goes away. |

## See what sticks, then cut

Every stretch of adding ended with deleting:

- the old clip scorer, 47,528 lines;
- a picture reader that took 1.15 s a picture (4 hours for a year of photos), removed less than a day
  after it shipped: "Failed experiment we kill it";
- the model's picture reads at film time, 10,142 lines: pictures are read once, when they come in;
- the large model's judgment of what a picture carries, replaced by a points table over facts already
  stored, with zero model calls;
- a sensitivity classifier, killed 73 minutes after it was commissioned;
- four CLI commands, and two web UIs;
- every opt-in switch for a better path: "NO GATE THIS IS HOW WE LOSE STUFF".

## Two AIs and a set of rulings

Claude and Codex wrote most of the code, on purpose: the experiment is how far AI can take a codebase
this size while it stays clean. I set the direction, tested the films on my own library, and wrote
down rulings: a favourite wins its moment, always chronological, stories are weighed and days aren't
counted, no feature switches. The agents forget between sessions; the rulings don't.

It was messy. The August relaunch started in Codex. When one ran out of credits the other took over
("Boom hit the weekly limit time to take over"), and each caught the other's mistakes. Codex did the
long real runs patiently and shipped a release nobody had asked for. Claude was better at measuring and
reviewing than building, and once started re-deriving rules the code already held: "YOU ARE IGNORING
ALL THE REFINEMENTS I MADE FOR MONTHS". One agent got taken off a job with "Okay stop you’re running in
circles". The credits went the way you'd expect.

On September 28, 2026, about ten Claude sessions and a coordinator merged more than 40 pull
requests into `main`: the store (SQLite or PostgreSQL), the new web UI, and these docs among them. The
gates in the `Makefile` are what kept that from falling apart;
[DISCLAIMER.md](https://github.com/sam-dumont/immich-memories/blob/main/DISCLAIMER.md)
says who does what, and where the approach fell short.

The split kept shifting. Codex ran the two busiest days with no Claude in the room at all (October
1-2, the render-speed pass and the docs audit), and ran the overnight BASIC/FULL campaign that found
the people-filter bug and six smaller defects, strictly as an observer: no fixes mixed into the
measurement. Claude did the fixing the next morning and read every fix back before calling it done,
Sonnet writing the patch, Opus reviewing the diff against the actual contract instead of the tests
the patch itself had written. That loop caught a real, ship-blocking defect in 8 of the 9 film
fixes that day: the reviewer's job was to find what the green test suite hadn't proven.
