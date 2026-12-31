# Architecture Guide

> This document is optimized for LLM consumption. Reference it from AGENTS.md
> to avoid re-reading the full codebase each session.

## Human overview

The [contributor architecture page](docs-site/docs/contribute/architecture.md) has the runtime and service diagrams. This file keeps the detailed module and contract map.

```mermaid
flowchart TD
    entry["Web or CLI"] --> selection["Selection builds a cut"]
    selection --> render["Render and mix audio"]
    render --> output["Save or upload film"]
    selection -.-> store["Reusable facts and run history"]
```

Kubernetes app options live in `deploy/kubernetes/components/`: GPU, PostgreSQL and render
sidecar patches compose over one base. Existing overlays wrap those components. Auxiliary model
services remain independent resources. `scripts/package_deployment.py` stamps app/inference image
tags in every tracked kustomization, including components, while preserving CUDA suffixes.

## Runtime map

```mermaid
flowchart TD
  web["Browser client"] --> api["Web API"]
  api -->|"starts a child process"| cli["CLI"]
  terminal["Terminal"] --> cli
  cli --> editor["Editorial planner"]
  editor --> store[("Store: facts and answers")]
  editor --> attempt[("Attempt: cut and revisions")]
  attempt --> renderer["Generator and assembler"]
  editor --> immich["Immich"]
  renderer --> immich
```

The human introduction is [Codebase architecture](docs-site/docs/contribute/architecture.md). This document retains the full technical inventory.

## Dependency network policy

The app package sets `HF_HUB_DISABLE_TELEMETRY=1` before config or model dependencies
are imported. The inference service imports that package before its producers; the independent
render-worker package establishes the same policy at entry. Hugging Face cache lookups must not
fetch its agent registry. This policy does not set `HF_HUB_OFFLINE`: explicit model downloads
remain controlled by the acquisition command or runtime download setting.

## Overview

Immich Memories generates video compilations from an Immich photo library.
The public lifecycle of one run (`operations/phases.py`, `OperationalPhase`):
**discovery -> download -> analysis -> selection -> render -> music -> delivery -> complete**.
Selection is the story-first editorial route, the only one: `generate` (or the Memory page's
Cut) -> `build_smart_pipeline(editorial_context)` (`analysis/runtime/composition.py`) ->
`SmartPipeline.run_editorial_source()` -> `RuntimeEditorialPlanner.plan_source()`, which reports
five stages: **Reading dates, places and people -> Reading event evidence
-> Building editorial cards -> Editing the memory -> Validating selected source timing**. Every
attempt is durable under `<cache>/editorial-runs/<key>/attempts/<id>/`
(`operations/editorial_attempt.py`, an OS lease tells interrupted from slow); the facts and banks
it reads live in the store (`db/`, repositories in `store/`). The design is summarised in
`docs/designs/2026-09-10-story-first-selection.md`.

Discovery finishes before constructing the editor. `analysis/sources/pool.py` resolves an
`EditorialSourcePool` with three roles: selectable pictures, context-only pictures, and linked
companion videos. Window discovery retains surrounding metadata for event grouping and capture-run
checks; an album supplies its own membership. Both enter `resolve_source_pool`, which reuses known
companions, reads missing links through their owning account, and never adds them as candidates.
`RuntimeEditorialPlanner` reads that snapshot for every memory type and cannot refetch a window.
A confirmed missing companion is reported; account and transport failures stop the run.

Selection carries the exact episode reading identities into its audit lineage. The former
pre-card period-insight pass only supplied audit prose and no selection decisions; it is no
longer requested. Existing database rows are left untouched; no new period-insight rows are written.

The period account (`analysis/stories/period_account.py`) reads the banked 90-minute episode
readings, one page per calendar month, cut into parts only at a day boundary. No page carries
anything from the page before it, so a month's prompt is a pure function of that month's rows: the
months read in parallel through `reader_map`, the judgment bank answers a month it has already read,
and one changed asset invalidates one month instead of every page after it. The one-day rule is
applied to the answer (`_split_by_day`), not asked for in the prompt.

Before the weighing, `stories/trips.py` runs the app's trip detection over the film's pool
and folds every trip's day episodes into one story per leg (`places/trip_legs.py`: a trip that changes
where it stays, such as a hike then a city, is two legs); each leg reserves
`round(slots / 2 * sqrt(leg days / film days))` pictures at its turn in the presence pass. After
the weighing, `stories/threads.py` asks the reader whether stories of one place and era
that its own words link are one recurring activity, and folds each confirmed group. At
carrier admission, `selection/lookalike.py` answers the repetition question from the cached
preview hashes (`hash_pair_relation`, on every tier; no pair's pixels go to a model) before a story
takes a further picture, bounded at twice the slots; a refusal frees the slot for another moment.
`selection/places.py` covers the case next to the thread question, one place inside one day
or one stay: per scope (a journey film, or one story) it gives each place the pictures
`trip_allowance` would give a trip of the same share of that scope, and a picture over the bound
joins the look-alike ledger, so it frees its slot first and returns only if nothing else takes it.
A scope of one place is never bounded. The synthesis card also carries `arrivals`, the
`reading/person_period_facts.py` projection of who the library first holds in that episode's own
month, so the thesis and the weighing can read an arrival that the relation counts flatten away.

The family-viewing gate has two floors under the reader's answer and a list beside it. The exposure
head `nsfw_marqo` decides a still on its preview and a video on up to eight frames
across its length (`preparation/detector_frames.py`, through the motion line's byte-range
keyframe reader), keeping the strongest frame: that is `det-v3`. A still's banked `det-v2` row is its
`det-v3` answer and `carry_still_exposure` (`preparation/model_facts.py`) banks it as one
before preparation counts what is owed, so an existing bank re-reads that head for videos only, and
videos send their sampled frames as well as their preview when inference is configured
(`preparation/remote_frames.py`). Completed aggregates retain local producer
identities; partial or mixed-artifact answers are never banked. A Live Photo's
clip is read the same way: it is no candidate, so `acquire_clip_companions`
(`preparation/model_facts.py`) reads it for the exposure head alone and banks it under the
clip's own id, and `load_detector_heads` puts those rows in the gate's `companion_detectors`, which
had been empty for every Live Photo. A flagged clip holds its still. In a shareable film a clip no detector read plays as its still (`UnitBuilder._clip_withheld`); family films keep the motion. The same sampled frames of a video
go through the `frame_kind` head (`prepare_clip_frames` in `preparation/heads.py`), and
`facts/clip_frames.py` banks the clip's `clip_frames` fact: a clip that shows its moment in
fewer than three frames of four reads `frames=subject_often_missing` on its line, which the rules
reader scores 0 (a favourite still wins), and `StandingGate` refuses on every tier.
Before a retained Live carrier is certified, `runtime/live_source_integrity.py` checks the complete
presentation of its original companion bytes through `ProbeCache`. Sampled playback frames
are still semantic evidence; they do not prove that the original decodes completely. A
byte-proven decoder or presentation failure uses the existing `live-still` disposition,
keeping the selected photograph and member IDs. The carrier records the original SHA,
selected stream, decoder identity, presentation policy and refusal reason. Those verdicts
are cached by original-byte identity; unavailable downloads or tools remain failures.
This happens before sealing, and certified Live rendering continues to fail closed.
The same frames give a video its measured motion: `clips/video_motion.py` runs the Live Photo
optical-flow residual (`flow_residual` in `clips/motion_facts.py`) over them and banks it in
`motion_residuals` under its own producer; `UnitBuilder._video_unit` carries it, and
`measured_motion` holds a measured video to the 1.5 bar, so `BankedMotionLines` withholds a still
clip's sentence (never a favourite's) and counts it `unsupported`. No detector hold is ever lifted
by a later reading (`_head_hold` in `audience/shareability.py`); only the owner's clearance does.
`audience/exposure_chains.py` then holds a whole five-minute capture run that is at least half
flagged with at least three flagged captures in it, under the reason `exposure_chain`; a Live
Photo is one capture there, flagged when its still or its banked clip is. Neither the reduced
tier's `_hold()` nor the model check can clear it. `audience/review_list.py` writes
`review-before-sharing.private.json`: the finished cut's shots between 0.2 and 0.5 that nothing
else already holds, counted in the run summary and named by `runs why`. It changes no shot.

Large period accounts page their episode evidence at 48,000 request characters. Story weighing
also caps each page at 60 stories / 48,000 characters, repeats the whole-period thesis and central
candidates, and keeps join-compatible stories together. Both orders of every page must validate
before any weights, titles or joins change; central confirmation must hold across pages. Smaller
story tables retain their existing two requests and cache keys.
When the shared candidates crowd out a page, compare them first in both orders and repeat only
the resulting central candidates. This preliminary comparison asks only for at most two
distinct, offered central-story keys; it does not request weights or edits that would be
discarded. Both orders use bounded answer recovery, and every story still receives its final
weighting decision in both orders.
If a large page still omits decisions after its repairs, or its text completion remains truncated
after transport recovery, it is split between join-compatible groups
and read again with the same central context. An indivisible group still fails visibly; partial
weights and edits never carry into the recovered page.

`stories/banked_facts.py` lets the no-model draft read what a model already answered about
this library without asking anything: audience
refusals recorded by earlier cuts of the same film for the same audience, and the representatives
of any banked episode reading of the same pictures. A withheld picture is not offered to
its moment, unless it is the owner's favourite or the moment has nothing else; a named
representative leads its episode's order. Every read is named the way the writing side named it;
episode readings are matched on the episode and the exact pictures read, minus this run's own
producer, because a representative still has to win the rules order.
Standing is not read from any bank: the facts answer it on every tier. A library nothing has read answers None, False or () everywhere, and the draft is the
one it always cut. Every rules run records what it found in `banked-facts.private.json`, so a draft
that read nothing says so.

## Editorial glossary

The private words `analysis/` uses, in roughly the order a cut meets them. Each one is defined by
the code named beside it; if the two disagree, the code wins and this entry is stale.

**Units of a library**

- **Moment**: pictures taken within 10 minutes of each other and close in place
  (`MOMENT_WINDOW_MINUTES`, `corpus/moment_grouping.py`). One moment is what one shot of the film shows.
- **Episode**: the block a moment sits in (an afternoon at a circuit, a party), cut at a
  90-minute gap (`EPISODE_WINDOW_MINUTES`, `corpus/groups.py`).
- **Person presence**: in a film about people, a person is present strictly on the pictures
  Immich recognised their face on; `AND` asks for every named person on that one picture, not
  spread across the gathering around it (#1954). Decided once, by the fetch, by face ID over the
  window Immich returns (`api/person_scope.py`, one read per kind per window: `fetch_media` in
  the CLI, `_fetch_media` in the wizard). The pool the owner reviews holds exactly those pictures,
  and the cut keeps that answer (`sources/person_presence.py`).
- **Episode reading**: a model's answer about one episode: what happened, its representatives,
  and its notable moments, banked by exact membership and producer
  (`store/episode_readings.py`, `reading/episode_reader.py`). The rules reader writes factual
  episode cards instead and never banks them as answers (`stories/rule_episodes.py`).
- **Story**: day episodes grouped into one thing that happened, then weighed in words and turned
  into picture slots (`stories/grouping.py`, `stories/weighing.py`,
  `stories/slots.py`). Trips and recurring threads fold into one story
  (`stories/trips.py`, `stories/threads.py`).
- **Capture run**: captures each taken within five minutes of the one before
  (`MIN_GAP_IN_CAPTURE_GROUP_SECONDS`). It spaces shots, and it is the unit of an exposure chain.

**The period**

- **Account**: what the library says happened in a period, written once from banked episode
  readings and read back by every later cut. One per month, one per year, and for a long window
  one per calendar year it touches plus one over those years (`reading/library_catalogue.py`,
  `runtime/period_accounts.py`, `prepare --overviews`). The rules reader writes none: an account is a
  reading.
- **Thesis**: two short sentences, in the film's language, on what a cut's period was about:
  its biggest occasions, who was there and where. It is asked of the cut, not the period
  (`polish/period_thesis.py`): the four heaviest stories the cut shows, each with its share of
  the shots and what the readings of up to two of its episodes say, plus the four people on
  the most pictures (the episode block's People line). The polish asks it of the draft once the
  period has an account and the vote reads it above every block (`polish/catalogue.py`); with
  no usable answer the vote reads the account. A period with no account gets no thesis, no
  polish and no vote. The story synthesis's own thesis (`stories/grouping.py`) is separate.
- **Summary**: what one film was about, stored as the plan's `story.thesis` (the storyboard, the
  film page, `runs story`, the music mood, the title and the Immich description read it). When
  no synthesis wrote one, `structure/film_summary.py` writes it once the cut is settled: on Full
  two small questions, the thesis of the settled cut and then one sentence of at most 25 words
  from that thesis and a line the code counts from the shots (the three largest groups, "5 of
  12" with what their episode was read as, then what the activity heads show people doing).
  Both prompts carry the film's kind, dates and subject, so the judgment bank never answers
  another scope's film, and the film's occasion (`Case.occasion`: a holiday with the years its
  cut shows, a trip's destination, whose birthday) as its own line. Code keeps the length cap
  and the display guard on the answer. On Basic, or when an
  answer is unusable, a line of the story names in the film's language (`summary.then` in the
  film-text catalogues). A Full film refines its rules draft, and the refinement clears the
  draft's Basic line so the model writes the summary. The Immich description says a repeated
  list of places once (`one_place_once`), for summaries cuts already hold, and the plan records the summary's language as
  `story.thesis_locale`: the Immich label (`operations/film_labelling.py`) uses the summary
  only when the render is in that language. The file keeps its English name on disk; the
  name Immich and a web download show is built in the film's language
  (`operations/shown_film_name.py`).
- **Notable record**: a picture an episode reading named as a moment worth a place of its own,
  with the reason (`banked_notable_records` in `runtime/period_accounts.py`). Only a story holding one
  can earn an N seat.

**Preparation**

`store/caption_selection.py` chooses complete description/setting pairs for an explicitly
selected LLM caption identity, preferring valid banked SmolVLM pairs. Fact reads, missing-fact
checks and provenance use the same choice. Default SmolVLM reads retain their exact producer.
`preparation/motion_lines.py` owns `MotionScope`, motion acquisition and bank reads. Its
producer-specific reads reuse described SmolVLM motion lines before requesting a new LLM line;
unchanged sources retain their existing bank entries. Explicit `prepare` acquires descriptions
and reports missing lines without blocking required-fact completeness. Normal film preparation
reuses a rules draft whose refinement does not consume motion sentences. It neither requests
that producer nor reports its absence as a gap; no motion-model calls are added to a cold film.
The separate model-planning route can read banked lines or use plain clip facts.

- **Producer**: anything that writes a fact about a picture: the caption server, the heads, the
  detectors, the motion and pixel readers (`editorial_preparation*.py`). Film preparation runs
  active picture facts before the rules draft, then captions and clip inspection for that draft
  and actual replacement candidates (`runtime/film_preparation.py`). Bulk `prepare` keeps its
  explicit whole-source scope. Deferred video exposure is never banked as a completed frame check.
  The first draft and its source gate use a caption-free annotation view, even when descriptions
  are already banked. That view has a distinct evidence contract. Refinement and demanded episode
  context retain the original caption producer; the bank is never erased to build the draft.
- **Heads**: eight small linear classifiers over one pinned DINOv2 ONNX embedding: location,
  people, children, activity, venue, frame_kind, screen, uncovered_person
  (`triage/bundled_heads/public-8heads-v4.npz`, `preparation/heads.py`). The obstruction head
  reads the patch tokens of the same encoder call, and the pooled pack is banked as the
  preview's scene print: one DINOv2 pass per preview and per sampled clip frame. Beside them sit
  two detectors, `nsfw_marqo` (exposure) and `doc_docling` (documents)
  (`preparation/detectors.py`). `EditorialConfig.active_head_versions` filters both
  out when tier-owned `detectors_enabled` is false on NAS. Raw `head_versions`, banked rows and
  producer identities stay unchanged; GPU/Full reuse matching detector facts or fill missing ones.
  Saved review and automatic permanent holds remain, since old exposure holds lack producer attribution.
- **Tiers**: `tier: auto` resolves `nas` (CPU heads), `gpu` (adds Marqo, Docling, captions and Laya),
  or `full` (adds an explicitly configured prose LLM). NAS and GPU always use the rules reader.
  Text-only titles and music mood may use a configured LLM on every tier; they neither enable
  model selection nor image captioning. Explicit `caption_provider: llm` lets preparation use
  that LLM for missing still and motion captions, without promoting NAS to Full. Config and
  preflight warn about cost; the rules draft defers these requests to selected/candidate refinement.
  CLI and film preparation pass the configured provider; motion provenance records its origin.
  LLM preflight checks configured text services too.
  Preparation follows that same product tier; legacy overrides no longer win. `config/compute.py`
  checks inference-service health and local CUDA/MLX capability without loading weights.
  Explicit tiers remain available for comparisons. Sharing never asks the prose
  LLM (`config/tiers.py`, `config/models/editorial*.py`, `audience/tiers.py`).
  `laya_checkpoints.py` selects platform-matched archive, path and threshold defaults;
  `pinned_models.py` owns the SHA-256 pins used by `models fetch` (the encoder, the detector
  exports, Laya, and the WordNet corpus free-text requests are read with).
- **Reach**: the pictures a film can actually select (for a person film, its person presence),
  plus their Live Photo siblings and capture runs. This bounds cheap preparation; captions
  and playback have the narrower selected/candidate scope. The rest of the window is read as
  Immich metadata (`runtime/film_reach.py`). Each acquisition is recorded under the attempt's
  `refinement/<sequence>/preparation.private.json`, with requested IDs and producer timings.
  Each pass also saves `captions.private.json`; the review reads these immutable descriptions
  across refinement rounds instead of consulting the current annotation bank.
- **Fill on demand**: a film reads only the episodes its shots sit in, and banks them; reading a
  whole scope ahead is optional (`prepare --overviews`). A model-tier film left short by S seconds
  reads at most 2 * ceil(S / 3.5) more unread episodes (`reading/demand.py`,
  `polish/short.py`).
- **Bank / banked**: an answer stored under its exact inputs and producer identity, so the next
  run asks nothing and a changed asset invalidates only its own rows. The main ones:
  the store's annotation tables (`store/`), episode readings, accounts, cut measurements
  (`store/cut_measurements.py`), judgments (`cache/judgment_cache.py`), the thesis-fit and
  memory-worthy vote banks (`store/vote_banks.py`) and the audience bank (`store/audience_bank.py`).
  No row means nobody asked, never "measured nothing". Two runs write them at once (the pipeline
  lock covers assembly only): every bank writes in short store transactions, and audience holds
  reach the store in batches of up to 500 pictures, each merged with the store's copy in one
  transaction under locks taken in sorted order, so the stricter hold always stands.
  Private database creation is exclusive. Existing files are chmodded without opening and
  closing an extra descriptor, which would release live SQLite connections' POSIX locks.

**Building the cut**

- **Rules draft**: the film the no-model reader cuts (`stories/rule_reader.py`,
  `structure/planner.py`). It may read what a model already banked about the library,
  which can only tighten it (`stories/banked_facts.py`). A birthday or a family visit
  becomes its own story (`stories/occasions.py`), as does a birthday film's own birthday
  (`Case.celebrated_birthday`, from `--birthday`), and every story is named from its facts: an
  occasion, a trip by its album or farthest place, a day out, days at home
  (`stories/names.py`, `stories/rule_names.py`). Names are in the film's
  language (`story.*` in the film-text catalogues, CLDR dates), with the year when the film
  covers several. In a person film no story deepens past a quarter of the cut, half when
  dominant, or past its weight's cap, and a moment in the cut gets no second frame
  (`EditorialIntent.story_shares`, read by the slot allocation and the depth fill).
- **Carrier**: the picture admitted to carry one chosen moment of a funded story, if it is free,
  in context and spaced from the shots already committed (`selection/carriers.py`,
  `facts/carrier_eligibility.py`). A carrier is a shot before it is rendered. A photographed
  ID card, passport or personal document is excluded on every tier (`personal_document` in
  `facts/carrier_eligibility.py`, shared with the screen/document gate,
  `screen_document_rejections` in `reading/source_gate.py`): a caption naming the document
  excludes outright, and Immich's own OCR reading a personal-record field, a document title
  word, an MRZ line, a Luhn/IBAN-checked number or a named gift voucher corroborates the frame
  head otherwise. `document_ocr_port` (`preparation/document_ocr.py`) reads that OCR: a server
  below 2.2, or a failed read, turns the signal off for the run rather than holding the library.
  It reads only a frame the head leaves document-like, the only frames whose OCR text
  `personal_document` looks at, and never searches the library by keyword. Every read is
  memoised per asset and per client, shared across the material build, a candidate refresh,
  the audience gate and the period account. Only an explicit owner pin exempts a
  picture. The document head's map label is corrected at the read, before any of this sees it:
  `corroborated_document` turns it into `photograph` when the public `frame_kind` head is all but
  certain the frame is a place (a view from a summit, a plane or a drone), in
  `AssetAnnotationFactRepository` and `load_detector_heads` alike. The memory-worthy tier gate, the near-home test, the written-subject pool, chapter
  assembly and the per-partition slot/depth caps live in `structure/framing.py`,
  split out of `structure/planner.py`.
  `CarrierAdmission` composes a `DepthFill` (`selection/depth_fill.py`) for the pass after
  pass 1/2: it spends what content-seconds budget is left on further distinct shots of the
  moments a story already shows, round-robin across stories in funding order, and logs one
  line and goes honestly short once distinct shots run out before the budget does. The split
  is a `DepthFillHost` protocol, not a mixin: `DepthFill` reads and mutates the admission's own
  state (carriers, places, lookalike, gate) through that contract.
- **Picture admission**: `PictureAdmission` (`selection/picture_admission.py`) owns the shared
  standing, audience, spacing and candidate repetition checks. Draft selection, thin swaps,
  audience replacements, duplicate refills and family seats use it. Later candidates acquire
  their bounded facts before standing is refreshed; the private admission record names each
  result. `selection/carrier.py` binds every candidate to its own story context, and
  `facts/shot_reason.py` writes its reason from its own facts (who, what or where, what set it apart).
  Story allocation
  still owns depth and recovery; these are explicit exceptions, never inherited by a refill.
  Batch readmission seats representatives before accepted depth, then restores chronological
  order. An earlier depth picture cannot consume the spacing slot of the representative it
  supplements; standing, audience and duplicate checks still apply to both.
- **Standing**: does a picture stand by itself, and may it serve as context inside its story.
  Answered on every tier from the facts, never asked of a model (`facts/standing_facts.py`: two
  points tables, heads alone or heads plus the ingest caption; a caption naming an animal, or a
  person Immich found a face for, is never refused; `face_evidence` reads the faces), and applied
  by `StandingGate` (`selection/standing.py`). An album handed over with a written subject
  (`generate --from-album --subject`, `EditorialIntent.pool_is_subject`) is a curated pool: its
  pictures stand on the subject whatever their score, every year it holds gets a shot, the filler
  pass skips it, and `stood_on_subject` in the story-selection record lists what got in that way.
- **Look-alike / scene print**: a story's next picture is kept only if it adds to the ones already
  kept (`selection/lookalike.py`). The final review drops repeats by perceptual hash and by
  scene print, the pooled DINOv2 vector of a preview, which catches the same scene in another
  framing (`selection/final_hash_review.py`, `preparation/scene_prints.py`).
  The rules draft carries its explicit starred-twin collapses into refinement. Final invariant
  checks follow that history only to a keeper still in the film; missing keepers and cycles
  remain violations.
- **Block vote**: the shape of every model yes/no. At most 12 rows, asked twice, in source order
  and in a hashed order; picked both times is firm, once is a maybe (`polish/block_votes.py`).
- **Thin layer / thin polish**: model mode's editing when `thin_model_layer` is on (the default).
  Separate date windows also draft from rules and demand episode context afterwards. The model
  reads the finished rules draft once and proposes replacements through the same gates. A vote-named
  shot stays until a replacement passes its final fit check; gate-refused shots stay excluded. Budget: 4
  calls per 12 draft shots plus 4 per seat (`polish/layer.py`, `editorial_thin_*.py`).
- **Thesis-fit vote**: the thin layer's one question, "which of these shots adds nothing to this
  film?", asked reject-only as a block vote under the period thesis. Named by both orders is bad,
  by one is weak (`polish/vote.py`).
- **Seat**: a slot the polish may fill (`polish/refill.py`). **N**: a story with a notable
  record and no shot. **R**: replaces a shot the vote named bad. **T**: replaces a shot the gates
  refused. **D**: a swap for a weak shot, which needs no room. The **family seat** is a separate
  thing: one picture for a close family member the draft left out, on every tier
  (`structure/family_seat.py`).
- **Audience / shareability**: the family-viewing gate, judged against the film's sharing level
  (`just_us`, `family`, `shareable`: `defaults.sharing`, `generate --sharing`, the brief's **Who will
  watch it**, carried by `EditorialRunContext.audience` into `StructurePlanningInput.audience` and the
  attempt request). `allowed(verdict, level)` plays up to `just_us`, `family_only` or `share`; a
  caption reading of a household moment (bath, breastfeeding, changing, hygiene) is `just_us`
  (`at_household_level`), and a NAS shareable film clears clean evidence
  (`rule_audience_with_clean_share`). Flags hold first (`never_auto`, detector
  holds, exposure chains), then a reader answers `share`, `family_only` or `do_not_show` from the
  caption, heads and flags ingest banked. The strictest answer wins, the gate only ever tightens,
  and only the owner clears a hold (`audience/`): per picture, from the pool,
  the storyboard or `pictures clear-hold`, written by `store/owner_decisions.py` as `source='owner'`
  flag rows. A cleared unit gets its clearance's level (`cleared` = share, `cleared_family` =
  family_only, `cleared_just_us` = just_us; `owner_verdict`) in `AudienceGate.verdict_of` before any
  check or banked hold,
  and `pictures never-use` writes `never_auto`, which `partition_units` keeps out of every unit
  pool. Owner rows stay off the editorial line, so a decision re-asks no reading. In a film shared outside the
  family, anything a detector head or exposure flag marked stays held whatever the text says
  (`editorial.strict_sharing`, on by default; applied per film, never banked). The activity question is answered only by **Laya**, a local 0.4B
  text classifier over the compact ingest caption (`audience/laya_reader.py`,
  `editorial.laya_audience`, off by default, Apple Silicon). The rules route runs it too when
  captions are prepared. Sharing never asks a prose LLM: detector/exposure flags hold without
  further review, and an unanswered caption stays with the family. Answer banks distinguish
  Laya from the rules check. `audience/tiers.py` selects this policy independently
  of whether the film uses prose or polish.
- **Picture evidence is banked**: the eight heads prepare facts before the rules draft. GPU and
  Full also prepare Marqo and Docling; their first draft retains that tier's detector policy.
  Caption and clip producers acquire missing evidence for selected shots and actual candidates;
  matching banked evidence is reused. A wider preparation scope requires an explicit `prepare`
  job. The prose reader is text only, and so is music: its mood comes from the cut's thesis, story
  titles and captions plus the film's facts (`audio/text_mood.py`), else from those facts alone
  (`audio/film_mood.py`: memory type, weighed occasions, season, motion, music and groups in the
  shots). `refuse_pictures` in
  `tests/no_pictures.py` wraps the one dispatch every model request passes through and fails on
  any request carrying a picture; `tests/test_editorial_demanded_previews.py` holds the production
  route to that, cold and warm, and `tests/test_audio_no_pictures.py` holds the music path to it
  and fails any `images=` argument in `audio/`, `processing/`, `titles/` or the music command.
- **Exposure chain**: a capture run at least half flagged by the exposure head, with at least three
  flagged captures, is held whole (`audience/exposure_chains.py`).

**Words from the post-card editor, still in the code**

- **Workprint**: the evidence handed to the editor: every surviving moment in chronology with its
  representative, plus the moment cards (`StructureWorkprint` in `runtime/workprint.py`,
  `TextEditorialWorkprint` in `runtime/orchestration.py`).
- **Moment wall**: the moment cards rendered as compact TSV rows, at most 256 characters each and
  no ids, for the text-only editor (`reading/moment_wall.py`, `reading/wall_rows.py`).
  The wall and annotation lines compile exact literal checks through `reading/private_tokens.py`;
  each caller retains its own identifier collection policy.
- **Post-card**: after the moment cards are built ("Building editorial cards -> Editing the
  memory"). The original post-card moment editor is retired; its contracts live in
  `reading/case.py`.

## Two Trees

`src/immich_memories/` is the app. `services/inference/immich_memories_inference/` is a second
top-level package — the inference service, which serves the encoder, the eight public heads, the
obstruction head (off the heads' own encoder call, `producers.SharedEncoding`), the two detectors
and Demucs over HTTP (`/ping`, `/health`, `/queue`, `/facts`, `/audio/stems`) in its own image with its own device
variant (`docker/Dockerfile.inference`, `docker/hwaccel.inference.yml`), on the app image's Python
base so both render with one FFmpeg (`docker/check-ffmpeg.sh` holds both builds to it). It imports the app's
triage engine and detector module rather than reimplementing them, which is what keeps a fact
computed there identical to one computed in process; two import-linter contracts hold the
direction of that dependency and keep the UI and CLI out of it. The service is not a distribution:
the image puts it on `PYTHONPATH`, and `pythonpath` in `[tool.pytest.ini_options]` does the same
for the suite. Its `queue.py` bounds classifier waits and admits one call per producer without
occupying native workers while waiting; `/queue` reports aggregate counts and timings. Its `seeding.py` fills a cold cache volume from the app's `pinned_models.py` table,
so a fresh PVC needs no `kubectl cp`. Design:
`docs/implementation-plans/2026-09-11-phase5-inference-service.md`.

The optional `immich_memories_inference.gpu_worker` entrypoint runs both existing service
lifespans, mounts authenticated rendering at `/render`, and proxies `/v1` to the CUDA image's
bundled caption process. `gpu_phases.py` admits model phases around the existing queues and
retains active native work through client cancellation. The existing render thread waits with
a deadline, unloads classifier weights and stops captions before rendering; Demucs releases
after each separation. `caption_runtime.py` bounds subprocess start/stop, and `caption_proxy.py`
streams responses without forwarding render credentials. `services/inference/compose.gpu-worker.yaml`
reserves one GPU and publishes one port. Standalone service entrypoints and external ACE-Step
remain unchanged.

## Build System

The **Makefile** is the single source of truth for all commands:
- CI (`ci.yml`) uses `make` targets
- Pre-commit hooks use `make` targets for file-length and complexity
- Run `make check` before committing (lint + format + typecheck + file-length + complexity + test)

## Composition Pattern

Large classes compose smaller service objects instead of inheritance: no mixins anywhere.
Each service is a standalone class with a focused responsibility, injected via the constructor.
This keeps classes under the 800-line soft limit (1000 hard) while maintaining a single public API.

The four core orchestrators and their composed services:

**VideoAssembler** (processing/video_assembler.py) composes 5 services:
- `FFmpegProber` (ffmpeg_prober.py): duration/resolution probing via ffprobe
- `ClipEncoder` (clip_encoder.py): per-clip trimming and re-encoding
- `AssemblyEngine` (assembly_engine.py): strategy-based multi-clip assembly
- `join_policy.py`: the kind of every join (cut, fade, long fade, dip) and the frames it takes; `smart` reads moment, place, day and chapter cards, never chance
- `split_edits.py`: J and L cuts, pure: where the sound changes hands at each join between two videos, from the speech the cut heard, and the sample windows that keep the film's length; `streaming_audio.py` renders them
- `soft_look.py`: what a film with effects does at its joins: no fade between two shots that may show a face, no shared slot sliding a face over the edge (`generate_soft_look.py` decides which films, from the run's own assets); `soft_focus.py` is the blur a dip goes through
- `picture_cards.py`: month, year and place cards over the blur of the shots beside them, drawn once the divider planner has placed them
- `beat_cuts.py`: cuts on the beat, pure: each join moves onto the music's beat within what its outgoing shot allows (a photo or a shared slot of photos a beat either way, a video or a slot holding one up to 150 ms later into footage past its window, a card not at all), the film drifting at most a beat; among the lengths with the most joins on a beat, those with more on the song's bar lines win; the join into the biggest moment is held on the song's peak when that is within 4 s, the drift widening towards it and closing by the end (#3136)
- `song_cues.py`: `SongCues`, what the cuts take from the song beyond its beat: its bar lines in film seconds, empty without a confirmed map (`audio/song_map.confirmed_bar_lines`), and its peak with the shot that opens the biggest moment (`song_map.song_peak`, `film_shape.biggest_moment`)
- `beat_layout.py`: runs `beat_cuts` on the film as it will be composed (`timeline_preview.film_sequence`), before the title borrows the first clip's opening and the ending the last clip's close, so a still it redraws is drawn once and the title plays from that drawing; `TitleInserter` calls it on every film
- `margin_sound.py`: a video cut's sound beyond its window, kept beside the segment at preparation (and banked with it), and where the picture's sound sits in it, found by matching the sound itself
- `AudioMixerService` (audio_mixer_service.py): background music mixing
- `TitleInserter` (title_inserter.py): title screen concatenation
  - composes `TitleBackgroundRenderer` (title_background_renderer.py) for the pre-rendered
    clip a title deblurs out of, and builds one `TitleDividerPlanner`
    (title_divider_planner.py) per memory to place month/year/location cards

**SmartPipeline** (analysis/runtime/smart_pipeline.py) is the pipeline surface the CLI and the UI
drive. On the production route `build_smart_pipeline(editorial_context)` (runtime/composition.py)
hands it a `RuntimeEditorialPlanner`, and `run_editorial_source()` runs preparation, the two
readings, the structure and story planners and the timing certification, then projects the plan
into a `PipelineResult` (runtime/pipeline_result.py). The route's seams are Protocol-typed ports
rather than services: `EditorialRuntimePorts` (runtime/ports.py: providers, people
loader), `ProductionPostCardBackend` (runtime/backend.py), `StructurePlannerPorts`
(film/contract.py: judges, banks, audience gate).

`SmartPipeline` composes nothing else: the only seams it reads are `PipelineConfig.hdr_only`
and the planner, and `ProgressTracker` (runtime/progress.py) is the run clock the stage reporter reads.

**ImmichClient** (api/immich.py) composes 5 services:
- `SearchService` (search_service.py): video search and time bucket queries
- `AllAssetsService` (all_assets_service.py): type-agnostic asset queries (trip detection)
- `AssetService` (asset_service.py): asset/video download operations
- `PersonService` (person_service.py): person/face operations
- `AlbumService` (album_service.py): album operations; albums as references and whether one was
  made for a film live in album_refs.py, an upload's form fields and read waits in upload_fields.py

ImmichClient caches `GET /api-keys/me` once per client. The cut client and partner account
openers require the complete read set before discovery. Preflight and `config test` report
missing read rights as errors; upload/delete limits and unrestricted keys are warnings.
`preflight_immich.py` owns those diagnostics independently of provider checks.

**TitleScreenGenerator** (titles/generator.py) composes 3 services:
- `RenderingService` (rendering_service.py): GPU/CPU renderer selection, video creation
  - `cpu_video.py`: rasterizes text once; FFmpeg slides/scales/fades the cropped text over a still background on CPU-only/NAS hosts; over an HDR clip it draws in the film's transfer, in ten bits
- `EndingService` (ending_service.py): the ending drawn by FFmpeg, without a rendering GPU
- `last_picture.py`: the ending of a film over its own pictures: sharp, then out of focus and darker
- `ending_reader.py`: the last clip's end, streamed to the GPU renderer at the pace of `ending_timing`
- `TripService` (trip_service.py): trip map and location card screens

**`assemble_streaming()`** (processing/streaming_assembler.py) is the streaming render path,
a three-stage pipe rather than a class: `make_decoder()` (streaming_frame_decoder.py) turns a
clip into normalized raw frames, `FrameBlender` (streaming_frame_blender.py) writes those
frames to a `FrameSink` and crossfades across clip boundaries, and `StreamingEncoder` (the
sink it is constructed with) pipes them into FFmpeg. Large-frame decoders may read ahead into
three borrowed slots when CPU/memory limits permit; the assembler closes every decoder
on clip completion and failure, including when an exception traceback remains live.
With `hardware.gpu_decode`, 4:2:0 H.264/HEVC clips decode on the hardware and are repacked
to the software decoder's format first, so every filter sees the same pixels; a failed
hardware decode re-runs the assembly in software. On CUDA and VideoToolbox, when
`gpu_frame_graph.gpu_filters_work` passes its one-off probe, `GpuFrameGraph` keeps the clip in
GPU memory through scaling, the display turn and the blur fill (the sharp picture stacked
between strips of its enlarged background) and downloads once at canvas size (a clip its
container crops, as an iPhone's does, comes down once more first: FFmpeg only crops frames in
system memory, `VideoProbe.container_crop`); transfer
conversions run at the smaller of source and canvas, through libplacebo on the GPU where
`gpu_transfer.gpu_transfer_works` finds its shader (zscale's maths) within a code value of
zscale, through zscale on the CPU otherwise. Crossfades stay on the CPU: moving two frames up
and one back costs more than the blend. HDR frames cross the
pipe as P010 when the plan's encoder reads P010 (`encoding_plan.hdr_pipe_format`). Photo moves, title cards and their
backgrounds are intermediates (`intermediate_encoding_plan`: fast near-lossless x264 when
the film encodes in software), and Live merges are lossless
(`lossless_encoding_plan`: NVENC's lossless mode on NVIDIA, x264 elsewhere), so the
film's encode is a Live clip's only lossy step. A certified Live clip is no file of its own:
its `AssemblyClip` is the merge with `input_seek` at the certified start
(`editorial_live_render.certified_live_window`), and every decoder reads a clip's window
`[input_seek, input_seek + duration)` of its file, on the clip's usual hardware or software decoder. Stills are rendered in the HDR film's
transfer once its videos settle it (`generate_settings.still_render_transfer`).
The full assembler quantizes each fade to a frame count once, shares that count with the video
and clip-audio paths, and converts the overlap to 48 kHz samples for audio mixing. A zero-frame
fade joins audio without overlap. Soundtrack block/loop fades have their own musical timing.

**KernelTitleRenderer** (titles/renderer_kernels.py) owns the background and the per-frame
GPU pipeline, and composes 3 services (all take Protocol-typed config/buffers):
- `ParticleField` (kernel_particles.py): bokeh drift and fireworks physics, CPU numpy only
- `TitleTextRenderer` (kernel_text.py): SDF and PIL text compositing onto the frame buffer
- `AnimatedBlur` (kernel_blur.py): the deblur's Gaussian, decimated and held between frames

**`generate_memory()`** (generate.py) is the top-level orchestrator above the four; it runs
the `OperationalPhase` lifecycle end to end (there is no `GenerationPipeline` class) with
these helper modules:
- `generate_downloads.py`: parallel asset downloads
- `generate_clips.py`: clip extraction, probing, cleanup. Each run cuts into its own scratch
  directory (`new_run_scratch()`, under `private_temp_dir("clips")`), removed with the run, so
  concurrent runs never share or delete each other's segments; a prepared clip that vanishes
  before assembly fails the run by name (`generate_render._refuse_vanished_clips`)
- `generate_prepared_sources.py`: the key under which `generate_clips.py` reuses a source an
  earlier run prepared, before any download (#2032). It is built from what preparation reads:
  the route (`generate_downloads.preparation_route`, which preparation dispatches on), the whole
  clip and directive, the window and still hold (`generate_clips.segment_window`,
  `photo_hold_seconds`), the rendition (`photo_pipeline.photo_rendition`), the canvas, every
  config section but the credential and storage ones, the machine's encoders and the versions. A preparation that took a fallback
  (companion instead of a burst merge, missing components, timestamp trims, software after a
  failed hardware encode, SDR for an unreadable gain map) says so through
  `processing/preparation_fallbacks.py` where it decides, and is never banked
- `generate_dynamic.py`: the render's side of the dynamic plan (`analysis/dynamic/`). It replays the
  plan the cut kept, less what the settings switched off since, on the shots that reached assembly:
  a unit that no longer fits or can't be drawn plays its own shots, the others stay. The music is
  made for the film the plan makes (`planned_units`), and the beat pass draws each unit again at the
  length and moments the song gives it. A planned join goes to the assembler on the clip before it
  (`AssemblyClip.drawn_join`). A missing or damaged plan and a render worker give the film of
  plain shots
- `generate_groups.py`: draws a group of the plan as one clip: the film's own photo full
  screen before or after, the extra pictures in their places or turns. Each layout is a scene that says where
  its pictures are at any moment (`processing/group_wall.py`, `group_mosaic.py`, `group_cloud.py`,
  `group_carousel.py`, `group_large.py`, `group_person.py`, `group_inset.py`, `group_in_turn.py`, made of the parts in
  `group_scene.py`), and `group_frames.py` draws any scene; none of them knows the film. An extra
  picture that can't be shown is named, and the group is drawn again with a spare one
- `generate_photos.py`: photo rendering, budget allocation, clip merging
- `generate_shot_layout.py`: the run's shared slots (#2468), as selection decided and recorded them on
  each shot's `EditorialSelection.slot` (decided here only for a cut without them), laid out before preparation
  (a still that shares a slot is cropped to its cell around its faces and held still, for the slot's time) and carried to a
  render worker in its plan; `render_local` puts each slot's shots on one canvas
  (`processing/shared_slot_renderer.py`) after the content budget, which counts a slot once
- `generate_music.py`: music resolution, AI generation, audio mixing
- `generate_music_first.py`: the film's music, made or chosen before the film is drawn from the
  cut's layout (`remote_render_plan.planned_cut`, `remote_render.expected_film`), and its
  beats (`audio/beat_grid.music_beats`) and `SongCues`, the song shaped to the joins of that layout
  (`timeline_preview.preview_layout`); assembly moves joins
  onto them (#2473, #3136), on the worker too, and the same track is mixed in after the render
- `generate_privacy.py`: GPS anonymization, fake names/cities, trip titles
- `generate_settings.py`: assembly/title settings, assembler creation; owns temporary bundled-music work through mixing
- `generate_render.py`: local source preparation/assembly or configured worker handoff
- `generate_beat_redraws.py`: a photo, or a whole shared slot, drawn again at the length the beat gave it
- `generate_saved_cut.py`: render a saved cut or revision (CLI `runs render`, web export) from the
  cut's own `render-inputs.private.json` (`processing/render_inputs.py`, written by every cut)
  through `operations/revision_render.py` (owner edits incl. recorded-sibling swaps) → `generate_memory`
- `processing/source_preparation.py`: bounded completion queue with worker-owned clients;
  `generate_clips.py` gives each source its own scratch directory and restores editorial order.
  `DownloadCoordinator.sources_for` shares downloaded components across workers by source ID.
  `processing/memory_budget.py` sizes the pool when `source_prepare_workers` is `auto`: one worker
  per 3 GiB after a 1 GiB parent reserve, at least 1, at most 2 and never more than the CPUs.
  The cgroup limit wins over physical RAM. Worker-local encoder budgets divide the remaining
  memory by the actual worker count; they do not alter the subsequent assembly budget.
  The same budget caps each assembly decode's FFmpeg `-threads` (one per 2 GB, 1 to 4).
  It also sets libx265's `rc-lookahead` above 1080p (5 up to 3 GB, 10 at 4-5 GB, default from 6 GB)
  through `clip_encoder.encoder_args_for_plan` and the photo clip encoder. Bounded x265 encodes
  use one frame thread, as required by the measured lookahead memory curve.
  Below 3 GB with no hardware HEVC encoder, `output_canvas` renders an `auto` 4K film at 1080p.
  NAS tier caps the shared photo/assembly canvas at 1080p even for an explicit 4K request;
  lower requested resolutions remain unchanged.
- `processing/remote_render.py`: authenticated jobs, bounded polling, a SHA-256-checked download,
  and a staged film that reuses the worker's decode when the bytes match; `expected_film` reads
  the clips, longest length and rate the worker may return, for the early music take
- `generate_film_places.py`: the film's place texts (captions, card names, map stops) resolved by the
  app for a render worker's plan (#3245); on the worker `GenerationParams.film_places` holds them, and
  naming, grouping and the home-country lookup all give way to it
- `processing/planned_clips.py`: a plan's shots as assembly clips, before any media is fetched
- `processing/remote_render_plan.py`: frozen cut serialization, including certified Live material
- `processing/remote_render_budget.py`: the deadline a film's work earns (clips and seconds), shared
  by the app's wait and the worker's job deadline, and the stall guard for a render that stops moving
- `processing/dated_values.py`: JSON tagging that brings preset dates and instants back as such,
  for the saved cut's titles and the worker request
- `generate_timeline.py`: final-duration validation and content budget guards
- `generate_lost_shots.py`: the render's wait for an Immich that goes away (`api/outage.py`), and
  the count of the shots it cost; a film automation chose is refused with any missing
- `generate_delivery.py`: Immich upload of a finished artifact + delivered/pending/failed run state
- `ending_timing.py`: all of the ending's timing: its length, what it plays on from the last clip, its blur and fade curves, and when the clips stop ducking the music
- `delivery_timestamp.py`: the instant a film is filed under (`upload.film_date`: what it is about, or when it was made), and the container tag and movie header carrying it

## Analysis stages

`analysis/` is one package per pipeline stage. Each stage imports only the stages below it, and a
module outside a stage imports only the modules that stage lists in its `__all__`. Top to bottom:

| Stage | What it does | Entry modules |
|---|---|---|
| `runtime` | Composition: `SmartPipeline`, `build_smart_pipeline`, the production ports and backend | `smart_pipeline`, `composition`, `plan` |
| `dynamic` | The step after selection: a settled cut becomes a plan of units, today groups of supporting pictures and joins drawn between two shots | `step`, `units`, `fit` |
| `structure` | The structure planner and the passes a settled cut goes through | `planner`, `finishing`, `cut_invariants` |
| `polish` | The thin model layer over a rules draft | `layer`, `block_votes` |
| `selection` | Funded stories become admitted carriers: votes, standing, look-alikes, depth, trim | `story_planner`, `picture_admission` |
| `stories` | The period account read into weighed stories, by a model or the rules reader | `period_account`, `rule_reader`, `weighing` |
| `film` | The brief, the intent and the conserved planning input and wall | `contract`, `material`, `intent` |
| `audience` | Who may see a picture: holds, exposure chains, the audience reader, Laya | `shareability`, `verdicts` |
| `special_days` | Which days had an occasion, and their names | `occasion`, `detection` |
| `reading` | Annotation lines, episode readings, moment cards and period catalogues | `annotation_lines`, `episode_reader` |
| `preparation` | The facts each picture owes, produced and banked before a film is read | `acquire`, `detectors`, `scope` |
| `captions` | The optional caption producer and its contract | `requests`, `contract`, `identity` |
| `clips` | What a kept clip plays: timing budget, motion, window, speech | `budget`, `motion_facts`, `video_windows` |
| `facts` | Rules over a picture's banked facts, read without a model | `clip_frames`, `subject_framing`, `standing_facts` |
| `sources` | The discovery pool for a window, album or household | `pool`, `household`, `window_context` |
| `corpus` | The admitted corpus, copies, stacks, moments and the selection trace | `admission`, `groups`, `trace` |
| `places` | Place names, home and trips | `names`, `trip_detection` |
| `judgments` | Text requests, the banking gateway and strict JSON envelopes | `text_gateway`, `text_request` |
| `llm` | The model transport: providers, dialects, batches, spend | `query`, `providers`, `metrics` |

Two gates hold the layout. `make arch-check` runs the import-linter layers contract
`analysis-stages-are-layered` (pyproject.toml), which follows indirect imports through the rest
of the app; type-only imports are excluded, and three named edges outside `analysis/` are ignored
with their reasons beside them. `make private-imports` (`scripts/check_private_imports.py`) fails
on any module that imports another module's `_private` name or reads one off a module, and on any
import of a stage module that stage keeps out of `__all__`. Tests are outside that gate: a test may
read the private names of the module it tests.

Configuration is the `config/` package: `config/loader.py` builds `Config`, the models live one per
domain in `config/models/`, and `from immich_memories.config import Config` re-exports the names
most callers need.

## Package Structure

```text
src/immich_memories/
├── api/                        # Immich server communication
│   ├── immich.py               # ImmichClient (composes 5 services)
│   ├── search_service.py       # SearchService: video search, time buckets
│   ├── remembered_windows.py   # RememberedWindows: a run's client reads each stretch of the timeline once;
│   │                           # a window inside one already read asks nothing, one sticking out its edges
│   ├── all_assets_service.py   # AllAssetsService: type-agnostic queries
│   ├── error_response.py       # What an unsuccessful Immich response says
│   ├── outage.py               # OutageWatch: one shared wait per run for an Immich that is away
│   ├── request_round.py        # RequestRound: one round of a request's attempts
│   ├── asset_service.py        # AssetService: asset/video download
│   ├── person_service.py       # PersonService: person/face operations
│   ├── album_service.py        # AlbumService: album operations
│   ├── album_refs.py           # AlbumRef, FilmScope: an album as the app refers to it, and whether it was made for a film
│   ├── upload_fields.py        # An upload's form fields, its checksum, and how long Immich takes to read it
│   ├── film_relabel.py         # FilmRelabeler: re-write a delivered film's label, drop stale app tags
│   ├── permissions.py          # API-key read/upload capabilities; missing read rights stop a cut
│   ├── sync_client.py          # Sync wrapper for async client
│   ├── accounts.py             # open_accounts: one /users/me-verified client per selected account (#1500)
│   ├── access_clients.py       # AccessBoundClient: the run's client; reads each routed picture (details,
│   │                           # preview, original, motion, playback) through its owner's account, kept
│   │                           # open until the run ends; uploads stay primary. AccountReadFailed names it
│   ├── compatibility.py        # Immich API-version compatibility policy (v2/v3 resolution)
│   ├── local_network.py        # macOS Local Network permission hint for an unreachable private address
│   └── models.py               # API data models (Asset, Person, etc.)
│
├── photos/                     # Photo-to-video animation (converts stills to .mp4 clips)
│   ├── __init__.py             # Public API re-exports
│   ├── renderer.py             # Frame-by-frame renderer: Ken Burns (frame shows 1/zoom of the picture)
│   ├── gpu_moves.py            # Whether a move's frames are cut on the GPU (title kernel library on CUDA/Metal), via the kernel thread
│   ├── move_kernels.py         # renderer.cut_frame as kernels; imported only once the kernel probe passed
│   ├── ken_burns_moves.py      # Which move a still gets: whole picture <-> closest frame (person, group, pan, other)
│   ├── still_place.py          # where a still's picture is on its frames, for a join that uses a part of it
│   ├── filled_look.py          # The look of films with effects: one cost decides the crop: heads and shoulders lost against bands
│   ├── found_heads.py          # Heads Immich has no face for, learned from the film's own photos with the preparation encoder and kept once found
│   ├── light_background.py     # What is behind a photo that can't fill the screen in such a film
│   ├── face_eyes.py            # Where the pupils are in a face, how sure, and whether it looks at the camera
│   ├── photo_looks.py          # scale_mode looks for stills: blur, fit, crop (fill the frame around the faces), auto
│   ├── animator.py             # Photo source prep: HEIC decode, downscale cap, HDR detection
│   ├── photo_pipeline.py       # Render one photograph as a Ken Burns clip, streamed to FFmpeg
│   ├── encoding.py             # Photo intermediate plan: fast x264 in software; NAS H.264/SDR on hardware without HEVC
│   ├── ultrahdr.py             # Ultra HDR JPEG (Android/Pixel): MPF parser, gain map, ISO 21496-1
│   ├── openings.py             # An arch or doorway onto a lit view on a photo, and the horizon in it
│   ├── opening_shapes.py       # The upright shape with a flat or round top that fits best around something lighter
│   ├── opening_outline.py      # That shape drawn onto the photo's own edges, to the pixel
│   ├── face_detector.py        # Faces with eyes and nose on a picture or video frame (YuNet, bundled); never who it is
│   └── burst_dedup.py          # One photo per burst: near-duplicates shot within minutes of each other
│
├── memory_types/               # Memory type presets & factory
│   ├── __init__.py             # Public API re-exports
│   ├── registry.py             # MemoryType enum
│   ├── presets.py              # PersonFilter, MemoryPreset
│   ├── date_builders.py        # build_season(), build_month(), build_on_this_day()
│   ├── holiday_pool.py         # A holiday film keeps each year's day; its window fills in only when thin
│   ├── holiday_params.py       # What a holiday film is about; an old cut's holiday read back from its window
│   └── factory.py              # Registry + preset factories; Album is handled by cli/_album_generation.py
│
├── analysis/                   # Selection: the story-first editorial route (words: see Editorial glossary)
│   ├── __init__.py             # The stages, top to bottom; each imports only the stages below it,
│   │                           # and only the modules a stage lists in __all__ (make arch-check, make private-imports)
│   ├── runtime/                # Composition: from `SmartPipeline` to the planner, with the production ports wired in.
│   │   ├── backend.py          # Production structure-planning seam shared by the product route and sealed replays.
│   │   ├── composition.py      # RuntimeEditorialPlanner + build_smart_pipeline(); ports.py and backend.py beside it
│   │   ├── contact_sheets.py   # One encoded, numbered contact-sheet format for every editorial pass.
│   │   ├── duration_advisory.py # Public duration advisories from the planner's recorded outcome.
│   │   ├── evidence.py         # The film-time preparation a cut waits on, and the annotation store it reads
│   │   ├── film_faces.py       # Where the eyes of the film's person are, read from the previews with the face detector
│   │   ├── film_bodies.py      # Where the film's person stands on its photos: from the store, or read once with the outline model
│   │   ├── film_preparation.py # NAS-first acquisition and live fact views for selected/candidate refinement
│   │   ├── film_reach.py       # What a film prepares: its demanded pictures, their Live families and capture runs
│   │   ├── left_out.py         # Why the final cut left each picture out (gate verdict, pass reason, or unused)
│   │   ├── live_source_integrity.py # Retained Live originals are playable only under a byte-bound presentation proof.
│   │   ├── orchestration.py    # TextEditorialPlanner: episodes -> cards -> edit
│   │   ├── period_accounts.py  # Who writes one: `prepare --overviews` over a window, and a film run
│   │   │                       # over a month, year or window the library has no account of yet
│   │   ├── pipeline_result.py  # Plan -> PipelineResult, and the stage reporter
│   │   ├── plan.py             # Small production seam for an editorial planner to choose the finished cut.
│   │   ├── ports.py            # Replaceable production edges for the store-backed editorial planner.
│   │   ├── progress.py         # Elapsed time for one editorial run, as the CLI and UI displays read it.
│   │   ├── settled_cut.py      # The projected cut as the dynamic step reads it, at the lengths the render plays
│   │   ├── cut_effects.py      # The effects a cut gets, also for one only tried, to count its groups before its photos get shorter
│   │   ├── photo_eyes.py       # Who is on a photo of the film: the outline model, on the processor
│   │   ├── group_counts.py     # What the search for extra pictures came to, counted for the run report
│   │   ├── smart_pipeline.py   # SmartPipeline: run_editorial_source() is the production entry
│   │   ├── source_route.py     # Metadata demand and exact render projection for the production editorial route.
│   │   └── workprint.py        # Conserved chronological workprint for the production Structure pass.
│   ├── dynamic/                # The step after selection: a plan of units (shot, group, join, run, passage) over the settled cut. Off by default (`effects.enabled`)
│   │   ├── balance.py          # Where a group's time comes from: the photos around it, then a film up to 8% longer, 16% with a route map
│   │   ├── context.py          # FilmContext: what a maker is built from, one film at a time
│   │   ├── cost.py             # Effect levels the settings and rendering machine allow
│   │   ├── render_budget.py    # Local auto planning uses measured wall time over a plain film of equal length
│   │   ├── cut.py              # SettledCut: the cut as makers read it and as a plan is checked against it
│   │   ├── fit.py              # Which units fit a cut and for how long, at planning and again at render
│   │   ├── group_choice.py     # What each kind asks for by the shape of the film: how many pictures, which shape, whether it leans
│   │   ├── group_times.py      # How long each kind of group lasts, and the beats its pictures come in on
│   │   ├── group_looks.py      # Each group's own seed, way and lean, from the film's seed and its place, never its pictures
│   │   ├── looks.py            # What a join reads off a picture: its shape, faces, light and detail, and whether something goes on
│   │   ├── many_pictures.py    # The maker of groups: where, which kind, how many pictures and which ones
│   │   ├── face_passage.py     # The one run of the person's faces, which ends on a photo of the film
│   │   ├── passages.py         # Themed moments: the shots of one subject together with a group of it, then the dates go on (`effects.themes`)
│   │   ├── person_passage.py   # The one run of the film's person: at the place of its last picture, instead of the group due there
│   │   ├── rules.py            # Cards, dates and least times a unit must respect
│   │   ├── saved.py            # The plan in the run folder: dynamic-plan.private.json
│   │   ├── found_joins.py      # The maker of joins that need two particular shots, and what a finder of such shots says about them
│   │   ├── finds.py            # What a finder of joins says about two shots, and what builds one for a film
│   │   ├── opening_finder.py   # Two photos of the film where it can go through an opening on the first into the second
│   │   ├── walk_finder.py      # Two videos of the film in which somebody walks on, and the moment they meet
│   │   ├── walkers.py          # Who somebody on a video can be, and whether two videos are one recording
│   │   ├── moved_windows.py    # Both videos cut at that moment, as long as before, no sentence cut
│   │   ├── shared_joins.py     # The maker of joins: which cuts get one, of which kind, and how each differs from the last
│   │   ├── speed_ramps.py      # Speed ramps: speeds for a moment of a clip, and which videos of a cut offer one
│   │   ├── planned.py          # The effects a film has so far, and the shots near them: what every maker counts with
│   │   ├── shot_effects.py     # Which single shots get an effect, and which one: a draw by the film's seed among all that fit
│   │   ├── step.py             # DynamicStep: unit makers over a settled cut, the film's seed, the settings that switch them
│   │   ├── timing.py           # The planned beat, and how much longer a film may run for its groups
│   │   └── units.py            # DynamicPlan and its format, `dynamic-plan-v1`
│   ├── structure/              # The film's structure, planned and finished: the pass that turns material into a cut.
│   │   ├── carrier_projection.py # Whether a carrier row can render from its source media, asked before the film finalizes.
│   │   ├── cut_invariants.py   # One check of the finished cut against every pass's promise (seat, favourite, eras, Live motion, holds, order); changes nothing
│   │   ├── face_search.py      # Whether a film is a life so far or a year to a birthday, and the faces it reads for it
│   │   ├── face_series.py      # Which clear faces go in a run, evenly over the time
│   │   ├── person_runs.py      # Which photos of one person show the same pose on other days, and which photos are read for it
│   │   ├── person_search.py    # Who the film is about, and the runs of them among the pictures left out
│   │   ├── extra_pictures.py   # Once the film is finished and if asked: every left-out picture that may stand beside its shots. No film asks yet
│   │   ├── extra_picture_rules.py # Why a picture may not: the app's own checks, private rooms, plates, who is on it in a film about a person; a missing fact refuses
│   │   ├── family_seat.py      # A close family member with no shot gets one seat, after the draft, on every tier
│   │   ├── film_gate.py        # The audience gate at the film's level, for its shots and for extra pictures
│   │   ├── themes.py           # The subjects a film's captions keep coming back to, and the pictures sure enough to show for each
│   │   ├── theme_words.py      # The words of a library's captions that can name a subject
│   │   ├── group_material.py   # GroupMaterial: the film's photos that may move into a group, the extra pictures around them, and what they have in common
│   │   ├── picture_ties.py     # What ties pictures together: their outing, a named person or town, unless most of the film shows it
│   │   ├── film_summary.py     # The film's summary: the cut's thesis and its counted shots on Full, story names on Basic
│   │   ├── finishing.py        # The passes a settled cut goes through, and the run they mutate.
│   │   ├── framing.py          # Decisions the structure planner makes about what the film is of, before and around selection.
│   │   ├── freed_slots.py      # One more round for the slots the final duplicate review emptied, from the same story
│   │   ├── owner_required.py   # Admit the pictures the owner ticked after seeing a cut.
│   │   ├── people_condition.py # Apply the fetch's own people-condition rule once, to the whole pool, before planning.
│   │   ├── pictures_shown.py   # Whether a picture repeats any of those shown, by the duplicate review's two readings
│   │   ├── picture_ladders.py  # How much picture depth a playable duration can carry.
│   │   ├── planner.py          # Shared production structure planning over conserved factual inputs.
│   │   ├── planning_input.py   # Adapt the conserved product workprint into structure-planning evidence.
│   │   ├── record.py           # What the planner writes down: the plan dict, the selection sheet and the run summary.
│   │   ├── shared_partners.py  # A left-out still beside a lone one on its screen, never a soft, dark or weak picture
│   │   ├── story_recuts.py     # A story over its share of the time plays shorter whole cuts before anyone loses a shot
│   │   ├── thin_step.py        # The planner's polish step; an unpolished draft (unread period) gets the no-model passes
│   │   ├── video_parts.py      # Which part of a video plays at a given length, for the trim and the story recuts
│   │   ├── waiting_moments.py  # A moment left out for the SOFT mark alone joins a finished film that has room
│   │   └── unvouched_filler.py # No-model cut's last pass: filler with no indicator that shows nothing leaves, unreplaced
│   ├── polish/                 # The thin model layer: one read of a rules draft, polished instead of re-planned.
│   │   ├── block_votes.py      # Two-order block votes: the judgment shape that held across the matrix.
│   │   ├── catalogue.py        # What a polish may read of a catalogued period: account, stories, hints
│   │   ├── layer.py            # ThinPolish: the model reads a rules cut once instead of planning the film;
│   │   │                       # held to 4 calls per 12 draft shots + 4 per seat (thin_budget)
│   │   ├── period_thesis.py    # A cut's thesis: its heaviest stories, their readings and its people, two sentences
│   │   ├── pages.py            # What a seat is offered: motion first, records first, the refused moment first
│   │   ├── refill.py           # Which seats open; each picks from 12 rows first, then only the picks
│   │   │                       # meet the gates, and a refused pick is picked once more; a removal's
│   │   │                       # seat takes its freed seconds, and refill pages lead with the lacking kind;
│   │   │                       # a vote-named shot's refill comes from another moment
│   │   ├── short.py            # A short cut reads ≤2·⌈S/3.5⌉ unread episodes of shot-less stories;
│   │   │                       # only a story whose reading records a moment gets a seat
│   │   ├── shot_kinds.py       # Portrait or texture, off the frame/people/activity heads; the kind mix
│   │   └── vote.py             # One closed thesis-fit vote over the whole cut, in balanced blocks,
│   │                           # source order first, the hashed order only where it decides
│   │                           # rows carry close family relations; a relative's only shot is held
│   │                           # and so is a year's only shot (voice_per_partition); a year keeps one;
│   │                           # and a story's only texture shot (polish/shot_kinds.py)
│   ├── selection/              # Funded stories become admitted carriers: votes, standing, look-alikes, depth and trim.
│   │   ├── candidates.py       # Every picture of a story as a carrier row, for a stage that adds a shot
│   │   ├── capacity.py         # A story's capacity: capture groups offered, folded to what it can show
│   │   │                       # distinctly (the final review's own hash+scene rule), but only for a
│   │   │                       # story whose unfolded grant would have exceeded that; a clean story's
│   │   │                       # allocation is untouched; a story given the freed slots keeps every
│   │   │                       # moment on offer and is held to its grant by count (`PartitionedSlots.hold_to`)
│   │   ├── carrier.py          # A playable picture bound to its own story context
│   │   ├── carriers.py         # From funded stories to admitted carriers.
│   │   ├── completion.py       # Stop marginal reserve search using the duration of already retained pictures.
│   │   ├── depth.py            # A short film's free slots as verified-different frames inside shown moments
│   │   ├── day_first.py        # DayFirst: on this day, shots of the days beside give their place to the year's own day
│   │   ├── depth_fill.py       # CarrierAdmission's depth pass, split out: spends content seconds on
│   │   │                       # distinct shots round-robin across stories, goes short and logs when they run out
│   │   ├── final_hash_review.py # The final duplicate review every cut runs: cached preview hashes, then scene prints across stories
│   │   ├── lookalike.py        # A story's further picture is refused when it repeats one it holds
│   │   ├── pick_contract.py    # Complete, bounded moment-pick responses: what a reader is asked and how its pick is read.
│   │   ├── pick_pages.py       # Cut one story's pick into requests a reader can answer, and split its grant between them.
│   │   ├── picture_admission.py # Shared candidate preparation and standing, audience, spacing and repetition checks
│   │   ├── places.py           # One place of a scope holds only the share of it a trip of that length would
│   │   ├── run_memo.py         # Asks once per key for a hash or scene print, so an admission does not re-read the cut
│   │   ├── repeat_exemptions.py # What no repetition check refuses (favourite, close family's only shot), shared with the final review
│   │   ├── replacement_pool.py # What a freed slot refills from: the carrier's own moment, its
│   │   │                       # story's unshown moments, then other stories' moments that never took a slot
│   │   ├── screen_time.py      # The cut as it shows on screen: a shared slot is one page and counts its
│   │   │                       # longest shot once, so its freed pages and seconds go to more moments (#2468);
│   │   │                       # it decides the slots the render shows, on the film's final canvas, faces read
│   │   ├── slot_repeats.py     # Neighbours the duplicate review reads as one picture never share a slot
│   │   ├── standing.py         # StandingGate: does a picture stand by itself, and may it serve as context
│   │   ├── story_planner.py    # Story-first selection over reusable episode assessments.
│   │   ├── story_time.py       # Each story's share of the film's seconds, from the shots its weight was given:
│   │   │                       # who pays when the film is over its length, who grows first when it is short
│   │   ├── take_order.py       # The order the rules take a story's moments in: spread by tier, and one of
│   │   │                       # each day first in a story held to its grant
│   │   ├── trim.py             # The allocation in reverse when the production budget is tighter: which story
│   │   │                       # gives, then which of its shots, evenly along its days
│   │   ├── unused_reasons.py   # The planning rule that left each unused picture of a story out
│   │   └── vote.py             # The two-order model vote that decides which depicted moments tell a story.
│   ├── stories/                # The period account read into weighed stories, by a model or by the rules reader.
│   │   ├── banked_facts.py     # What a model already answered, read by the draft that asks nothing
│   │   ├── event_story.py      # No-model: a dense, distinct one-off inside a home story is its own event story
│   │   ├── grouping.py         # Group day episodes into the stories of one memory, then weigh them.
│   │   ├── names.py            # A story's name and purpose from its days, places and album
│   │   ├── occasions.py        # Birthdays and family visits, from birth dates and relations
│   │   ├── occurrence_runs.py  # A film of several occurrences keeps each one's days in its own stories
│   │   ├── period_account.py   # A duration-independent account of the stories supported by a memory's sources.
│   │   ├── replies.py          # Read what a small model answered about a period's stories.
│   │   ├── rule_episodes.py    # Factual episode cards / omitted thesis; no semantic-bank writes
│   │   ├── rule_names.py       # Occasions out of their week; trips by the install's trip rule
│   │   ├── rule_quality.py     # Which picture of a capture group is most entitled to carry the moment it shows.
│   │   ├── rule_reader.py      # Rules for worthiness, grouping and standing; shared allocation
│   │   ├── same_kind.py        # No-model: dense same-label stories at one place in one partition share one story's depth
│   │   ├── shortlist.py        # The moments a story can show, and the sample offered to the model.
│   │   ├── slots.py            # Words to slots: how a story's weight, and the partitions it falls in, become picture slots.
│   │   ├── threads.py          # A recurring activity at one place is one story per era, if the reader agrees
│   │   ├── trips.py            # Detected trips become one story per leg, with a reserve for each leg's length
│   │   ├── weighing.py         # Weigh the stories of one memory over bounded tables with shared period context.
│   │   ├── weight_audit.py     # Describe missing weighting judgments without changing editorial decisions.
│   │   └── weight_contract.py  # Validate complete story decisions before any allocation or editorial mutation.
│   ├── film/                   # The film's brief and working material: what the planner is asked and what it reads.
│   │   ├── contract.py         # Conserved inputs and replaceable effects of the structure planner.
│   │   ├── intent.py           # Typed product obligations the editorial planner must satisfy before it selects anything.
│   │   ├── intent_validation.py # Deterministic checks of a plan against its EditorialIntent (tracker D09, D14).
│   │   ├── lines.py            # What one picture's annotation line says, and the anchor row the memory-worthy gate reads.
│   │   ├── photo_pace.py       # How long a photo stays, from how lively the film's shots look: never longer than the owner's setting
│   │   ├── straight_cuts.py    # The chosen shots on straight cuts: each ends where its fade was half over, the film as long
│   │   ├── material.py         # The captured production wall, read into the happenings and playable units of the period.
│   │   └── product_brief.py    # Stable product stance shared by production editorial entry points.
│   ├── audience/               # Who may see a picture: detector holds, exposure chains, the audience reader and Laya.
│   │   ├── exposure_chains.py  # A five-minute capture run half flagged, with 3+ flagged in it,
│   │   │                       # is held whole: the hold the detector's per-picture answer misses
│   │   ├── laya_onnx.py        # Portable Laya tokenizer and batched ONNX scorer (CUDA or CPU).
│   │   ├── laya_reader.py      # Laya answers the activity question from compact captions;
│   │   │                       # cached answers include checkpoint contents, runtime and threshold.
│   │   │                       # Enabled for gpu/full tiers by editorial.laya_audience; the sharing
│   │   │                       # question never goes to an LLM: what Laya leaves, heads + rules decide
│   │   ├── questions.py        # What the audience reader is asked, and how its answers are read.
│   │   ├── review_list.py      # The finished cut's shots in the detector's 0.2-0.5 grey zone that
│   │   │                       # nothing else holds; a list for the owner, never a gate
│   │   ├── shareability.py     # Shareability rules shared by the production structure editor and matrix adapter.
│   │   ├── tiers.py            # Audience evidence policy for reduced preparation tiers
│   │   └── verdicts.py         # Who may see a picture: the audience verdict per candidate, banked by its evidence key.
│   ├── special_days/           # Which days had an occasion, and what each one may be called.
│   │   ├── occasion.py         # What a run was the occasion of: a close family birth or birthday, or an
│   │   │                       # event its pictures show; none means it is not proposed; 30 s film floor
│   │   ├── detection.py        # Runs of activity, the dates trips own, the stretch of a day an event filled
│   │   ├── event_title.py      # An event's title, asked from a short list of its pictures' facts, naming no one
│   │   └── title.py            # What a day may be called: the grounding guard (in the title's language)
│   ├── reading/                # Banked facts read into text: annotation lines, dated episodes, moments and period accounts.
│   │   ├── annotation_lines.py # Render one complete, stable text line from live source and stored annotations.
│   │   ├── case.py             # The editorial case and text-request contracts the story-first planner and runtime share.
│   │   ├── demand.py           # The draft reads the period from facts; only the episodes its shots
│   │   │                       # sit in are read by the model, when the polish layer asks for the account
│   │   │                       # Latest demanded-reading availability reaches the final private plan;
│   │   │                       # unresolved readings also warn in the trace, recovered ones stay banked
│   │   ├── episode_answers.py  # Read a text episode answer with page-scoped label normalization.
│   │   ├── episode_block.py    # One episode as the reader sees it: each fact said once, noise left out
│   │   ├── episode_documents.py # Compact factual episode documents for production retrieval.
│   │   ├── episode_paging.py   # Its request limits: one request per episode, a large one cut into pages
│   │   ├── episode_prompt.py   # What that reading is asked, and what it may take a name from
│   │   │                       # (a film's on-demand reading asks the lean form: no Cull)
│   │   ├── episode_reader.py   # Reading event evidence (paged, banked); the same reading names
│   │   │                       # each episode's notable moments, which the polish layer seats and protects
│   │   ├── event_families.py   # Deterministic event-family grouping over normalized production wall facts.
│   │   ├── evidence_provenance.py # Per-episode provenance for the evidence an episode reading was keyed from.
│   │   ├── library_catalogue.py # Build month and year accounts over the editor's existing episode bank.
│   │   ├── moment_cards.py     # Deterministic full-moment cards over banked annotations and episode meaning.
│   │   ├── moment_contract.py  # The moment and card shapes the editorial case hands to the moment wall.
│   │   ├── moment_wall.py      # Compact, privacy-safe wire wall for the text-only production editor.
│   │   ├── people_identities.py # Privacy-safe people identities for editorial prompts and lifecycle rules.
│   │   ├── person_period_facts.py # Dated people evidence kept apart from bounded scene descriptions.
│   │   ├── private_tokens.py   # Exact casefolded literal matching for provider-facing privacy gates.
│   │   ├── prose_shapes.py     # The JSON shape each prose seat asks for (response_format json_schema)
│   │   ├── source_gate.py      # The matrix's factual screen/document gate, shared with production acquisition.
│   │   └── wall_rows.py        # Lossless wall rows shared by the production structure editor and replay tools.
│   ├── preparation/            # The facts each picture owes, produced and banked before a film is read.
│   │   ├── acquire.py          # Acquire the accepted annotation producers before any story selection calls.
│   │   ├── bounded_reads.py    # Per-picture Immich reads, a bounded few at a time, answered in the order asked (#2711).
│   │   ├── demanded_previews.py # Fetch a missing preview only when native hashing or picture evidence demands its source.
│   │   ├── detector_frames.py  # The frames a video is decided on: eight across its length, not one early preview.
│   │   ├── detector_workers.py # Long-lived detector workers, reused across batches and rounds instead of respawned.
│   │   ├── detectors.py        # Portable detector producers, isolated in a cancellable configured Python worker.
│   │   ├── document_ocr.py     # The run's per-asset OCR text reader, bounded to a cold year under an hour (#2062).
│   │   ├── edits.py            # What a picture owes again once Immich's own editor has touched it (#2114).
│   │   ├── heads.py            # The DINOv2 readers (public heads, obstruction, scene print) off one encoder call per picture.
│   │   ├── model_facts.py      # Which model producer still owes a fact, and who is allowed to answer for it.
│   │   ├── motion_lines.py     # One line of motion per video, asked once of the caption seat and banked like a caption.
│   │   ├── obstruction_bank.py # The finger-over-the-lens reading off tokens the heads pass already holds (#2022).
│   │   ├── pixels.py           # The accepted pixel-facts-v1 recipe (its JPEG quality is deliberately 85).
│   │   ├── prepared_captions.py # Read prepared captions for text consumers outside the selection reader.
│   │   ├── previews.py         # The preview every preparation stage reads: fetched once, verified, and cached.
│   │   ├── unreadable.py       # Which pictures of a pass can't be read for good (404, damaged file), not for a service
│   │   ├── remote.py           # Resume remote classification from the same missing-facts ledger as local work.
│   │   ├── remote_facts.py     # HTTP transport for the same frozen facts the in-process producers bank.
│   │   ├── remote_frames.py    # Remote readings of sampled frames, banked only after a complete clip answer.
│   │   ├── report.py           # What preparation cost, per picture and per producer, in units a person can act on.
│   │   ├── shot_liveliness.py  # How lively a film's own shots look, off their scene prints, read once and banked with the head facts
│   │   ├── scene_prints.py     # CachedScenePrints: a preview's pooled DINOv2 pack, banked by the heads pass, for the scene half of that review
│   │   ├── scope.py            # Prepare a scope's annotations: the pipeline `prepare` and `--ask` share.
│   │   ├── subject_sharpness.py # Is the largest face blurred, not the frame: for shared-screen partners and waiting moments
│   │   └── thumbnail_hashes.py # Reuse the exact duplicate hash without decoding unchanged preview bytes again.
│   ├── captions/               # The optional caption producer: its request wire, the measured contract and banked outcomes.
│   │   ├── contract.py         # Measured public caption contract used by the store-backed editorial slice.
│   │   ├── identity.py         # Identity of opt-in image descriptions, independent of the SmolVLM bank.
│   │   ├── outcomes.py         # Account for bounded invalid caption completions without inventing a description.
│   │   ├── requests.py         # Portable compact-v3 caption requests, sharing the accepted wire and outcome contract.
│   │   ├── usage.py            # Caption/control/motion usage, including unmetered failed attempts
│   │   └── wire.py             # Exact compact-caption image and request bytes shared by acquisition and audit.
│   ├── clips/                  # What a kept clip plays: its timing budget, motion, window and speech.
│   │   ├── added_live_motion.py # A Live Photo added in review: stitched with its neighbours, motion only at the floor and moving
│   │   ├── bound_sample.py     # Content-bound sampled evidence; sample identities are never library asset IDs.
│   │   ├── identity_memo.py    # Runs a pure function once per live object, for asset digests
│   │   ├── budget.py           # The duration and motion constants the production structure editor plans against.
│   │   ├── head_moves.py          # How fast heads in a video get about, followed against the background (CPU)
│   │   ├── peak_action.py         # Which of that is an action, and the second it peaks
│   │   ├── shot_actions.py        # Reads both from the part of a clip a film shows; banked
│   │   ├── clip_facts.py       # A kept video's window facts, measured once and banked: frame sizes off the
│   │   │                       # index, loudness and speech over at most a minute of its sound (#1949)
│   │   ├── live_clock_offsets.py # BankedClockOffsets: a burst's companion clock offsets, measured
│   │   │                       # once per pair (each companion fetched and decoded once) and banked
│   │   ├── motion_facts.py     # Measure motion only for chosen Live Photo carriers, with exact source reuse.
│   │   ├── motion_outcomes.py  # Replay one attempt's unavailable motion without poisoning shared measurements.
│   │   ├── motion_rendering.py # What a photograph could show as motion, if the memory wants it;
│   │   │                       # may_play: a stitch or a lone clip lasting the motion floor
│   │   │                       # (2.5 s); still_reason says why not. The draft plans every burst on
│   │   │                       # metadata (plan_before_measuring); UnitBuilder.measured_stitch
│   │   │                       # measures only the bursts the cut keeps, when motion is resolved
│   │   ├── speech.py           # Speech evidence for retained videos, projected onto the actual stitched timeline.
│   │   ├── unit_motion.py      # Whether a unit plays as motion, and what kind of source the reader is told it is.
│   │   ├── video_motion.py     # A real video's measured motion, read off the frames the exposure head already sampled.
│   │   ├── scene_streams.py    # Whether a scene goes by at all: read before anybody is looked for
│   │   ├── ground_passing.py   # Which way and how fast the ground goes by under somebody
│   │   ├── walk_readings.py    # Who walks through a video, read once on the processor and saved
│   │   ├── walks.py            # Where two such readings meet: same place, size and step
│   │   ├── inside_part.py      # What stays of a video's part when its shot gets shorter: whole sentences, its best moment
│   │   ├── window_placing.py   # Places every kept video's part, or a shorter one inside the part it had
│   │   └── video_windows.py    # Where inside each kept video the hold sits: a clear picture peak, else the
│   │                           # loudest moment, else the most speech; before speech resolution (#1949)
│   ├── facts/                  # What a picture's banked facts say, read without a model.
│   │   ├── carrier_eligibility.py # Known screen and document sources remain evidence, never scene carriers.
│   │   ├── clip_frames.py      # Whether a clip shows its moment across its frames, not only in the frame Immich previews.
│   │   ├── framing_target.py   # Where a zoomed view sits: on the film's subjects' faces (else the largest),
│   │   │                       # keeping every other face that fits; the photo Ken Burns move
│   │   ├── line_fields.py      # Which parts of a picture's line are its content and which we wrote; content rules read only the first
│   │   ├── obstruction.py      # The finger-over-the-lens check: a rank-only warning, never a drop (#2022).
│   │   ├── shot_reason.py      # Why a shot plays, in words, from its own facts
│   │   ├── standing_facts.py   # Standing from facts, no model: heads (+ caption words), faces and animals never refused
│   │   └── subject_framing.py  # Whether a picture shows the people it names, read off the faces in it.
│   ├── sources/                # What a film may use: the discovery pool for one window, album or household.
│   │   ├── album.py            # Album mode: the album is the candidate pool, nothing is searched for
│   │   ├── album_index.py      # Album names by asset, one listing + one read per album, once per run
│   │   ├── album_trip.py       # album_trip(): the one trip an album is, by the library's trip rules and an
│   │   │                       # 85% share of its pictures; same_journey() for automation's doubles
│   │   ├── event_scope.py      # Exact discovered-event membership, shared by product and validation entry points.
│   │   ├── household.py        # A run naming its accounts (`EditorialRunContext.accounts`) reads the
│   │   │                       # window per account, keeps chosen owners only, tags `Asset.access_accounts`
│   │   │                       # and routes the run's AccessBoundClient; `HouseholdWindows` is the same
│   │   │                       # read for person presence in discovery; the kept copy of each exact-copy
│   │   │                       # group and its account are frozen in the attempt's source snapshot, and
│   │   │                       # `runs render` reads that copy through that account
│   │   ├── live_photos.py      # Keep a Live Photo's video half out of the video pool
│   │   ├── person_presence.py  # Who a person film may select: strictly the pictures whose own recognised faces satisfy the condition
│   │   ├── person_resolution.py # A name or UUID -> faces: the store's aliases per read account, else the roster
│   │   ├── pool.py             # One completed source boundary between discovery and every kind of film.
│   │   ├── snapshot.py         # Private, typed source metadata for reproducing a planning attempt.
│   │   ├── thumbnail_prefetch.py # cached_preview_bytes(): the one preview reader the editorial modules share
│   │   ├── trip_discovery.py   # Shared UI/CLI all-asset discovery, including year-boundary trips
│   │   └── window_context.py   # Acquire canonical photo and video context for exact editorial windows.
│   ├── corpus/                 # The admitted corpus every editorial pass reads, and what keeps a source out of it.
│   │   ├── admission.py        # Acquire and admit the source-eligible corpus every editorial pass reads.
│   │   ├── asset_merit.py      # How much an asset is worth showing, on one scale for photographs and video.
│   │   ├── collages.py         # A collage page (gutters or an even grid of tiles) is out when its day holds its frames, and never opens a film
│   │   ├── decision_spans.py   # Each selection stage and editorial pass as a `select <name>` trace span
│   │   ├── duplicate_hashing.py # Perceptual hashing for duplicates
│   │   ├── exact_copies.py     # Same SHA-1 + kind under distinct UUIDs: one item (a Live copy with its motion, favourite, primary owner, ids); a video equal to a Live Photo's motion folds into the Live Photo; any member's star stars the kept item
│   │   ├── favourite_law.py    # Within a moment, the favourite wins. Always.
│   │   ├── forwarded_checks.py # A copy that is a collage (flat gutters, an even grid of tiles, or its caption says so) never stands in
│   │   ├── forwarded_fallback.py # Opt-in: the forwarded copies that fill gaps in a film's camera timeline, a gap's share at most
│   │   ├── generated_provenance.py # The films this app made and put back in the library, so it never films them again.
│   │   ├── groups.py           # Canonical chronological grouping of the admitted corpus, and its projections.
│   │   ├── moment_grouping.py  # Group assets into moments by time AND place, foreign media already gone.
│   │   ├── name_filter.py      # Drop doorbell / dashcam / screen-recorder uploads by filename; flag a make-less video with an app's name as a suspected edited export
│   │   ├── picture_copies.py   # One picture stored as several files: fold, keep the most pixels
│   │   ├── quality.py          # Drop messaging re-encodes: sub-1080p with no camera EXIF
│   │   ├── records.py          # Immutable records exchanged between editorial selection passes.
│   │   ├── rendering.py        # The Live Photo rendering family a burst carries into the admitted corpus.
│   │   ├── stacks.py           # Stack members folded into their primary before the editor sees them.
│   │   ├── trace.py            # Per-stage funnel record: what each filter received and let through
│   │   ├── validation.py       # Source admission; `film_may_use` lets the CLI size a film and count a birthday's history on what admission keeps
│   │   └── visual_atlas.py     # Local visual evidence that can be reused across editorial contact sheets.
│   ├── events/                 # Which race, festival or fair an outing was.
│   │   ├── film.py             # A film's pictures as outings, their cameras and home, put to `recognise`; the film's event title
│   │   ├── finder.py           # The search loop: code asks, the reader points at a result, a fetched page decides
│   │   ├── groups.py           # Outings on top of corpus/moment_grouping: split at home, merged and ended by their signs
│   │   ├── proof.py            # Whether a page holds the name, this day and the place close together
│   │   ├── recognise.py        # Signs, then another year, then the search: proven, a question, or nothing
│   │   ├── records.py          # `findings` in the store: events, their pictures, when to search again, pauses
│   │   ├── search.py           # DuckDuckGo without a key, and a public page as text
│   │   ├── signs.py            # One clean name on several pictures' signs
│   │   └── words.py            # A name's words, a town's names in several languages, distances
│   ├── places/                 # Where pictures were taken: place names, home, and the trips away from it.
│   │   ├── familiar.py         # Coordinate validation shared by place matching and home detection.
│   │   ├── geocoder.py         # Opt-in Nominatim: city/village names per ~1 km cell, cached in the store
│   │   ├── home_radius.py      # Where home is, and whether captures sit inside its radius
│   │   ├── names.py            # One place name for every surface that shows one (#1591).
│   │   ├── scope.py            # The geographic groups and shared address names used by map stops and clip labels.
│   │   ├── trip_detection.py   # GPS-based trip detection (clustering, injected geocoder)
│   │   ├── trip_legs.py        # Where a trip changes where it stays: areas of stay become legs (#1563)
│   │   └── trip_place.py       # Names a trip at the scale its pictures cover (city → country)
│   ├── judgments/              # Bounded text judgments over the transport: what a stage asks and how its answer is read.
│   │   ├── json_completion.py  # Complete decision payloads are distinct from trailing model commentary.
│   │   ├── json_envelopes.py   # Bounded JSON envelopes shared by the production structure editor.
│   │   ├── json_numbers.py     # One reading of a literal JSON number, shared by the editorial contracts.
│   │   ├── page_recovery.py    # Bounded ask/retry/repair for a stage that reads its own JSON envelope
│   │   ├── prompt_pages.py     # Bound text requests without dropping offered rows.
│   │   ├── reader_concurrency.py # Bound independent reader jobs while committing their audits in source order.
│   │   ├── strict_json.py      # Small shared decoder for complete, non-repaired model JSON envelopes.
│   │   ├── text_artifacts.py   # Private evidence for the pre-planner period request, before semantic validation.
│   │   ├── text_failures.py    # Typed, replayable exhaustion of a bounded text-completion attempt.
│   │   ├── text_gateway.py     # Production transport adapter for banked post-card text judgments.
│   │   ├── text_judge.py       # Production text adapter for the shared structure planner.
│   │   └── text_request.py     # What a text stage asks the model, and what one answered call records.
│   └── llm/                    # The model transport every reader asks through.
│       ├── adaptations.py      # Capability refusals: remembered request changes, schema/object fallback
│       ├── async_bridge.py     # Resolve editorial async work from synchronous CLI and UI callers.
│       ├── batch.py            # A stage's independent prompts as one provider batch (half price, async): the two wire dialects and their transports
│       ├── failures.py         # Separate "the model could not answer" from a bug in the calling code
│       ├── genai_trace.py      # Each LLM call as a GenAI `chat {model}` trace span: tokens, finish reasons, opt-in prompt text
│       ├── metrics.py          # What a run spent on the LLM, counted where the answers arrive.
│       ├── provider_failure.py # What a 4xx/5xx means: refused, come back later, down, or a bad credential
│       ├── provider_health.py  # ProviderHealth: what a provider's answer says about its availability (preflight)
│       ├── provider_status.py  # Name the provider that stopped answering, the moment it stops.
│       ├── providers.py        # Named providers: their URL, their adapter, the way they reason
│       ├── query.py            # The live transport: one prompt, one connection, one answer
│       ├── single_flight.py    # One paid answer per judgment key, however many readers ask at once
│       ├── text_identity.py    # Shared identities for resolved text-model settings and exact text requests.
│       ├── usage_record.py     # Atomic usage checkpoints, split per model/stage, with unknown usage
│       └── wire.py             # The two request dialects, what a reply says, and the reasoning budget
│
├── processing/                 # Video processing & assembly
│   ├── video_assembler.py      # VideoAssembler (composes 5 services)
│   ├── assembly_engine.py      # AssemblyEngine: strategy-based multi-clip assembly
│   ├── picture_mix.py          # an HDR film's pictures in ordinary video's values and back: joins, the ending and groups mix and darken there, or the middle comes out too dark; cards do not, for their words
│   ├── picture_cards.py        # cards over the blur of the shots on either side of them
│   ├── soft_focus.py           # a frame out of focus, in any layout
│   ├── soft_look.py            # joins of a film with effects: which fades play straight, how cells enter
│   ├── join_policy.py          # join kinds and lengths; the content-aware smart policy
│   ├── drawn_joins.py          # the joins drawn from two pictures: their names and how many frames each plays around its cut
│   ├── speed_ramp.py           # Draws a clip that runs up fast and slows down, on its own colour planes (CPU, OpenCV)
│   ├── join_drawings.py        # what each join draws, frame by frame
│   ├── join_outlines.py        # the join through an opening in the picture: an arch, a doorway, a ring
│   ├── join_crossing.py        # the join behind something that crosses the lens of a video
│   ├── join_views.py           # where a point of a picture is on the film's frame at a moment of a join
│   ├── join_places.py          # tells those joins where the film shows their pictures, or takes them off
│   ├── join_motion.py          # how the joins ease and move
│   ├── join_canvas.py          # moving, blurring and masking raw frames for them
│   ├── join_spares.py          # the pictures a shot needs past its cut, so a join takes no time
│   ├── join_geometry.py        # where a face is once the film framed its picture, and a corner free of faces
│   ├── frame_planes.py         # a raw frame's planes in any of the assembler's layouts
│   ├── beat_cuts.py            # joins moved onto the music's beat
│   ├── beat_layout.py          # the beat's lengths, set before titles borrow
│   ├── drawn_file.py           # whether a file just drawn plays for as long as it says
│   ├── group_grids.py          # the kinds of groups, and how many pictures each shows
│   ├── group_scene.py          # what a layout of several pictures is made of: crops around faces, poses, moments
│   ├── group_curves.py         # how its pictures move, from rest to rest, each with a curve of its own
│   ├── group_photo.py          # the slow move of a group's own photo while it has the screen to itself
│   ├── group_wall.py           # the wall: opens on its photo and pulls back
│   ├── group_leans.py          # how far a form may lean: as far as its faces and pictures still show
│   ├── group_mosaic.py         # the mosaic: three leaning columns, then its photo comes forward
│   ├── group_cloud.py          # the cloud: its photo draws back to a print, others come up around it
│   ├── group_carousel.py       # the carousel: a row of cards that ends on its photo
│   ├── group_large.py          # large and small: its photo in the middle, small ones around it
│   ├── face_run.py             # a face on each photo with the eyes in one place, how long each stays, and how the last photo opens
│   ├── group_person.py         # one person through time: where they stand on the screen, on every picture alike
│   ├── group_inset.py          # the inset run: others one by one over a photo without people
│   ├── group_in_turn.py        # quick stills: one full screen after another
│   ├── group_frames.py         # any layout's frames, drawn over a blur of its own photo
│   ├── unit_moments.py         # what happens inside a unit of the dynamic plan, on the song's beats
│   ├── song_cues.py            # the song's bar lines, as the beat pass takes them
│   ├── margin_sound.py         # a video cut's sound beyond its window, for J and L cuts
│   ├── shot_layout.py          # shared slots: neighbouring shots of the canvas's other shape, two or three to a canvas, at most one page in six, and their cells
│   ├── shot_faces.py           # where a shot's faces sit, read once per run for the shots that could share a slot
│   ├── shared_slot_renderer.py # put a shared slot's shots in their cells, one decoder each, into one intermediate with one sound
│   ├── slot_motion.py      # a shared slot's colour wash and its cells coming in and going out together
│   ├── slot_timing.py      # when a shared slot's cells move (eased, all together) and how much longer the slot gets for it
│   ├── assembly_config.py      # Dataclasses: AssemblySettings, AssemblyClip, etc.
│   ├── streaming_assembler.py  # StreamingEncoder + assemble_streaming(): low-memory 4K assembly
│   ├── streaming_frame_decoder.py # FrameDecoder / make_decoder(): clip -> normalized raw frames
│   ├── gpu_frame_graph.py      # GpuFrameGraph: decode-to-canvas on CUDA/VideoToolbox + its probe; hardware_decode_for
│   ├── hardware_decode_check.py # Hardware decode trusted per codec only when a known clip decodes to the software frames
│   ├── sdr_curves.py           # How HLG and PQ light is shown in an SDR film: one curve each, for the filter and the shader
│   ├── gpu_transfer.py         # Tone mapping and HDR/SDR conversions as a libplacebo shader of zscale's maths + its probe
│   ├── streaming_frame_blender.py # FrameBlender: frames -> sink, crossfades and dips, progress/preview; holds the last frame on an underrun
│   ├── split_edits.py          # J and L cuts: where the sound changes hands at a join
│   ├── streaming_audio.py      # Streaming audio processing helpers
│   ├── ffmpeg_prober.py        # FFmpegProber: ffprobe-based duration/resolution
│   ├── clip_encoder.py         # ClipEncoder: per-clip trimming/re-encoding
│   ├── clip_probing.py         # Clip probing helpers
│   ├── clip_transitions.py     # Clip transition helpers
│   ├── clip_validation.py      # Clip validation helpers
│   ├── clips.py                # ClipExtractor: download & re-encode
│   ├── download_coordinator.py # DownloadCoordinator: bounded prefetching, one sync client per worker
│   ├── probe_cache.py          # ProbeCache: run-scoped normalized source probing (injected into FFmpegProber)
│   ├── encoding_plan.py        # EncodingPlan / resolve_encoding_plan(): immutable output encoding contract
│   ├── output_canvas.py        # Resolve the single pixel canvas used by one run
│   ├── screen_fill.py          # An automatic orientation: the one in which the cut's pictures fill more of the screen, by seconds and the look's own crops
│   ├── output_contract.py      # metadata probe, render-bounded full decode check, atomic publish
│   ├── timeline_budget.py      # plan_timeline(): pure planning of content + title-screen timeline
│   ├── film_timeline.py        # measure_film_timeline(): content + title + map seconds; lay_out(): each shot's start and hold, for the preview and the rendered film
│   ├── map_move_timing.py      # MapMoveTiming: 6-8 s map moves by distance, eased flight + 2 s still hold
│   ├── location_card_route.py  # location_card_moves(): when a trip card appears and where it flies from
│   ├── title_inserter.py       # TitleInserter: title screen concatenation
│   ├── title_background_renderer.py # TitleBackgroundRenderer: pre-renders the clip a title reveals into
│   ├── title_divider_planner.py # TitleDividerPlanner: month/year/location divider cards
│   ├── audio_mixer_service.py  # AudioMixerService: background music mixing
│   ├── privacy_audio.py        # Privacy mode audio processing (lowpass filter)
│   ├── privacy_blur.py         # The frosted-glass filter privacy mode puts on a picture at film size
│   ├── clip_caption.py         # The per-clip date/place caption: text and geometry, no decoding
│   ├── caption_image.py        # Captions drawtext cannot draw (non-Latin scripts), rendered with the title fonts
│   ├── frame_sampling.py       # One cached still-frame sampler for title colours and previews
│   ├── playback_keyframes.py   # A playback's index and a few keyframes by byte range, decoded from a sparse copy;
│   │                           # `PlaybackIndex`: frame sizes off the index, and a span's sound by byte range
│   ├── frame_preview.py        # Frame extraction for previews
│   ├── hdr_utilities.py        # HDR detection & conversion filters
│   ├── scaling_utilities.py    # Aspect-ratio filter strings, mood aggregation
│   ├── ffmpeg_runner.py        # FFmpeg execution with progress; ends a run only when it stops moving, never for being slow
│   ├── ffmpeg_threads.py       # Thread pools of every FFmpeg and of OpenCV, sized from the CPU limit
│   ├── render_control.py       # Stop flag + owned FFmpeg children: a running render can be told to stop
│   ├── render_hardware.py      # RenderHardware: the once-per-render line naming encoder, backend, pin and fallback reason
│   ├── hardware.py             # Hardware detection (GPU, encoders)
│   ├── nvidia_advice.py        # Why NVENC/NVDEC failed: missing video library, old driver or no device
│   ├── hardware_detection.py   # detect_hardware_acceleration: the one backend resolution (pin, fallback, cache)
│   ├── hardware_encode.py      # VAAPI/QSV device init + hwupload for built commands
│   ├── software_fallback.py    # A photo, card, map or ending again in software when the hardware encoder fails
│   ├── rate_control.py         # CRF -> per-encoder constant-quality flags
│   ├── live_geometry.py        # Shared burst canvas, with a 1080p limit on NAS intermediates
│   ├── burst_encoding.py       # A merged burst's lossless plan and the hardware it may use
│   └── live_photo_merger.py    # Live merging; measured transfer conversion and NAS hardware policy
│
├── audio/                      # Audio processing
│   ├── film_sound_encode.py    # A film's sound at one loudness, then to AAC: heard afterwards, too loud hits turned down
│   ├── mixer.py                # Audio mixing & ducking
│   ├── mixer_class.py          # AudioMixer class
│   ├── mixer_helpers.py        # Mixing helper functions
│   ├── clip_sound.py           # Short gaps between two clips' sound, where the music comes back only partway
│   ├── mood_analyzer.py        # Music mood vocabulary + VideoMood (no picture reads; mood is text_mood's)
│   ├── music_generator.py      # AI music generation orchestrator
│   ├── cut_music_preview.py    # The track a saved cut would get, before rendering it (`music preview`)
│   ├── music_generator_client.py # Music generation client
│   ├── music_generator_models.py # Music generation data models
│   ├── music_sources.py        # Music source providers (local library)
│   ├── text_mood.py            # Banked music judgment from saved cut text; private answering-route record
│   ├── film_mood.py            # The music mood from the film's own facts when no model answers
│   ├── music_brief.py          # Flash's brief: what fits the film, the seeded family-then-genre draw, the run's `music` record
│   ├── genre_roster.py         # The roster Flash's genre is drawn from, and what may never be asked for
│   ├── genre_roster.toml       # One row per genre: family, instruments, tempo, keys, energy, films, gate, listening
│   ├── generated_audio.py      # Decode and reject silent/non-finite generator output before fallback
│   ├── music_pipeline.py       # Multi-provider pipeline (Flash, or deprecated ACE-Step, -> MusicGen fallback)
│   ├── song_loop.py            # One song looped onto itself, a whole number of bars, for a film that outlasts it
│   ├── bundled_music.py        # The 28 bundled royalty-free tracks (`music` extra), used with no backend
│   ├── track_tempo.py          # Measure a bundled track's tempo (numpy onset autocorrelation, no librosa)
│   ├── beat_grid.py            # Tempo for the generator; the beats of a music bed, for cuts on the beat
│   ├── steady_beat.py          # A song's beat grid: tempo level, slow tempo drift, and kick and snare to place the beat
│   ├── bar_start.py            # Which half of a bar the chords and the bass open on, for a song with a clear beat
│   ├── audio_hops.py           # The hops and spectra both beat readers share
│   ├── abc_score.py            # Flash's ABC score read into bar metres, sections, notes and chords; anything ambiguous about bars refuses it
│   ├── film_shape.py           # The film's biggest moment (the story, or on a one-story trip the day, with clearly the most screen time, opening while the song is heard) and the calm stretch before it
│   ├── score_shape.py          # Flash's score rearranged to the film: intro, build, quiet, peak, outro from its own passages; unsafe scores come back untouched
│   ├── score_bars.py           # One bar of a score: timed for the quiet part, written back
│   ├── quiet_part.py           # How far the music steps back before the peak: lowers the calm bars before the chorus found in the finished song
│   ├── score_match.py          # Where a song plays its score's notes: the bar it opens in, bars Flash added or skipped, and whether the kick agrees
│   ├── song_map.py             # Beats, bars and sections of a song in seconds: score placed on the measured beats, else beats alone, else none; `music/song_map_v*.json`
│   ├── mastering.py            # Loudness + high-shelf pass so a generated track sits under video
│   └── generators/             # Music generation backends
│       ├── base.py             # MusicGenerator ABC + StemSeparator Protocol
│       ├── factory.py          # Generator factory
│       ├── memory_budget.py    # Will this ACE-Step profile fit in currently available memory?
│       ├── cgroup_memory.py    # Linux process/ancestor limits and conservative reclaimable file cache
│       ├── cuda_usability.py   # Tiny kernel and synchronization before automatic audio CUDA routing
│       ├── musicgen_backend.py # MusicGen API (generation + remote Demucs stems)
│       ├── ace_step_backend.py # ACE-Step lib/API (mode choice, captions, REST protocol)
│       ├── ace_step_checkpoints.py # Immutable Hugging Face revisions and isolated checkpoint cache
│       ├── ace_step_runtime.py # ACE-Step in-process handlers: device, MLX/torch memory, one render
│       ├── ace_step_model_choice.py # `model_variant: auto`: Flash where installed and it fits (16 GB Macs / 4 GB GPUs, the run mode from `flash_plan.py`), else XL on 64 GB Macs / 16 GB GPUs, else the bundled library
│       ├── ace_step_isolated.py # Local subprocess using the installer's separate audio environment
│       ├── ace_step_captions.py # Dense caption templates
│       ├── flash_brief.py      # A music brief as Flash's description of the song
│       ├── flash_backend.py    # ACE Music V1 Flash: one worker process per take, in `.venv-flash`
│       ├── flash_service.py    # HTTP service a Mac runs so other hosts get Flash takes: plays what it is given (a take, a score alone, a given score), one job at a time, bearer token, `/health`; knows nothing about films
│       ├── flash_contract.py   # What a Flash service can do, read from its `/health`; what films miss with an older one
│       ├── flash_api_backend.py # Client of that service (`ace_step.flash_api_url`): submit, wait out busy, poll, download; failures fall to the bundled library
│       ├── flash_worker.py     # Runs in .venv-flash: plan pass, tempo clamp, score and song (imports acemusic only)
│       ├── flash_shape.py      # A shaped take, worked out in the app for both Flash routes: score run, rearrange, song run; any failure plays Flash's own
│       ├── flash_environment.py # Flash's venv, weights folder, the licence's attribution text
│       ├── flash_plan.py       # How Flash runs per host (stdlib only, run by install_flash.sh too) and the ladder of rungs a failed take steps down
│       ├── flash_tempo.py      # Per-mood bpm bands Flash's planned tempo is held to
│       ├── music_take.py       # A take's caption, key, seed and length, shared by both backends
│       ├── inference_demucs.py # Owned inference HTTP stems, optional local fallback
│       └── demucs_local.py     # Local Demucs stem separation (in-process)
│
├── titles/                     # Title screen generation (film_title.py: explicit, model or template title, any surface)
│   ├── generator.py            # TitleScreenGenerator (composes 3 services)
│   ├── rendering_service.py    # RenderingService: GPU/CPU renderer selection
│   ├── ending_service.py       # EndingService: the ending without a rendering GPU
│   ├── last_picture.py         # its last picture going out of focus, when no colour ends the film
│   ├── ending_reader.py        # Streams the last clip's end to the GPU renderer
│   ├── trip_service.py         # TripService: trip map + location cards
│   ├── _text_memory_types.py   # Memory type title helpers
│   ├── _trip_titles.py         # Trip title text generation
│   ├── convenience.py          # Convenience/factory functions
│   ├── cpu_video.py            # CPU/NAS still backgrounds, FFmpeg text movement/fades and plan-owned encoding
│   ├── encoding.py             # Title video encoding
│   ├── text_builder.py         # Text layout & positioning
│   ├── behind_text.py          # Blur, darkening and vignette of footage behind title text, for both renderers
│   ├── content_background.py   # Content-aware background generation
│   ├── motion_interpolation.py # Optical-flow in-between frames for the opening's slow-motion deblur
│   ├── renderer_pil.py         # PIL-based renderer
│   ├── renderer_kernels.py     # KernelTitleRenderer: background + frame pipeline
│   ├── kernel_particles.py     # ParticleField: bokeh drift / fireworks physics
│   ├── kernel_text.py          # TitleTextRenderer: SDF + PIL text compositing
│   ├── text_layout.py          # Where the two text blocks sit, and the gate that refuses an overlap
│   ├── line_breaking.py        # Where a title breaks into lines: balanced, inside the frame, CJK-aware
│   ├── letter_case.py          # Capitals the way each script sets them, for titles and captions
│   ├── kernel_blur.py          # AnimatedBlur: quarter-res deblur Gaussian, held while it stands
│   ├── gpu_kernel_backend.py   # The only `import quadrants as ti` in the tree (behind the probe)
│   ├── kernels.py              # GPU kernels + lazy compilation (init_kernels)
│   ├── kernel_thread.py        # The one thread every kernel call runs on (CUDA binds the runtime to its starting thread)
│   ├── gpu_work.py             # Work kept with the kernels between calls: the gate, the kernel thread, letting go; photo moves and route maps use it
│   ├── kernel_backend_probe.py # The gate: which arch can dispatch here, asked without loading
│   ├── kernel_video.py         # GPU title video creation
│   ├── hlg_frames.py           # HLG title frames: the zscale SDR->HLG chain reproduced, qualified on this FFmpeg
│   ├── hlg_kernel.py           # The device kernel that quantizes, fades and converts a frame to HLG in one pass
│   ├── ffmpeg_pipe.py          # Feed raw frames to FFmpeg without deadlocking on an unread stderr
│   ├── safe_zones.py           # Keep vertical titles clear of the Reels/Shorts/TikTok button rail
│   ├── map_animation.py        # The opening flight and the moves between stops
│   ├── map_flight.py           # Web Mercator coordinates, city framing and van Wijk zoom
│   ├── map_drawing.py          # Draw the route, pins, totals and credits on each view
│   ├── map_title.py            # Lay out the title and leave room for the stops above it
│   ├── map_frames.py           # Fetch the views in order and pipe the frames to FFmpeg
│   ├── trip_stops.py           # group_trip_stops(): intro pins grouped within 25 km, every pin named
│   ├── map_still.py            # The still map a trip opens on when nobody said where home is: title, then the stops
│   ├── satellite_views.py      # Three still satellite views instead of a flight, for `animated_background: false`
│   ├── map_view.py             # A satellite view at any zoom, placed to the fraction of a pixel
│   ├── map_look.py             # The paper look: tones, and an ink that reads on the ground it lies on
│   ├── map_paper.py            # A satellite view redrawn as paper
│   ├── map_relief.py           # Hills and waters under a map, or None without them
│   ├── map_pins.py             # The places on a map and their names, each where there is room
│   ├── map_colours.py          # Every colour that is drawn on a map
│   ├── map_way.py              # MapWay: the recorded way of a trip as a growing line on its maps
│   ├── map_renderer.py         # A map's title, fitted to its frame
│   ├── backgrounds.py          # Background generation
│   ├── backgrounds_animated.py # Animated gradient backgrounds
│   ├── animations.py           # Text animations
│   ├── styles.py               # Visual style presets
│   ├── colors.py               # Color utilities
│   ├── fonts.py                # Bundled title families (nothing downloaded at run time)
│   ├── font_chain.py           # ChainFont: per-letter Noto fallback, bidi run order
│   ├── script_fonts.py         # Pinned Noto script fonts, `titles fonts --install`
│   ├── llm_titles.py           # LLM titles for trips, albums and special days: prompt, parsing, the call
│   ├── title_guards.py         # Guards refusing an invented name, a missing year, a missing place
│   ├── common_nouns.py         # German capitalises every noun: the nouns whose capital names nobody
│   ├── title_slots.py          # Closes a model title's empty slots: a dangling preposition, an orphan separator
│   ├── film_stories.py         # The cut's stories (heaviest first), summary, thesis and places, read from its attempt for the title
│   ├── film_subtitle.py        # A typed film's few-words subtitle from the period thesis, and the checks it must pass
│   ├── relationship_guard.py   # Guard refusing a relationship word the people record doesn't back
│   ├── relationship_words.py   # Per-locale relationship vocabulary (perspective/record-backed/alias)
│   ├── title_routing.py        # Which prompt a memory gets: PEOPLE/OCCASION_MEMORY_TYPES, is_trip
│   ├── title_suggestion.py     # TitleSuggestion: the shape of what the model answers with
│   ├── title_source.py         # TitleSource: which source produced the opening title
│   ├── sdf_font.py             # SDF font rendering
│   ├── sdf_font_rendering.py   # SDF rendering helpers
│   └── sdf_atlas_gen.py        # SDF atlas generation
│
├── cli/                        # Command-line interface (Click)
│   ├── __init__.py             # Main CLI group + `ui` command
│   ├── generate.py             # `generate`
│   ├── generate_options.py     # `generate`'s flags, grouped; group order is the --help order
│   ├── generate_resolution.py  # What those flags mean against the config, presets and conflicts
│   ├── generate_steps.py       # `generate`'s single-decision steps: flag refusals, film path, birthday window, preset record
│   ├── run_people.py           # `--accounts` and `--person`/`--people-expression` through the people store
│   ├── config_cmd.py           # `config`, `years`, `preflight`
│   ├── people_cmd.py           # `people` scan/show
│   ├── models_cmd.py           # `models fetch`
│   ├── prepare_cmd.py          # `prepare`
│   ├── auth_cmd.py             # `auth reset-password`: a new generated password, printed once; ends every session
│   ├── auto_cmd.py             # `auto suggest/run/history/status/install/test-notification`
│   ├── special_days_cmd.py     # `discover-days`, `days-due`, `days-export`/`days-import`: the days worth a memory
│   ├── store_cmd.py            # `store status/import/copy/backup/restore`
│   ├── titles.py               # `titles test`, `titles fonts`
│   ├── runs.py                 # `runs list/show/story/why/stats/storage/delete`
│   ├── pictures_cmd.py         # `pictures show/clear-hold/never-use/undo/list`: the owner's word on one picture
│   ├── music_cmd.py            # `music search/analyze/add`
│   ├── hardware_cmd.py         # `hardware` info display
│   ├── version_cmd.py          # `version`, and `version --check` (one anonymous GitHub request)
│   ├── capabilities_cmd.py     # Setup report and optional real local music profile tests
│   ├── _helpers.py             # Shared console/print utilities
│   ├── _generation_preview.py  # Plain-text summary for read-only generation planning (--dry-run)
│   ├── _config_errors.py       # Config error formatting
│   ├── _flags.py               # Shared validation for flags more than one command takes
│   ├── _pipeline_runner.py     # Run SmartPipeline over the fetched assets + generate
│   ├── film_length.py          # How long a film runs, sized on the pictures it may use (and any forwarded stand-ins)
│   ├── declined_period.py      # A period with nothing to film ends as a declined film (marker automation reads)
│   ├── thin_film.py            # An automatic film whose cut is too thin ends declined, before rendering
│   ├── source_progress.py      # Source-stage progress bar, plus the throttled phase-log feed
│   ├── attempt_phase_reporter.py # Feeds a scheduled attempt's phase events from the generate child
│   ├── _editorial_context.py   # CLI flags + presets -> one EditorialRunContext
│   ├── _run_timeline.py        # The run's timeline: selection budget, then the settled plan
│   ├── _asset_fetch.py         # What a memory asks Immich for: videos, Live Photos, stills
│   ├── _album_generation.py    # Album mode: an Immich album is the candidate pool; a CuratedPool
│   │                           # (generate --ask) brings the pictures its request read (`pool_assets`);
│   │                           # an album that is one trip runs as a trip over its own pictures
│   ├── _ask_generation.py      # generate --ask: model tier required, translate against the store,
│   │                           # print + save the trace, then a RunScope (pool as album, or special day);
│   │                           # one timeline read serves the preparation check, rule preview and cut
│   ├── runs_render.py          # `runs render`: a saved cut or revision → generate_saved_cut
│   ├── runs_upload.py          # `runs upload`: send a finished run's film to Immich, no new render
│   ├── runs_album.py           # `runs album`, `generate --create-album`: a saved cut as an Immich album
│   ├── _trip_generation.py     # Trip detection, selection, per-trip generation
│   ├── _trip_display.py        # Trip table formatting & selection logic
│   ├── _date_resolution.py     # Date range resolution for memory types
│   ├── _generate_display.py    # Params table + result printing for `generate`
│   └── _live_display.py        # Rich Live interactive progress display
│
├── web/                        # The web server: the Svelte client, its /api/v1, health, trigger, sign-in (#1395)
│   ├── server.py               # create_app(): FastAPI + session cookie + auth middleware; `immich-memories ui` runs it
│   ├── app.py                  # mount_web(): the /api/v1 routers + the built client under /app
│   ├── request_origin.py       # Shared browser-origin check for unsafe requests, including sign-out
│   ├── session.py              # GET /api/v1/session: who is signed in, and which sign-in the login page offers
│   ├── auth.py                 # Who gets in: credential check, rate limiter, bypass paths, session helpers
│   ├── generated_login.py      # Auth on by default: first start generates a password, keeps its scrypt hash, logs it once (no route returns it)
│   ├── session_validity.py     # Whether a cookie still stands: TTL, sign-in rules, atomic revocations
│   │                           # in session_generations (one integer per user plus a global generation)
│   ├── auth_oidc.py            # OIDC client (authlib starlette integration, singleton)
│   ├── health.py               # GET /health, /health/live, /health/ready: probe payloads + snapshot cache
│   ├── trigger.py              # POST /api/trigger: runs what `auto run` decides, 202 + status URL
│   ├── reverse_proxy.py        # Secure cookie + trusted X-Forwarded-* settings for uvicorn
│   ├── request_checks.py       # Host allow-list, cross-site writes, body caps and CSP with built-client hashes
│   ├── runs.py                 # GET /api/v1/runs[/{id}[/child-output]]: RunDatabase, run index, transcripts
│   ├── run_upload.py           # POST /api/v1/runs/{id}/upload: a finished film to Immich, capability-checked
│   ├── run_album.py            # POST /api/v1/runs/{id}/album: the run page's Make an album
│   ├── run_label.py            # POST /api/v1/runs/{id}/label: re-label a delivered film in Immich
│   ├── film_feedback.py        # /runs/{id}/feedback: marks on a finished film, and the text that would be shared
│   ├── cut.py                  # /runs/{id}/cut (storyboard + trace + polish + siblings), /story, /revisions
│   ├── pool.py                 # /runs/{id}/pool and /pictures/{id}/decision (Never use, Clear hold)
│   ├── media.py                # /assets/{id}/thumbnail (shared cache), /video (Range-streamed), /people/{id}/face
│   ├── i18n.py                 # GET /api/v1/i18n: the browser's ui.po as JSON, and the languages offered
│   ├── brief.py                # CutBrief: generate's flags 1:1 → argv, and the command shown to copy
│   ├── jobs.py                 # JobRunner: the CLI as a child process; records/logs under cache/web-jobs
│   ├── process_identity.py     # A pid plus its start time, so a reused pid is not mistaken for a job's child
│   ├── job_stream.py           # one tick of a job's event stream: stat the files, build the view only on change
│   ├── job_routes.py           # POST /cuts (generate --no-render), /runs/{id}/renders (runs render),
│   │                           #   /runs/{id}/music-preview, /music uploads, /roster/scan,
│   │                           #   /jobs/{id}[/events|/cancel|/output] (SSE progress), /runs/{id}/film
│   │                           #   /ask (tier: full?), /ask/preview[/{id}] (generate --ask --dry-run
│   │                           #   --ask-trace: the translation as JSON); the film is a /cuts brief with `ask`
│   ├── library.py              # GET /people, /albums, /trips, /special-days for the brief's pickers
│   ├── connection.py           # /connection: the Immich URL + key saved to the database; never follows a new URL
│   ├── suggestions.py          # /suggestions: what `auto suggest` offers, generate one as `auto run` would
│   ├── telemetry.py            # /api/v1/telemetry: is tracing on; the client's spans forwarded to the collector, scrubbed
│   ├── updates.py              # /api/v1/updates (the button) and /updates/daily (the banner)
│   ├── roster.py               # /roster: the store's people registry (roles, relationships, alias link/unlink) for People;
│   │                           #   /roster/tree, the family tree the page draws in the browser
│   ├── people_accounts.py      # /roster/owners (who owns each account) and /accounts/{name}/people (pick a person to link)
│   ├── track_routes.py         # /tracks: pages, folder status, upload, delete, scan now
│   ├── track_scans.py          # The timed look at the track folders; reading goes to a low-priority `tracks scan` child
│   ├── settings.py             # /settings: every setting + its source, saved to the database; /caches
│   ├── setting_inputs.py       # What each setting accepts (choices, bounds, secret) read from the config schema
│   ├── schemas.py              # Pydantic response models = the contract (openapi.json)
│   ├── dependencies.py         # Config, thumbnail cache, Immich fetches; overridable in tests
│   ├── openapi.json            # Generated (make web-api); web/src/lib/api-types.ts comes from it
│   ├── static/fonts/           # The title fonts the client previews with
│   └── client/                 # Generated SvelteKit build (make web-build), gitignored: the wheel and image build it
│
├── route_map/                  # What every map is made of; only `network.map_tiles` lets it ask a host
│   ├── sources.py              # GroundStore: heights and land cover, each piece kept in the cache's `map-ground` folder
│   ├── tiff.py                 # Reads parts of a large TIFF over HTTP
│   ├── failures.py             # A host that failed isn't asked again for an hour
│   ├── plane.py                # Flat ground around a map's middle
│   ├── ink.py                  # Colour and letters laid straight onto a frame
│   ├── marks.py                # The places on a map
│   ├── journey.py              # One route map by frame: the marker, and a camera that stands still or follows and rises
│   ├── series.py               # What changes along the way (height, speed, power, heart rate), and which of it changes most
│   ├── totals.py               # The figures of an outing: as the marker goes, and at the end
│   ├── highlights.py           # The climb, the descent, the fastest and the hardest part of an outing
│   ├── grounds.py              # How cobbles, loose ground and paths look on the line
│   ├── buckets.py              # The shades of a way, from slow to fast or easy to hard
│   ├── named_ways.py           # The passes, mountains, climbs, sectors and circuits with a name, from a file that ships
│   ├── climbs.py               # Which of those names belongs to a climb that is in the heights
│   ├── laps.py                 # Which circuit was ridden, by the length of its lap
│   ├── splits.py               # A steady way in equal parts, a bar for each
│   ├── close_up.py             # The ground right in front of a camera, in finer cells than the rest
│   ├── view.py                 # The painted ground from a camera: tilted, or from straight above
│   ├── sight.py                # What a tilted camera meets: the distance in every direction, and each hill's edge below a pixel
│   ├── gpu_view.py             # Whether the tilted ground is drawn with kernels, on the GPU or the processor, else view.py's way
│   ├── view_kernels.py         # sight.py and view.py's colours as kernels; imported only once the kernel probe passed
│   ├── side_by_side.py         # Pieces of a map's ground worked on at once, as many as the memory and processors allow
│   ├── block.py                # The figures and their small graphs in a corner of the map
│   └── words.py                # The credits
│
├── tracks/                     # GPX, TCX and FIT files: the app's own `tracks/` folder and the read-only ones of `tracks.folders`
│   ├── reading.py              # One file to its recordings: gpxpy, tcxreader, fitdecode behind defusedxml and limits
│   ├── sieve.py                # An XML file cut down to its route while it is parsed, within limits
│   ├── library.py              # The front door: add, delete, scan, and refresh() for a film (10 s at most)
│   ├── scanning.py             # One scan: look at every folder, read what is new, write each file down at once
│   ├── looking.py              # A folder's names, sizes and times, and one file, without waiting for a share that hangs
│   ├── index.py                # The writing side of the store's tables, safe beside an upload
│   ├── kept_files.py           # The reading side: a film's listing, the page, years and sports
│   ├── files.py                # TrackFile, Span, Listing, folder states; two files with one activity
│   ├── kept_lines.py           # A recording's exact line as a compressed blob for the store
│   ├── power.py                # The average power, and whether the device agrees with it
│   ├── heart.py                # The heart rate, where it was a heart's
│   ├── line.py                 # A recorded line and the distances along it
│   ├── fetch.py                # A cut can import its days from the owner's Garmin Connect and Intervals.icu accounts through TrackLibrary.add
│   ├── film.py                 # find_film_tracks(): called once per cut, never fails a film, counts for the report
│   ├── matching.py             # Which recordings belong to a film, and its role: centre, highlights, single outing, none
│   ├── rules.py                # Every threshold of the matching, in one place
│   ├── journey.py              # Which days of a trip are one journey from place to place
│   ├── activity.py             # How somebody moved: the file's own word, sorted by FIT's list of sports
│   ├── outings.py              # Recordings joined into outings
│   ├── standing_out.py         # How much an outing stands out against the person's own and the film's days
│   ├── events.py               # Whether the pictures show an event, such as a race
│   ├── cameras.py              # The household's cameras, by each one's share of the library's days around the film
│   ├── clocks.py               # Pictures along a line, and the difference between two clocks
│   ├── pictures.py             # Where on the route each picture was taken, how sure, and why
│   ├── routes.py               # FilmRoutes, the result a map draws from: the lines of each day, saved beside the cut
│   └── trip_way.py             # TripWay: which part of the recordings goes on a trip's opening map and on each move
│
├── tracking/                   # Run history & telemetry
│   ├── run_database.py         # RunDatabase: run history in the store (pipeline_runs, phase_stats)
│   ├── run_database_rows.py    # Store row <-> RunMetadata/PhaseStats conversion
│   ├── phase_rows.py           # advance_phase(): appends one row to run_phase_events/attempt_phase_events, forward-only; read_phase_events() reads past an id
│   ├── run_lifecycle_errors.py # Refused lifecycle transitions and their diagnosis
│   ├── run_tracker.py          # Pipeline run tracking
│   ├── run_id.py               # Run ID generation
│   ├── models.py               # Run/phase data models
│   ├── otel.py                 # OpenTelemetry traces: live spans, TRACEPARENT into children, when OTEL_EXPORTER_OTLP_ENDPOINT is set
│   ├── otel_hops.py            # Routes, HTTP calls, store queries and child programs as spans; paths and ids scrubbed
│   ├── trace_redaction.py      # What a span keeps: argv without names/free text/paths, the export-time scrub of every span
│   └── system_info.py          # System info collection
│
├── db/                         # The store (#871): one versioned database on SQLite or PostgreSQL
│   ├── __init__.py             # Public API: open_store, Store, upsert, to_db/from_db, migrations
│   ├── bootstrap.py            # StoreLocation: env > config.yaml `database:` > sqlite:///~/.immich-memories/store.db;
│   │                           # redact_url (a URL is never logged with its password)
│   ├── engine.py               # create_store_engine: SQLite pragmas + explicit BEGIN, psycopg 3 pool,
│   │                           # schema_translate_map (symbolic `immich_memories` -> None / the PG schema)
│   ├── store.py                # Store (.begin/.connect/.schema), open_store: one engine per location, upgraded on open;
│   │                           # on_first_open hooks (run once per store per process, outside every lock);
│   │                           # unmigrated_store for status/backup
│   ├── automatic_upgrade.py    # Before a store with a revision is upgraded: an unreleased build stops
│   │                           # (StoreUpgradeHeld), a release copies the SQLite file (last two kept)
│   ├── migrate.py              # Alembic driven in code: upgrade/downgrade under pg_advisory_lock or
│   │                           # fcntl + BEGIN IMMEDIATE; pending_changes, migration_schema
│   ├── migrations/             # env.py, script.py.mako, versions/ (shipped in the wheel; alembic.ini is dev only)
│   ├── metadata.py             # The shared MetaData(schema="immich_memories") and naming convention
│   ├── tables/                 # One module per domain's Table objects: store_meta; session_generations
│   │                           # (0013_session_generations, migrated revocation counts); people (people_registry,
│   │                           # people, people_aliases, people_relationships; 0002_people; the alias's
│   │                           # Immich account, null = primary, 0009_people_alias_accounts); settings
│   │                           # (0003_settings); annotations.py (asset facts, captions, heads, pixels, faces,
│   │                           # cut measurements, motion lines, photo_heads, owner decisions in asset_flags) and
│   │                           # model_answers.py (judgments, Cull verdicts, episode readings/refusals,
│   │                           # library overviews; 0004_annotations); operations.py (pipeline_runs,
│   │                           # phase_stats, automation_attempts, notification_health, asset_scores,
│   │                           # run_attempts, special_days; 0005_operations; pipeline_runs.person_names,
│   │                           # every person a run was about, 0014_run_person_names); banks.py (audience answers
│   │                           # and holds, block vote entries, owner review edits; 0006_banks); places.py
│   │                           # (geocoded_places: opt-in reverse-geocode answers per cell;
│   │                           # 0007_geocoded_places); timing.py (run_spans, run_diagnostics;
│   │                           # 0007_timing). Both 0007s grew from 0006_banks; the empty
│   │                           # 0008_merge_timing_geocoded joins them into one head; findings.py (findings,
│   │                           # finding_pictures, search_limits: recognised events with their
│   │                           # pictures, and search pauses; 0021_findings); tracks.py (track
│   │                           # folders and files, their recordings and exact lines; 0022_tracks)
│   ├── legacy_import.py        # ImportOutcome: what one domain's import_legacy(store, home) did; the
│   │                           # `legacy_import` records in store_meta (read_/write_import_record)
│   ├── inventory.py            # row_counts, present_counts, recorded_revisions, digests: order-free,
│   │                           # backend-neutral per-table content digests (copy checks, restore drill)
│   ├── copy.py                 # copy_store: every table into another store (SQLite <-> PostgreSQL),
│   │                           # batched, one target transaction, serial sequences advanced, digests compared
│   ├── backup.py               # backup_store / restore_store + Manifest: VACUUM INTO / pg_dump -Fc -n on one
│   │                           # snapshot; restore swaps the file or pg_restores the schema, migrates, checks counts
│   ├── status.py               # store_status: revision, head, import record, counts, size; never migrates
│   ├── sqlite_files.py         # connect_sqlite: the one raw sqlite3 factory (WAL, busy_timeout 30 s,
│   │                           # synchronous NORMAL, foreign keys), private_database_path (0600)
│   ├── network_guard.py        # Refuses a SQLite file on NFS/SMB/CIFS unless IMMICH_MEMORIES_ALLOW_NETWORK_SQLITE=1
│   ├── leases.py               # Lease: fcntl lock file on SQLite, pg_try_advisory_lock on PostgreSQL
│   │                           # (automation, PipelineLock, editorial attempt; works across hosts)
│   ├── upsert.py               # upsert(): dialect insert().on_conflict_do_update / do_nothing
│   └── time.py                 # to_db / from_db: naive UTC in the store, aware UTC at the edge
│
├── cache/                      # Local caches and the store-backed banks
│   ├── __init__.py             # Re-exports public API
│   ├── judgment_cache.py       # Reasoning-mode LLM verdicts, keyed by the exact prompt asked (store table `judgments`)
│   ├── embedding_cache.py      # HeadFactStore: head answers (store table `head_facts`)
│   ├── thumbnail_cache.py      # File-based thumbnails; web filenames bind bytes to an account-set fingerprint
│   ├── thumbnail_sizes.py      # The sizes the grid and avatars ask for, and the downscale to them
│   ├── disk_budget.py          # LRU-by-mtime eviction that holds a cache directory to a size cap
│   ├── file_facts.py           # A costly fact about a file (checkpoint digest, track tempo), kept while the file is unchanged
│   ├── prepared_source_bank.py # PreparedSourceBank: prepared sources by key, digest-verified, hard-linked
│   │                           # into the run, capped by disk_budget (`<cache>/prepared-sources`)
│   └── video_cache.py          # Downloaded video file cache
│
├── store/                      # Repositories over the store's annotation tables: every banked fact and reading
│   ├── caption_provenance.py   # What served each caption (served /models row + control digest), grouped
│   ├── motion_lines.py         # The motion line per video, keyed by picture, producer and source digest,
│   │                           # with what produced it (question, keyframes, admitting residual)
│   ├── library_overviews.py    # Read-only: the library's own account of a period, written by cataloguing
│   ├── library_catalogue.py    # The only writer of that table: content-addressed period accounts
│   ├── owner_decisions.py      # The only writer of the owner's per-picture decisions (clear hold,
│   │                           # never use): `source='owner'` rows in `asset_flags`, one per picture
│   ├── face_readings.py        # What was read about a face on a photo, kept for that picture, face and reader
│   ├── photo_heads.py          # Heads found on a photo that Immich has no face for: one row a photo, for the
│                               # picture that was read and the finder that read it (0023_photo_heads)
│   ├── person_bodies.py        # Where a person stands on a photo, or that they aren't whole on it (0024_person_bodies)
│   ├── photo_eyes.py           # Where the eyes of a face are, or that none were found (0025_photo_eyes)
│   ├── cut_measurements.py     # What a cut measures and banks: a Live Photo's motion residual, a
│                               # clip's speech regions and a Live burst's companion clock offsets,
│                               # keyed the same way (a missing row is "not measured", never
│                               # "measured as nothing")
│   ├── legacy_annotations.py   # import_legacy(store, home): annotations.sqlite + judgments.db, read-only,
│   │                           # keys kept, idempotent; the only reader of those files; verify_legacy
│   ├── legacy_imports.py       # The import registry (people -> annotations -> operations -> banks; one per domain):
│   │                           # run_import (resumable, per-importer fingerprint records), verify_import,
│   │                           # import_on_first_open (the CLI/UI enable it after the config loads; a lease
│   │                           # makes concurrent starts import once)
│   ├── legacy_paths.py         # YAML/environment path settings for importers, without runtime tier or store setup
│   ├── legacy_verify.py        # verify_rows: every legacy key in the store with equal values
│   ├── audience_bank.py        # The audience bank's rows: answers by answerer + evidence key, hold slots
│   │                           # (permanent / text) per picture, merged a batch per transaction
│   ├── vote_banks.py           # VoteBank: a block vote bank (memory-worthy, thesis-fit) per case key;
│   │                           # save() writes only the entries changed since the last save
│   ├── owner_edits.py          # The owner's review edits before a render, kept whole per edit id and
│   │                           # read back by attempt (`runs why`)
│   ├── legacy_banks.py         # import_legacy(store, home): the structure-banks/ JSON files and
│   │                           # <film>.owner-edits-<id>.private.json, read-only, idempotent;
│   │                           # verify_legacy (owner edits exact, holds at least as strict)
│   └── batches.py              # id_in/in_chunks (one array parameter on PostgreSQL, IN slices under
│                               # SQLite's bind limit); bank_rows/upsert_rows: one transaction per batch.
│                               # Producers bank in batches (PendingHeadFacts, PendingMeasurements,
│                               # judgment_cache's shared bank): a crash costs at most one batch
│
├── triage/                     # The pinned DINOv2 ONNX encoder, its eight context heads, and `liveliness.py`: how lively a picture looks
│
├── people/                     # The library's people graph (counts and dates, no pixels)
│   ├── signatures.py           # Tiers, onset, twins, duplicates, dyads, owner curve pairing
│   ├── graph.py                # build_graph(): Immich roster + co-occurrence -> PeopleGraph
│   ├── companion.py            # The people registry's writers (scan, confirm, add, relate, bind/unbind), each one
│   │                           # store transaction under the registry row lock; confirmed beats inferred.
│   │                           # A scan carries every header key it does not own (groups, owners, declined links)
│   ├── owner.py                # Account owners: the scan's guess (`owner`) beside the confirmed answers (`owners`)
│   ├── registry_store.py       # The registry document <-> the people tables (the only code that knows the rows)
│   ├── account_ids.py          # A person's ids: one flat list (primary account) or one list per account
│   ├── transfer.py             # people export/import (validated, ids kept) and import_legacy(people.yaml)
│   ├── evidence_graph.py       # ~/.immich-memories/people-graph.json: scan measurements, a derived file
│   ├── childhood.py            # child_until(): the day somebody stops being a child, by birth date or role
│   ├── expression_window.py    # The earliest day a people condition can hold, from birth dates
│   ├── kinship.py              # suggest_relationships(): what the confirmed tree implies (grandparents,
│   │                           # aunts/uncles, cousins, in-laws, shared-parent siblings), with the chain;
│   │                           # pure, never stored until somebody accepts one (#2795)
│   ├── family_tree.py          # family_tree(): the People page's tree from the confirmed close ties
│   │                           # (rows, couples, families, parentless sibling groups, dotted suggestions,
│   │                           # the count left out); pure, deterministic (#2797)
│   ├── family_tree_layout.py   # place(): x along each row by down/up sweeps and pooled adjacent violators,
│   │                           # each family's children together, couples at the seam of two families;
│   │                           # bar_lanes(): families' lines that would meet go on different heights
│   └── editor.py               # The companion editor's model: the registry as rows, and back; one row per
│                               # pair (a detected link hides once the pair has a real relationship), plus
│                               # kinship's suggestions, computed at read time so the page refreshes them live
│
├── free_text/                  # A film asked for in a sentence (#1436, experimental; design in
│   │                           # docs/designs/free-text-memories.md, user page docs-site/docs/make/free-text.md). Only reading.py and the
│   │                           # model's picks in people.py, linking.py, calendar.py, subject.py and pool_questions.py reach an LLM
│   ├── __init__.py             # The package API (the pool, the reading and the CLI build on it)
│   ├── lexicon.py              # Lexicon Protocol; load_wordnet(): the pinned WordNet 3.0 zip that
│   │                           # `models fetch` writes (free_text.wordnet), digest-checked, read through
│   │                           # nltk; never downloaded at run time. Noun files, plurals, people words,
│   │                           # young people, time periods, roles through their kinds, verb bases,
│   │                           # adjectives, derived nouns, relatives() (own kinds/parts, inherited parts),
│   │                           # synonyms() (the first sense's other everyday names)
│   ├── request_text.py         # request_text(): a request with no words is refused, one rule for the
│   │                           # CLI and the web client
│   ├── answer_contract.py      # Prompt field types/limits and validate free-text replies before voting
│   ├── reading.py              # read_request(): the model picks who/when/where/what from an enum of the
│   │                           # request's own n-grams, 3 field orders, 2-of-3 token votes, where+what
│   │                           # voted as content; choose() (one option, 3 orders), choose_several()
│   │                           # (a list, 2-of-3 per option); Asker Protocol and WireAsker
│   │                           # (llm.query.query_llm with the answer's json_schema, through the async
│   │                           # bridge so it also answers under a running loop)
│   ├── translate.py            # translate(): reading -> link_who -> read_left_out -> link_when -> build_subject ->
│   │                           # link_where (Subject.heads) -> link_facts -> build_pool, as an Ask
│   │                           # (Translation + Pool); household_of(): people file, owner, homes
│   ├── handoff.py              # film_for(): "not possible" -> no film, before any route, unless the
│   │                           # request dates one occasion to one day that has pictures past every
│   │                           # filter but the caption subject (-> that special day); one occasion
│   │                           # of one day (the pool's found day, a one-day date range, or, for a
│   │                           # start-only date, the model's voted "one day or longer") -> special day,
│   │                           # the model picking between the catalogue's occasions that day; a
│   │                           # multi-day window is never one day; else the pool as the film's whole
│   │                           # reach with the request as written subject. Anyone or anything left out
│   │                           # always makes it the pool: no other route carries an exclusion
│   ├── rule_preview.py         # preview_rules(): a dry run asks the editor's rules about the pool
│   │                           # before render, through the run's own functions (source pass, screen
│   │                           # gate, never_auto, carrier sources, video frames); count + hashed ids
│   │                           # per rule; at-cut rules (audience, look-alikes, spacing) named only
│   ├── trace.py                # explain(): READING/WHO/WHEN/WHERE/WHAT/FACTS/POOL/RULES/VERDICT/FILM;
│   │                           # save_with_run(): the run's diagnostics["free_text"] (report builder)
│   │                           # and free-text-trace.private.txt in the attempt directory; the report's
│   │                           # vocabulary (name parts -> role, places, OCR words) and the marks basis
│   │                           # (pool, OCR anchors, admitting step, words read). save_picks(): the
│   │                           # clips generate_memory() was handed
│   ├── marks.py                # marked(): `report --wrong/--missing` on a free-text run: each photo's
│   │                           # admitting stage and pick; missing words read/offered/picked/in the pool
│   ├── printed.py              # ImmichPrintedText: the PrintedText port on Immich's /search/metadata
│   │                           # `ocr` filter (the store banks no OCR text)
│   ├── faceless.py             # faceless(): the pictures with no detected face, through the FaceReader port
│   ├── face_reads.py           # ImmichFaceReader: the pool's FaceReader port on Immich's faces endpoint,
│   │                           # for a "no people" request's pictures no preparation read faces for;
│   │                           # banked with remember_faces, so each picture is read once (#2327)
│   ├── subject.py              # subject_words(): the head noun per coordinated part of the what-spans
│   │                           # (time phrase cut; people, picture words never), -ing activities add
│   │                           # WordNet's derived nouns, "X making" is X. build_subject(): candidates
│   │                           # = those words + own kinds/parts the captions use; people words only when
│   │                           # said or formed from the request; the model votes the main subject (2-of-3,
│   │                           # fallback: the request's words); a quality stays when the model says it
│   │                           # narrows AND captions say it; own parts/kinds are the subject, inherited
│   │                           # parts only for a place. in_caption_language(): a what-phrase whose
│   │                           # head no caption writes, or with a word neither captions nor WordNet
│   │                           # know, is put in English by the reader first; the grammar reads that
│   │                           # (Subject.written keeps the words as written). Subject.heads and
│   │                           # .written feed link_where; the parts that touch are read whole, so
│   │                           # "at night" filed under when still narrows; subject_kind()
│   │                           # (the model's place/animal/thing/activity vote)
│   ├── companions.py           # What a picture must show beside the head noun (Subject.shown): a noun after
│   │                           # a preposition always, one before a noun or a time of day when captions
│   │                           # say it (else `unsaid`, named in the verdict); trips, dates, homes,
│   │                           # people never. pool._beside() keeps the captions showing all of them
│   ├── pool.py                 # build_pool(Translation, LibraryView, ...): the funnel, each Step keeps a
│   │                           # count and a Reason: when; who (a face on the picture itself, strict per
│   │                           # picture, #1954);
│   │                           # printed text (PrintedText port = Immich OCR: anchors' episodes replace
│   │                           # where); where (scopes.py) or Immich's place names; kind of picture
│   │                           # (photographs and videos unless a kind is named); sharpness; computed
│   │                           # selections (farthest trip, first/last per frequent person, faces over N);
│   │                           # one undated occasion's day; subject by caption grammar (main + extent +
│   │                           # other names, minus left-out); company from captions. Verdict possible /
│   │                           # thin (<12) / not possible, naming the filter that emptied it. No model
│   │                           # looks at a picture
│   ├── pool_questions.py       # Text-only votes the pool asks, each gated by grammar: other_names (WordNet
│   │                           # synonyms + caption subject-slot
│   │                           # words the model picks, for a thing only; quality carried; the pool counts
│   │                           # them only as a caption's subject), one_particular_place (GPS required),
│   │                           # printed_words (for OCR; never a where, people or negation word),
│   │                           # one_occasion (a plural is many; facts.occasion_day then checks the library)
│   ├── exclusions.py           # What a request leaves out besides people, in any spaced locale: left_out()
│   │                           # (the model picks from what follows a negation), put in English; taken out of
│   │                           # the reading before the subject, place and facts; dropped on every route
│   ├── scopes.py               # in_place(): at a home (150 m), home of the picture's time, near it (home
│   │                           # radius), or trips detected per home; no GPS stays unless one place
│   ├── preparation_scope.py    # place_filter(): the window's pictures the home scopes can keep, by the
│   │                           # pool's own test, so --ask prepares only those (#2749)
│   ├── people.py               # link_who(): I = the owner for dates, never a face; we adds the partner;
│   │                           # names/roles need faces; plural people = company; a who-span in another
│   │                           # language is put in English first. Someone nobody has is
│   │                           # WhoLink.unplaced, and the request makes no film (pool.nobody_pool)
│   ├── function_words.py       # The words every reader passes by ("just", "this", an article): no
│   │                           # subject, printed word or exclusion
│   ├── linking.py              # Code links the spans: link_when (an age read as numbers, calendar in code; dates question only
│   │                           # with time words, years or people), link_where (one voted place per
│   │                           # phrase beyond the subject's nouns, widest of several), time_cut; each
│   │                           # decision keeps a Reason for the trace
│   ├── calendar.py             # named_span(): the season, month or bare year the model reads, dated by code.
│   │                           # A season is the calendar's (21 June to 22 September), not the season
│   │                           # film's three months; YearlyDays = the same days of every year.
│   │                           # meaning_of_undated(): any time, a look, or a time nobody could date
│   │                           # (linking's settle_undated then makes the request "not possible")
│   ├── library.py              # read_library(): per picture, Immich's date/media kind/places/GPS from
│   │                           # annotation_assets, and the configured producers' caption, doc_docling
│   │                           # label, sharpness and people-file faces via AssetAnnotationFactRepository
│   ├── grammar.py              # Caption grammar: is_about (the subject up to the first verb, and what a
│   │                           # vase, a pile or a field holds), is_thing
│   │                           # (WordNet's noun file), free_tier (captions about the subject),
│   │                           # subject_head (the caption subject's head noun)
│   ├── facts.py                # link_facts(): request words -> places, picture kinds, the sharpness line,
│   │                           # faces over N, first/last/farthest; first_pictures (the onset, never
│   │                           # before birth), last_pictures, home_trips (trips per home of the time),
│   │                           # farthest_trip, occasion_day; LibraryFacts.placed/of_kind/sharp_enough
│   └── homes.py                # homes_over_time(): each year's most-photographed ~200 m cell, a new
│                               # home past 300 m; the configured home base when none shows; Home.held_on
│
├── automation/                 # Smart automation (auto suggest/run)
│   ├── __init__.py             # Public API re-exports
│   ├── candidates.py           # Memory candidate detection
│   ├── candidate_scorer.py     # Tonight's order: what is timely, a day that can't wait, On This Day weekly, the fullest film, short ones last
│   ├── expected_length.py      # Guesses a candidate's film length from its dates and picture count
│   ├── candidate_discovery.py  # CandidateDiscovery: one library snapshot -> ranked candidates and detector notes
│   ├── event_detectors.py      # Event-based detectors (activity bursts)
│   ├── calendar_detectors.py   # Calendar-based detectors (monthly, yearly)
│   ├── season_holiday_detectors.py  # Season that just ended, holiday across years
│   ├── album_detector.py       # New or grown Immich albums, including manual film history
│   ├── album_trips.py          # Which albums are trips (20 new reads a night, remembered) and which
│   │                           # journeys have a film, so a trip and its album are never both proposed
│   ├── backfill_detector.py    # Months with no film yet, quiet-night filler
│   ├── person_detectors.py     # Last month's film per close person
│   ├── closeness.py            # Registry tier/role -> score weight for people films
│   ├── material.py             # Window picture counts the detectors above read
│   ├── discovery_extras.py     # The Immich reads behind them, each failure a note
│   ├── extra_detectors.py      # Runs the five new detectors over one snapshot
│   ├── special_day_material.py # How many pictures of a due special day a film may use, read by its admission rules
│   ├── special_day_scan.py     # Scheduled scan for days with an occasion (skips trips, holidays), titled per occasion
│   ├── reasons.py              # because(): an English reason that keeps its template and values, which
│   │                           # web/src/lib/reasons.ts words in the interface language
│   ├── variety.py              # Cadence and rotation rules for candidates
│   ├── failure_backoff.py      # Failure waits and readable labels for skipped films
│   ├── models.py               # Typed values returned/persisted by automation
│   ├── generation_request.py   # Typed boundary from candidates to the `generate` CLI
│   ├── state_store.py          # Automation attempts in the store; failure streaks for backoff
│   ├── lease.py                # AutomationLease: one automation decision at a time, across processes
│   ├── interrupted_attempts.py # Attempts a dead process left running: ended interrupted, one notice
│   ├── phase_log.py            # Logs a generation child's stored phase events while it runs
│   ├── scheduler_in_use.py     # Which scheduler drives auto runs: built-in timer, system unit or external trigger
│   ├── library_fill.py         # After the scheduled film: prepare unprepared pictures newest first until
│   │                           # automation.prepare_hours; yields to a live run, resumes from the store
│   ├── month_readings.py       # One month's readings for the fill: banked, settled, later, or the model down
│   ├── month_omissions.py      # Pictures a month was read without because they can't be read, so it is read again after
│   ├── start_outage.py         # The start's wait for an Immich that restarts, shared by check and choice
│   ├── last_trigger.py         # Per-host stamp of the last POST /api/trigger, for auto status
│   ├── status.py               # Cooldown gate + read-only AutomationStatus contract
│   ├── delivery_retry.py       # Durable state for one pending delivery retry
│   ├── notification_state.py   # Durable, sanitized notification delivery health (store row id 1)
│   ├── catalogue.py            # The special-days catalogue in the store: load/save, entries, scope
│   ├── trip_input_cache.py     # Durable, identity-checked inputs for auto trip discovery
│   ├── notifications.py        # Apprise notifications, titled and worded in the film's language
│   ├── runner.py               # Auto-run orchestrator (lease, subprocess, attempt record)
│   ├── in_process_scheduler.py # Daily timer inside the UI/Docker process
│   ├── runtime_provenance.py   # Which code a scheduled job actually ran: version, commit, checkout age
│   ├── local_network_check.py  # macOS: one-shot launchd check that a scheduled job can reach a LAN Immich
│   └── system_scheduler.py     # OS scheduler integration (launchd/systemd/cron)
│
├── operations/                 # Public lifecycle contract + read-only ops reports
│   ├── auto_output.py           # Private complete child transcripts, addressed by automation attempt
│   ├── call_families.py        # family_of()/calls_by_family(): model calls grouped by stage family
│   ├── cut_progress.py         # Stage counts, pass identity, freshness and measured estimates shared by UI/CLI;
│   ├── phase_heartbeat.py      # Repeats the last phase event every 30 s so a long step never goes silent
│   │                           #   read_latest_attempt/live_progress_of: any process reads a cut's progress
│   ├── editorial_runs_budget.py # editorial-runs held to cache.editorial_runs_max_size_gb, unread attempts first
│   ├── attempt_size.py          # an attempt folder's size noted at finish, so the budget does not walk it again
│   ├── run_index.py            # A run id resolved to its attempt directory (store table run_attempts);
│   │                           #   record_cut_run: `generate --no-render` keeps its cut as a run
│   ├── store_import.py         # import_legacy(): cache.db run/automation/score tables, the by-run
│   │                           # index and special-days.json into the store, read-only, idempotent
│   ├── groups_in_cut.py         # The groups a cut's film shows, for the storyboard, the cut page and the pool
│   ├── groups_on_film.py        # A cut's clips with its groups in place, for the storyboard's times before a render
│   ├── candidate_fates.py       # Saved pool outcomes + decision-log reader shared with runs why
│   ├── cut_review.py           # The model polish record per shot (swaps, protections, refused offers)
│   ├── cut_revisions.py        # Owner edits to a saved cut (incl. pool additions) as numbered revisions
│   ├── cut_album.py            # A saved cut as one Immich album per run, kept by id (never by name)
│   ├── album_stills.py         # Photos-only album: each video as one still of its shot, stacked under it, reused
│   ├── revision_render.py      # A revision projected onto the cut's render inputs, as the render reads it
│   ├── storyboard.py           # A saved cut as shots in playback order, their intervals and moment siblings
│   ├── feedback_marks.py       # What somebody thought of a finished film, kept on its run: where, what, and why from a short list
│   ├── feedback_text.py        # The text to share about it: numbers and the app's own words only, so nothing identifying can be in it
│   ├── film_parts.py           # A finished film by shot number or second: its shots, groups, ramps, cards and the joins between them
│   ├── film_storyboard.py      # A rendered film's storyboard: its cut with the review edits and the shot times (pipeline_runs.shot_times) it was rendered with
│   ├── extra_picture_note.py   # What `runs why` says of a picture looked at to support a group
│   ├── story_view.py           # The stories a cut tells, heaviest first, from plan.private.json
│   ├── picture_holds.py         # What holds a picture + the owner's decision, for the pool, storyboard and CLI
│   ├── caption_origins.py      # One picture's caption origin, and the run's distinct-origin line
│   ├── phases.py               # OperationalPhase / PhaseEvent: stable outer lifecycle
│   └── storage_report.py       # build_storage_report(): output + cache storage inventory (`runs storage`)
│
├── planning/                   # Media-aware duration planning
│   ├── auto_duration.py        # decide_memory_duration(): Auto length fitted to discovered media, CLI and UI;
│   │                           # a day's capacity is its distinct shots (`distinct_shots.py`), no flat per-day cap
│   ├── event_shots.py          # How many shots one event holds: close pictures count when their thumbhash differs
│   ├── one_event.py            # is_one_event(): a special day, or an album of one day or two in a row
│   ├── distinct_shots.py       # is_new_shot()/distinct_shots(): the one rule for a further frame counting as
│   │                           # its own shot, shared by auto_duration's capacity and the depth fill's admission
│   └── memory_length.py        # default_duration_for_type(): the length a memory type asks for, one resolver for every surface
│
├── config/                     # Configuration: the models, how a config loads, and what loading says
│   ├── __init__.py             # Re-exports Config, get_config and the section models most callers need
│   ├── loader.py               # Config loading: env > config.yaml > database > deployment defaults > schema defaults
│   ├── sources.py              # describe_settings(): every leaf key's value (secrets masked), source and exact override
│   ├── presets.py              # Named presets (`preset: fast`) that fill several knobs at once
│   ├── tiers.py                # One resolved product tier: reader, preparation producers, Laya
│   ├── unsupported.py          # Keys out of the documented config (tier-owned, internal, merged, moved, ignored): warned until 2.0;
│   │                           # UPCOMING: read from every source, offered on no page until something acts on them
│   ├── compute.py              # Inference capability discovery, separate from video encoding
│   ├── endpoint_policy.py      # Local-address policy for operator-configured service endpoints
│   ├── load_warnings.py        # The warnings a config load gives, collected for the Settings page
│   ├── unknown.py              # Key-only diagnostics for settings the nested models ignore
│   └── models/                 # One section model per domain
│       ├── resources.py        # Resources a run uses: Immich server, cache, hardware (+ config.yaml `${VAR}` expansion)
│       ├── analysis.py         # Source admission and the expected seconds per clip
│       ├── auth.py             # Authentication config model (basic, OIDC, header)
│       ├── automation.py       # Running unattended: trips, automation, notifications, upload
│       ├── editorial.py        # The store-backed editorial planner's settings
│       ├── editorial_preparation.py # The annotation producers editorial selection uses
│       ├── free_text.py        # free_text: where the pinned WordNet corpus lives and comes from
│       ├── inference.py        # Where image-model facts come from: in process, or the inference service
│       ├── llm.py              # LLM provider settings (shared by analysis and titles)
│       ├── network.py          # The three third-party hosts a run may reach; all off by default
│       ├── render.py           # What the video looks like: defaults, output, title screens, photos
│       ├── server.py           # UI server bind settings + secure-by-default host rule
│       ├── updates.py          # `updates.check_daily`: the opt-in daily release check
│       ├── soundtrack.py       # Music under a memory: local library, MusicGen, ACE-Step
│       └── triage.py           # Triage heads: cheap per-picture categorization that nominates, never vetoes
├── deployment_config.py        # Editable tier/service defaults supplied by deployment infrastructure
├── settings_store.py           # SettingsStore: the `settings` table, Fernet secrets under IMMICH_MEMORIES_SECRET_KEY;
│                               # load_stored_settings (bootstrap-safe, never via get_config)
├── settings_edit.py            # save_settings (the UI/CLI write path, database only), move_to_database (`config move-to-db`)
├── local_inference.py          # App-owned llama.cpp lifecycle and shared local audio memory lease
├── local_reader_process.py     # Lifetime-pipe supervisor reaps the model after app crashes
├── generate.py                 # End-to-end generation orchestrator
├── generate_clips.py           # Clip extraction, probing, cleanup
├── generate_delivery.py        # Immich upload + delivered/pending/failed run state
├── ending_timing.py            # All of the ending's timing, read by the planner, both renderers and the mix
├── delivery_timestamp.py       # The date a film is filed under: the end of what it is about, or when it was made
├── generate_downloads.py       # Parallel asset downloads
├── generate_music.py           # Music resolution, AI generation, audio mixing
├── generate_music_first.py     # Music made before the film is drawn, and its beats
├── generate_photos.py          # Photo rendering, budget allocation, clip merging
├── generate_canvas.py          # The one pixel canvas a render uses, its automatic orientation read from the cut
├── generate_soft_look.py       # Which renders join their shots and cards through the film's own pictures
├── generate_dynamic.py         # Which of a cut's planned units the render draws, and for how long
├── generate_face_run.py        # Draws the run of a person's faces, one photo in memory at a time
├── generate_groups.py          # Draws a group around one of the film's photos
├── generate_speed_ramp.py      # A planned speed ramp as one clip of the film, with the video's own sound where it plays normally
├── generate_extra_pictures.py  # The files of the extra pictures a film shows, checked again: ruled out, gone or hidden since means none
├── generate_shot_layout.py     # The run's shared slots as selection decided them, laid out before preparation
├── generate_privacy.py         # GPS anonymization, fake names/cities, trip titles
├── generate_progress.py        # Adapters from pipeline progress to caller-supplied callbacks
├── generate_settings.py        # Assembly/title settings, assembler creation, music, upload call
├── generate_timeline.py        # Final-duration validation + content budget guards
├── pinned_models.py            # One digest-pinned artifact table: `models fetch` and the inference service both read it
├── pinned_download.py          # The one download of a pinned file (models, music, fonts): retries, font and WordNet mirror, redirects, digest
├── model_bundle.py             # Bake all CUDA small-model weights into an immutable image directory
├── filename_builder.py         # Output filename generation
├── http_deadline.py            # One deadline for a whole request: the connection is shut when its time is up
├── timeperiod.py               # Date range utilities
├── security.py                 # Input sanitization, secret files, credential fingerprints
├── process_scratch.py          # Each process's own locked scratch folder; the start-up sweep of dead ones
├── locked_file.py              # file_lock(): one writer at a time on a file several processes rewrite
│                               # (the SQLite migration lock, the place-name cache)
├── i18n.py                     # Internationalization
├── operational_warnings.py     # Warnings as `warn.<code>?params`, worded in the film's language where read
├── progress_text.py            # Progress headings as a stage key + params (`stage.<key>?params` as one string),
│                               #   worded by the web client (web/src/lib/stages.ts) and in English for the CLI
├── i18n_places.py              # Country names in the film's language (CLDR, offline)
├── place_names.py              # Offline island boxes and short island/region names
├── place_name_translations.py  # Island and region names for the languages whose titles take no preposition
├── place_phrases/              # Per-language trip-title place phrases, one module per language; none = no preposition
├── locales/                    # Fourteen languages: messages.po for films, ui.po for the interface
├── preflight.py                # Dependency checks
├── preflight_llm.py            # LLM and reader endpoint checks (Ollama, OpenAI-compatible, Anthropic, local reader)
├── preflight_immich.py         # Immich connection and least-privilege diagnostics
├── setup_capabilities.py       # ACE-Step profile memory advice and synthetic audio validation
├── preflight_compute.py        # Inference GPU health/device evidence, without changing requested tier
├── preflight_network.py        # One row per outside host the config allows; silent when none
├── preflight_effects.py        # Which effects the settings, the tier and the rendering machine leave a film
├── preflight_render.py         # Authenticated worker version and render capability check
├── preflight_output.py         # Output directory source (env vs config.yaml) + container-mount warnings
├── preflight_run.py            # Pinned models + writable output dir; `generate`/`prepare` and the web
│                               # Cut (`memory_run.install_refusal`, before the pool loads) refuse to start
├── preflight_homebase.py       # Trip setup checks that read no library and expose no coordinates
├── preflight_accounts.py       # One row per extra Immich account (`immich.accounts`), no key printed
├── preflight_settings.py       # Names saved settings the loader ignores (`auth.*`, `server.*`, `${VAR}`)
├── preflight_sign_in.py        # Sign-in row: warns on a basic-auth password under 12 characters
├── preflight_laya.py           # Laya row: warns when a gpu/full tier has no Laya checkpoint or runtime
├── startup_checks.py           # What `ui` refuses to start with (weak session secret/trigger token, unsafe FORWARDED_ALLOW_IPS)
├── update_check.py             # Is a newer release out: release list from GitHub, channel rules, install method, daily cache in store_meta
├── logging_config.py           # Logging setup
├── progress_lines.py           # StageLines: a plain (non-TTY) log keeps a counted stage's start, quarters and end
└── _version.py                 # Auto-generated by hatch-vcs (do not edit)
```

## Key Classes & Their Relationships

### Independent reader work

`judgments/reader_concurrency.py` bounds model-reader jobs and copies the run's
cancellation and metrics context into each worker. Each job owns a text judge
and audit directory; completed call records are merged in source order.
`polish/block_votes.py` commits vote-bank updates on the caller thread.
`stories/period_account.py` overlaps independent monthly readings. The story planner
uses prepared captions inside each funded story's shortlist without another model
inventory. `judgments/prompt_pages.py` bounds the remaining text request pages.
Prompts and judgment identities do not include the concurrency setting.

How many jobs overlap comes from `llm.providers.reader_concurrency`, which reads
the endpoint when `llm.reader_concurrency` is unset: one job for a model on this
machine or this private network, four for a hosted one. `llm/single_flight.py`
keeps the bank's deduplication under concurrency, so two jobs carrying the same
judgment key cannot both pay for it. `llm.provider_failure.THROTTLE` is the shared
pause a 429 puts on every reader at once, and `retry_wait` spreads each caller's
own wait so they do not retry in lockstep.

`llm.providers.structured_output_enabled` selects schema enforcement from the named request:
local `episode_reading` requests retain prompt-only JSON to avoid the measured decoder stall,
while free-text, title and account schemas remain enforced. Explicit endpoint settings win.
OpenAI-compatible and Ollama transports use the same decision; text judgment keys carry the
effective schema and model identities version the request policy so stale answers are not reused.

### App-owned local reader

`LLMConfig.enabled` gates every request. An enabled reader with a blank `base_url` uses
`local_inference.LocalModels` on Linux or macOS; a URL forwards to the configured dialect.
The managed process binds loopback with a private API key and starts lazily. A small
`local_reader_process` supervisor watches the app's lifetime pipe and stops the native process
group even when the app crashes or receives SIGKILL; ordinary shutdown reaps the supervisor too. Its bank identity
uses model/projector SHA-256 digests and context length, independent of its ephemeral port.
`models fetch` installs the pinned default Gemma GGUF and projector; custom paths stay explicit.

A process-wide lease serializes requests across event loops and hands memory to local ACE-Step
and Demucs only after the reader process group has stopped. Audio drops its pipeline and native
allocator caches before releasing that lease. Cancellation drains native work before unlocking;
external API servers are never unloaded by this lifecycle. The next read restarts the model.

### Pipeline Flow (story-first)

Videos and photos are one pool, and the editor cuts from it:

```mermaid
flowchart TD
  command["generate or web Cut"] --> build["build_smart_pipeline"]
  build --> planner["RuntimeEditorialPlanner"]
  planner --> preparation["Prepare source evidence"]
  preparation --> cards["Read events and build cards"]
  cards --> selection["Plan stories and select shots"]
  selection --> timing["Certify source timing"]
  timing --> projection["Project render inputs"]
```

`photos/encoding.py` resolves each photo intermediate after its gain map has been decoded.
The generation caller supplies output settings, format overrides and hardware capabilities;
SDR sources and SDR films use H.264, while an HDR source in an HDR film retains PQ HEVC.
Title rendering and system diagnostics check the cached GPU probes before loading title kernels.
CLI generation records its run before connecting, then captures hardware diagnostics only after
Immich answers, so connection failures still have history without paying for GPU startup.

`titles/map_tiles.py` owns satellite tile fetching and the bounded decoded-pixel cache.
Map animations reuse tiles across frames and release both caches when a card finishes or fails.
While a frame renders, `TilePrefetcher` fetches the tiles of the next views, one request per tile,
within the decoded-tile budget. A tile host that refuses (a 4xx, a refused connection) or a tile that fails
every attempt stops the card asking: its frames take the grey fallback.

### Assembly Flow

```mermaid
flowchart TD
  cut["Selected clips and title settings"] --> titles["TitleScreenGenerator"]
  cut --> engine["AssemblyEngine"]
  titles --> engine
  engine --> ffmpeg["Streaming assembly and FFmpeg"]
  ffmpeg --> audio["AudioMixerService"]
  audio --> film["Validated film"]
```

## Configuration

- `Config` (config/loader.py): env > `~/.immich-memories/config.yaml` (tiered YAML, see above) > the
  store's `settings` table > deployment infrastructure defaults > schema defaults. `config.yaml` is operator-owned: the app writes it only for
  `config move-to-db`. The UI and `immich-memories config` save through `settings_edit.save_settings`,
  which refuses keys env or the file override and bootstrap keys (`database.*`, `auth.*`, `server.*`), values with `${VAR}`, and a new credential URL without its credential. The database source
  is opened from env + the file's `database:` block only, so it never recurses into `get_config()`.
  `config.sources.describe_settings` is the per-key source report the settings page and
  `config show` render.
- `deployment_defaults` (deployment_config.py): `IMMICH_MEMORIES_DEPLOYMENT_*` supplies service
  endpoints below the saved settings source, so Compose/Kubernetes wiring stays editable in
  Settings. `deployment_tier` is the exception: `IMMICH_MEMORIES_DEPLOYMENT_TIER` (Compose `TIER`)
  sets `tier` ranked with the environment, so `.env` and the file can't disagree; a file or saved
  `tier` it replaces is named in a warning, and Settings shows it as env-set. Explicit reader
  activation is required for Full. Preflight reports inference compute separately from video encoding.
- `AssemblySettings` (assembly_config.py): video assembly parameters
- `PipelineConfig` (runtime/smart_pipeline.py): the per-run switches the editorial route reads

## Data Flow

```mermaid
flowchart TD
  immich["Immich asset metadata"] --> selection["Editorial selection: asset and interval"]
  selection --> material["Downloaded and prepared source material"]
  material --> assembly["Assembler"]
  assembly --> film["Final MP4"]
```

## Configuration Tiers

Config is organized in 3 tiers (see `config/loader.py`):

- **Tier 1** (top-level YAML): `tier`, `preset`, `immich`, `defaults`, `output`, `audio`, `title_screens`, `cache`, `upload`, `trips`, `network`, `photos`
- **Tier 2** (under `advanced:` in YAML, `TIER2_SECTIONS`): `analysis`, `speech`, `hardware`, `llm`, `musicgen`, `ace_step`, `server`, `auth`, `automation`, `notifications`, `triage`, `editorial`, `inference`
- One `llm` section supplies every model call, including film titles.

At runtime, all sections are flat fields on `Config` (e.g. `config.analysis`).
Both flat and nested YAML formats are accepted.

These YAML layers are not the product `tier` (`config/tiers.py`): `nas` (inexpensive CPU classifiers), `gpu`
(every light model, no LLM) or `full` (plus an enabled local or server LLM). The product
tier owns `editorial.reader`, `editorial.preparation.tier`, `editorial.laya_audience` and
`editorial.detectors_enabled`; none is a setting (`config.unsupported.TIER_OWNED`). Keys that left
the documented config stay readable until 2.0: `warn_unsupported_keys` names each one a source set,
before the preset and tier assign fields, `describe_settings` lists them only when set, and
`scripts/check_config_docs.py` refuses them on the reference page.
`auto` resolves from inference capability and the configured LLM; conflicting legacy preparation
settings are ignored with a notice. A save stores only the keys that changed, so an automatic
config never becomes a machine-specific pin. Internal metadata-only component fixtures remain
available without exposing a fourth product tier. The real-Immich gate uses NAS with pinned CPU models.

The tiers are a YAML layout, not a code layout. The section models are grouped by
domain across the `config/models/` modules (resources, analysis, render,
soundtrack, automation, llm, auth, server), and `Config` in `config/loader.py`
assembles them into one flat settings object. A file naming a key of the removed
clip scorer (`_REMOVED_CONFIG_KEYS`) or a removed section (`_REMOVED_TOP_LEVEL_SECTIONS`) loads:
the key is dropped with one warning naming it, never a crash.

## Render worker (S1)

`services/render-worker/immich_memories_render_worker/` owns the authenticated
versioned job API. `admission.py` names a job after its cut (`memory_key` plus
the binding digest) and refuses an envelope that drifted from the binding it
carries, before any byte is fetched. `jobs.py` serializes GPU work, validates
artifacts (one decode per film, reused when the renderer already decoded it),
records the film's SHA-256 and sends it as `Repr-Digest`, enforces the job deadline and sweeps scratch at boot; `store.py`
keeps atomic job transitions behind a repository contract ready for a future
PostgreSQL implementation, with a per-job JSON record so a restart can say a
render died with its process. `native.py` and `native_plan.py` adapt selected
cuts to the existing generator: a missing NVENC is a recorded degradation, a
changed selection is a refusal. The app hands a cut to it when `render.worker_base_url` is set
(`generate_render.py`, `processing/remote_render.py`; `preflight_render.py` checks the worker's
version and capabilities first); deployment files are `services/render-worker/compose.yaml` and
`kubernetes.yaml`. Both worker entrypoints configure logging at start, so a job's Python log
reaches the container log next to the native runtime's stderr.

The Kubernetes base separates the optional one-off CLI writer (`base/job.yaml`) from
scheduled HTTP triggers (`base/cronjobs.yaml`). The app Service selects only `web-ui` pods;
CronJobs reach its 8080 backend through a scoped egress rule and never mount the store PVC.
App and init runtime caches share the persistent data claim at `~/.cache` as well as the
settings path; the Terraform deployment uses the same layout. App, batch, inference, captioner
and worker pod contexts use `OnRootMismatch` for `fsGroup` changes so remounting an initialized
volume preserves private scratch permissions; Terraform sets the same policy.

## Conventions

- **Capture time**: order and gaps read the instant (`fileCreatedAt`); every day, month and year
  reads the picture's own clock, `Asset.local_taken_at` (Immich's `localDateTime`, the clock its
  timeline shows). A naive `DateRange` bound is a calendar time on that clock and holds its whole
  last second; an aware bound is an instant. `SearchService.search_metadata` asks Immich for a
  calendar window 14 h wider each side and keeps what the picture's clock puts inside. Unit and
  carrier `taken` strings carry that clock; annotation lines and the moment wall keep the instant,
  the identity banked episode readings are keyed on. Three readers keep the stored UTC instant on
  purpose and are approximate near midnight: `--ask` day matching, the people graph's eras and
  arrival months, and the automation statistics counts (month-level eras and threshold counts do
  not move, and `--ask` is experimental).
- **Max file length**: 800 lines soft / 1000 hard (enforced in CI via `make file-length`)
- **Max complexity**: Xenon grade C (<=20 cyclomatic complexity, `make complexity`)
- **Cognitive complexity**: complexipy ≤15 per function (`make cognitive-complexity`)
- **Makefile**: Single source of truth for all commands (CI, pre-commit, AGENTS.md)
- **Composition**: Top-level orchestrators compose service objects via constructor injection
- **Re-export shims**: Only in `__init__.py` — never in regular modules
- **No `_`-prefixed overflow files**: All files have descriptive names
- **Private helpers**: Prefixed with `_`, same package
- **Tests**: `tests/` directory, run with `make test`
- **Free-text evaluation**: `tests/free_text/prompts/*.json`, one recorded prompt per file (the request, the model's banked answers keyed by a phrase of their question, the expected spans/links/subject/funnel/pool/verdict/film); `test_prompts.py` translates each against the invented household in `eval_library.py`, the model faked once in `banked.py` (`recorded()`)
- **Integration tests**: run manually with `make test-integration*` (per-suite folders under `tests/integration/`, see AGENTS.md); also run on the self-hosted GPU runner. Not a pre-commit hook.
- **Real-Immich gate**: `make test-immich-gate` (`tests/integration/immich_gate/`: compose file, `seed.py`, `media.py`) runs on every PR against Immich v2 and v3 in Docker, each with the store on SQLite and on PostgreSQL (`IMMICH_GATE_DATABASE`; `.github/workflows/immich-gate.yml`, required check `Immich Gate`); the pinned images (the throwaway `postgres:16` included) ride in the Actions cache per version, filled once by the workflow's images job (`scripts/immich_gate_images.sh`, `make immich-gate-cache-key`/`immich-gate-fetch`/`immich-gate-save`); every pull retries a registry's 5xx through `scripts/docker_pull.sh`.
- **Launch check per backend**: `make launch-check-ci` (SQLite) and `make launch-check-ci-postgres` (each launch workspace gets its own schema in `IMMICH_MEMORIES_E2E_DATABASE_URL`); CI job `Hermetic Launch Check (sqlite|postgresql)`. `scripts/with_throwaway_postgres.sh` starts the throwaway `postgres:16` for this, `make test-store` and the gate.
- **Container e2e**: `make test-container` (`tests/container/`, marker `container`) builds the image and runs it from `docker-compose.yml` on a legacy volume: first-start import and `store import --verify`, `store backup`/`restore` in the image, the trigger API called by the CronJob's curl. `CONTAINER_E2E_DATABASE=postgresql` switches on the compose file's PostgreSQL example; CI job `Container E2E (sqlite|postgresql)`.
- **Docs tracks**: `scripts/docs_release.py` picks a ref per track from the published releases: stable at the root (the newest 1.x final, or the newest release before one exists), the newest newer candidate at `/next`, the latest nightly's commit at `/dev`. `docs.yml` builds each tree from its ref and publishes them as one Pages artifact on every release, nightly or manual deploy. Large static media identical to the stable ref's is linked from the root tree, and `/dev` links the candidate's copy of what was remade since (`scripts/docs_shared_media.py`, `useMediaUrl`), and the assembly fails above 900 MB.
- **Nightly**: `nightly.yml` builds `main` daily when `scripts/nightly.py` finds commits since the commit named by the rolling `nightly` prerelease. It then calls `release.yml` with channel `nightly`: the same jobs as a release, with `if:` conditions for what a nightly skips (the approval environment, the version tag, PyPI) and what it does instead (`nightly` image tags, the `nightly` git tag, the rolling prerelease); `image-maintenance.yml` prunes `nightly-YYYYMMDD` image versions after 14 days (`scripts/prune_nightly_images.py`).
- **CI scope**: `scripts/ci_scope.py` (`make ci-scope`) sorts a pull request's diff into one output per heavy job (unit, package, launch, its PostgreSQL legs, immich, render worker, extras, store, container, docs); each job in `ci.yml` and `immich-gate.yml` reads its output in its `if:`. Build files, workflows and unknown paths run everything; a push to `main`, the release and the nightly (which call both workflows) are never scoped. Required checks are the rollups `CI Success` and `Immich Gate`.
- **Pre-commit**: gates run when a staged file is one of their inputs; `scripts/hook_scope.py` (`make hook-tests`) runs the unit tests the change can affect, from a per-test coverage map in the shared git directory, and the whole suite when unsure. `make ci` or `HOOK_FULL=1` runs everything

The web sidebar links Memory, Suggestions, Runs and Settings. Every action in the client is the
CLI: a cut is `generate --no-render`, a render is `runs render [--revision N]`, a people scan is
`people scan`, a music preview is `music preview`, a sentence's preview is `generate --ask --dry-run`, each run by `web/jobs.py` as a child process
whose progress the page follows over SSE. The review page (`web/src/routes/runs/[run_id]`) reads
the saved cut (`operations/storyboard.py`, `cut_review.py`, `story_view.py`), keeps the owner's
edits as numbered revisions in the attempt directory (`operations/cut_revisions.py`), and renders
one through the same projection the CLI uses (`operations/revision_render.py`,
`generate_saved_cut.py`). The pool's ticks are the owner's last pass, saved as a revision too:
added pictures are made playable by `processing/added_material.py` (a Live Photo's motion stitched
through `motion_renderings`) and the film grows to hold them; nothing is selected again.
Suggestions use `AutoRunner`; nothing owns a separate job store.

`model_acquisition.py` supplies the configured-tier artifact plan to both `models fetch`
and the first-start web card. `GET /api/v1/models` verifies local pins and inspects the offline
HF cache without acquiring anything. Only explicit `POST /api/v1/models/fetch` starts the
existing CLI as a `models` job through the shared runner, preserving auth, origin checks,
serialization, cancellation and error logs. Acquisition never toggles runtime download policy.

**Web client (`web/` at the repo root, served from `src/immich_memories/web/client`).** SvelteKit
static SPA with `@immich/ui` (MIT; its logos and store badges are Immich trademarks, stripped at
build time and gated by `scripts/check_web_brand.py`). It talks only to `/api/v1`; the server
pages it replaced redirect to `/app/...`. The build is not committed (#1580): the release job
and both Docker images build it, `hatch_build.py` refuses a wheel without it, `make dev` builds it
for a checkout, and until then `/app` answers 503 naming `make web-build`. `make web-check` fails
on a stale OpenAPI contract or TS types, a client that no longer builds, or a shipped Immich brand
asset. Import-linter keeps
`immich_memories.web` from importing the CLI, and the core packages from importing the web
server. Labels are `t('...')`/`N_('...')` in Svelte and land in the `ui.po` catalogues
(`make ui-catalogues`).

## Run diagnostics

`tracking/timing.py` buffers context-local spans and logs. Preparation, reader, discovery and render
boundaries share it; worker pools propagate context. `run_observations.py` owns the CLI lifecycle from
before discovery through failure or completion. `span_store.py` persists spans and diagnostic context
through Alembic revision `0007_timing`, on SQLite or PostgreSQL. No span writes to the database.
`peak_memory.py` gives each span of a measured run its peak RSS, own and with child processes: the
`ru_maxrss` lifetime high at both ends, plus one sampler thread (libproc on macOS, /proc on Linux).
`otel.py` makes each measured span an OpenTelemetry span too, exported as it closes by the SDK
when the standard `OTEL_EXPORTER_OTLP_ENDPOINT` is set (the API's no-op tracer otherwise). The run's
root span opens at process start and closes after its outcome is saved, carrying status and LLM
spend. Parents put their current span in a child's `TRACEPARENT` (web jobs, scheduled generation),
so a run joins the trace that started it; `RunIdFilter` stamps `trace_id`/`span_id` on log lines.
`web/telemetry.py` tells the client whether tracing is on and forwards its OTLP/JSON batches to
the collector with the server's settings, scrubbed by `otel_hops.scrub`; the client loads its
tracer (`web/src/lib/tracing-sdk.ts`) as a lazy chunk only then, makes each `post()` a `ui` action
span and each page change a `route` span, and parents the requests made meanwhile to them.
`otel_hops.py` adds the hops while exporting: FastAPI server spans (the served app of the web
server, the inference service, the GPU and render workers), httpx client spans named by method and
id-free path, SQLAlchemy query spans, and a `Popen` hook timing each child program.
`trace_redaction.py` decides what a span keeps: a child's arguments lose paths, ids and (unless
`otel.capturing_content()`) the values of the CLI flags that carry names or free text, and the
exporter runs `redacted` on every span, cutting paths and secrets from names, attributes, events
and status, and tracebacks to the app's frames, before anything leaves.
`analysis/corpus/decision_spans.py` turns each selection stage and editorial pass the corpus
trace records into a `select <name>` span with counts and a `clip.dropped` event per clip, and
`run_observations._film` puts the finished film on the run's root span.
`analysis/llm/genai_trace.py` wraps each logical LLM call (reader, caption worker, each batch line)
in a `chat {model}` CLIENT span with the GenAI semantic-convention attributes; `record_reply` adds
the billed tokens to the call in flight, the transport observer its attempts and finish reasons.
Prompt and reply text go in only with `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=true`.

`tracking/report.py` allowlists diagnostic fields. `report_privacy.py` redacts the chosen strings and
assigns per-report salted IDs. `report_logs.py` shortens the pasted log (one line per progress stage, repeats counted); the bundle's log stays whole. `report_service.py` assembles the same report for `report` and the HTTP
endpoint; neither calls Immich or sends anything. `span_progress.py` reads the saved spans for normalized
rates and whole-run estimates. `phase_forecast.py` keeps phase states and remaining time separate
from stage counters; `forecast_reference.py` selects compatible measured timings and charges
preparation per picture the store still owes (`stage_plan`). CLI and web read
the same saved forecast. A first run has no historical total estimate.

**Provider conformance** (`conformance/`): synthetic feature probes use the production prompt,
transport and parser. The AST inventory discovers model-asking functions; HTTP observation
counts attempted calls, and runtime function observation verifies each declared path ran.
Uncovered sites fail the command and the inventory guard. Domain-specific case modules use
fresh temporary stores and synthetic evidence; optional private HTTP artifacts and incremental
usage reports make failures reproducible without reading the personal library.

### Detector cache compatibility

`store/detector_cache.py` inspects the frozen `detector-facts-v1` head bank, migrates proven
Marqo still equivalents without overwriting current answers, and explicitly refreshes selected
head/asset pairs. `cli/store_facts.py` exposes status and preview/apply maintenance under
`store facts`. No model runs in these commands. `tests/fixtures/detector-cache-v1.json` freezes
the payload keys, model pins, bundle, labels and sampling; app versions do not re-key facts.


The web JSON boundary (`web/request_validation.py`) rejects malformed text and excessive nesting
before route validation. Revision allocation and publication share the existing cross-process
file lock. Configuration's endpoint policy (`config/endpoint_policy.py`) applies on load and
Settings save, with a process-environment-only link-local override.

## Native Immich identities

`api/native_sharing.py` discovers actual minor versions, cluster membership and 3.3 people
access behind `immich.native_sharing` (default off). `cli/run_people.py` combines that fresh
evidence with saved bindings; `analysis/sources/person_presence.py` accepts explicit sets of selected
owners for a shared face. Owner download routing stays in `AccessBoundClient`.
`HouseholdWindows` coalesces repeated asset reads before CLI discovery deduplicates IDs,
preserving unioned favourites and people. Stored canonical identities are not migrated or
replaced by transient upstream grants. Stale bindings and incomplete native access fail
explicitly. Automation expands saved canonical aliases only across accounts proven to read the
same native identity on the same server. People counts use each account's owned pictures, since
Immich's statistics also include partner-visible assets. The web linking view uses these native
identities without rewriting saved bindings. Live validation against the pinned final server,
with both store backends, lives in `tests/integration/native_sharing/`; its worker film
(`make test-native-sharing-worker`) renders a two-owner cut on a local render worker and again
with `runs render`, behind a proxy that records which account read each original.
