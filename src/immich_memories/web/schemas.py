"""The /api/v1 contract. The TypeScript client is generated from these models."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_serializer

from immich_memories.analysis.corpus.admission_drops import DropKind


class RelabelAnswer(BaseModel):
    """What re-labelling a delivered film in Immich did."""

    status: Literal["written", "unchanged", "asset_gone", "rights_missing", "failed"]
    detail: str
    # The app's own tags taken off because the current label no longer has them.
    removed_tags: list[str]
    warnings: list[str]


class RunSummary(BaseModel):
    run_id: str
    status: str
    source: str
    created_at: datetime
    memory_type: str | None
    # Every person the run was about, as given; empty for a run about nobody in particular.
    people: list[str]
    # The Immich album the film was made from, one that is a trip included.
    album_name: str | None = None
    date_range_start: date | None
    date_range_end: date | None
    preview_asset_ids: list[str]
    # False for a cut that stopped before rendering: it can be reviewed and rendered.
    film: bool
    # False either way `film` is False, or the delivered film's local copy was
    # already reclaimed after a confirmed Immich upload -- the run page tells
    # those two apart using `delivery_status`.
    film_available: bool

    @field_serializer("created_at")
    def _rfc3339(self, value: datetime) -> str:
        # Runs record UTC today; an older row without a zone was `datetime.now()`, server-local
        # time, which is how astimezone() reads a naive value.
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


class Paged(BaseModel):
    """One page of a list; `next_offset` asks for the next, None on the last."""

    next_offset: int | None


class RunPage(Paged):
    runs: list[RunSummary]


class SelectionPath(BaseModel):
    """What the rules decided about a picture, in the words `runs why` prints."""

    facts: str
    passed: list[str]
    left_out_at: str | None
    left_out_because: str | None
    kept_at: str | None


class ModelDecision(BaseModel):
    """What the model polish recorded about a shot; absent when no model read the cut."""

    model_reason: str
    kept_reason: str
    proposed_asset_id: str
    offered_count: int
    replacement_outcome: str
    replaced_asset_id: str
    seat: str


class Alternative(BaseModel):
    """Another picture of the shot's moment, eligible when the shot was chosen."""

    asset_id: str
    facts: str
    fate: str
    # The same outcome as the catalogue's message and values, for the client to word.
    fate_text: ReasonText | None = None


class CutShot(BaseModel):
    caption: str = ""
    asset_id: str
    position: int
    start: float
    seconds: float
    taken: str
    day: str
    new_day: bool
    chapter: str
    story_key: str
    story_title: str
    moment: str
    reason: str
    motion: bool
    # The seconds the renderer counts for this shot (its recorded interval); `seconds` is the
    # storyboard's display length, squeezed when a cut runs long.
    recorded_seconds: float
    # How many pictures the cut doesn't have are shown with it, in a group.
    together: int = 0
    # The other shots of the cut on the same screen at the same time.
    shared_with: list[str] = Field(default_factory=list)
    source_interval: tuple[float, float] | None
    selection: SelectionPath | None
    model: ModelDecision | None
    alternatives: list[Alternative]


class Cut(BaseModel):
    run_id: str
    thesis: str
    content_seconds: float
    content_budget_seconds: float | None
    film_seconds: float | None
    model_polish: bool
    captions_read: bool = False
    shots: list[CutShot]


class StoryCarrier(BaseModel):
    asset_id: str
    seconds: float
    taken: str
    reason: str
    motion: bool


class StoryPart(BaseModel):
    key: str
    title: str
    # The editor's own word: dominant, major, minor, glimpse, or none. The client words it.
    weight: str
    purpose: str
    granted: int
    day: str
    carriers: list[StoryCarrier]
    # "quality" when a sparse week was funded by its own best picture instead of going
    # short (#2048); empty for every ordinarily-weighed story.
    funded_by: str = ""
    sparse_quality_reason: str = ""


class StoryLength(BaseModel):
    requested_seconds: float
    content_budget_seconds: float
    selected_content_seconds: float
    status: str


class Story(BaseModel):
    thesis: str
    preparation: str
    duration: StoryLength | None
    stories: list[StoryPart]


class PhaseTiming(BaseModel):
    name: str
    seconds: float
    errors: list[str]


class RunDetail(RunSummary):
    completed_at: datetime | None
    output_path: str | None
    delivery_status: str
    delivery_error: str | None
    immich_asset_id: str | None
    immich_asset_url: str | None
    # The album the cut was made into (Make an album), when it has one.
    immich_album_id: str | None = None
    immich_album_url: str | None = None
    warnings: list[str]
    phases: list[PhaseTiming]
    clips_selected: int
    has_cut: bool
    child_output: bool


class RunEvent(BaseModel):
    """The race, festival or fair a one-outing film shows."""

    # Empty when the film shows more than one outing.
    days: list[date]
    # In the film, or going to be when it is rendered again.
    name: str | None = None
    # "Was this ...?": names only the owner can settle, none of them used in a film.
    choices: list[str] = []
    source: Literal["signs", "search", "another_year", "owner"] | None = None
    page: str | None = None
    # Whether anything is kept: no name and no choice then means nothing was found.
    looked: bool = False
    # The film's pictures that belong to the event.
    pictures: list[str] = []


class EventChange(BaseModel):
    """The owner's word on a film's event: a name, none for no event, a picture that is not of
    it, or `again`."""

    name: str | None = Field(default=None, max_length=80)
    not_of_it: str | None = Field(default=None, max_length=64)
    again: bool = False


class RevisionEdits(BaseModel):
    """What the owner changed: removals and swaps name the cut's shots, additions its pool."""

    removed: list[str] = []
    segments: dict[str, tuple[float, float]] = {}
    swaps: dict[str, str] = {}
    added: list[str] = []


class Revision(RevisionEdits):
    number: int
    created_at: str
    content_seconds: float
    # The pictures this revision adds, as shots the editor shows and trims, in capture order.
    # Their position and start are the client's to place among the cut's own shots.
    additions: list[CutShot] = []


class Hold(BaseModel):
    """`never_use`, `cleared:<level>` or None; `reasons` say what holds the picture, if anything."""

    decision: str | None
    reasons: list[str]
    reason_texts: list[ReasonText] = []
    can_clear: bool


class PoolItem(BaseModel):
    asset_id: str
    taken: str
    kind: Literal["photo", "video", "live"]
    favourite: bool
    in_cut: bool
    # False when the editor never received it (outside this memory's material): a tick can't reach it.
    reachable: bool
    fate: str
    fate_text: ReasonText | None = None
    hold: Hold


class Pool(BaseModel):
    total: int
    # Pictures left out of this listing because the editor never received them.
    outside: int = 0
    items: list[PoolItem]


class Decision(BaseModel):
    action: Literal["never_use", "clear", "forget"]
    level: Literal["anyone", "family", "just-us"] = "anyone"


JobKind = Literal["cut", "render", "scan", "music", "ask", "models"]
JobStatus = Literal["running", "succeeded", "failed", "cancelled", "interrupted"]


class Job(BaseModel):
    id: str
    kind: JobKind
    argv: list[str]
    status: JobStatus = "running"
    started_at: float
    finished_at: float | None = None
    exit_code: int | None = None
    pid: int | None = None
    # When that pid's process began: a pid alone can be reused by another process.
    pid_started: str | None = None
    cancel_requested: bool = False
    meta: dict[str, str | int | None] = {}
    result_run_id: str | None = None
    error: str | None = None


class DroppedPictures(BaseModel):
    kind: DropKind
    count: int


class EmptyCut(BaseModel):
    """Why a cut came back empty: what source admission dropped (`AdmissionDrops.as_record`)."""

    found: int
    # Biggest first.
    dropped: list[DroppedPictures]
    # The Create page setting that keeps the biggest kind, when one does.
    fix: Literal["accept_any_provenance"] | None = None


class JobStage(BaseModel):
    label: str
    # The stage's key and params, as on `JobProgress`.
    key: str = ""
    params: dict[str, str | int] = {}
    done: int | None = None
    total: int | None = None
    unit: str = ""
    pass_id: int = 0
    scope: str = ""
    state: Literal["processed", "previous", "reused"] = "previous"


class PhaseProgress(BaseModel):
    key: str
    state: Literal["pending", "running", "completed", "skipped"]
    elapsed_seconds: float = 0.0
    remaining_seconds: float | None = None
    known_remaining_seconds: float = 0.0


class JobForecast(BaseModel):
    observed_at: float | None = None
    target: Literal["cut", "film"]
    phases: list[PhaseProgress]
    remaining_seconds: float | None = None
    known_remaining_seconds: float = 0.0
    unknown_phases: list[str] = []
    estimate_basis: str = "incomplete"
    revision: int = 0


class JobProgress(BaseModel):
    # The heading in English, for a reader that does not word `key` itself.
    label: str = ""
    # The heading's catalogue key and the values it needs ("render.year_card", {"index": 2,
    # "count": 9}): the page words them in the reader's language. Empty only for a stage a
    # version before keys recorded, whose English `label` is all there is.
    key: str = ""
    params: dict[str, str | int] = {}
    # The stage's own name ("previews", "public_heads"); `label` is the engine's sentence.
    stage_name: str = ""
    phase: str = ""
    done: int | None = None
    total: int | None = None
    # The whole job's share done when a finished run measured it, else the stage's own.
    fraction: float | None = None
    # Only ever a whole-job estimate; a first cut has none and shows the stage's instead.
    remaining_seconds: float | None = None
    stage_remaining_seconds: float | None = None
    # Explicit semantics beside the legacy mixed-scope fraction.
    fraction_scope: Literal["stage", "job", "unknown"] = "unknown"
    stage_fraction: float | None = None
    unit: str = ""
    scope: str = ""
    pass_id: int = 0
    updated_at: float | None = None
    last_completed_at: float | None = None
    forecast: JobForecast | None = None
    history: list[JobStage] = []
    recent_asset_ids: list[str] = []


class CaptionDefaults(BaseModel):
    """`defaults.add_date` and `defaults.add_place`: what the render panel starts ticked."""

    add_date: bool = True
    add_place: bool = True


class SessionView(BaseModel):
    auth_enabled: bool
    provider: str | None
    signed_in: bool
    username: str | None
    button_text: str | None
    auto_launch: bool
    # Sign-in uses the password the server generated and printed once in its log.
    generated_login: bool = False
    # `server.enable_demo_mode`: whether the blur switch is on offer at all.
    demo_mode_offered: bool = False
    # A music generator (MusicGen or ACE-Step) is configured, so a track can be previewed.
    music_preview_offered: bool = False
    # `audio.no_music`: the render panel starts on No music, as generate and automation do.
    music_off: bool = False
    # `upload.enabled`: the render panel's upload box starts ticked, as generate would upload.
    upload_enabled: bool = False
    captions: CaptionDefaults = CaptionDefaults()


class Language(BaseModel):
    code: str
    name: str


class Messages(BaseModel):
    locale: str
    messages: dict[str, str]
    # A counted label's forms, keyed by its singular, and the CLDR category of each form.
    plurals: dict[str, list[str]]
    plural_forms: list[str]
    # Every interface language, each named in its own tongue, for the picker.
    languages: list[Language]


class Connection(BaseModel):
    url: str
    has_key: bool
    # The address a browser opens Immich at, when the app reaches it by another one.
    public_url: str = ""


class ConnectionEntry(BaseModel):
    url: str
    # Empty means "keep the stored key": the field always loads empty.
    api_key: str = ""
    # None leaves the saved public address alone; the page sends it only when it shows it.
    public_url: str | None = None


class Greeting(BaseModel):
    user: str


class SettingChoice(BaseModel):
    value: str
    # English only, outside the translation catalogue (#2234): translating them is a later job.
    label: str


class SettingInput(BaseModel):
    """What a setting accepts, read from the same schema the save path checks it against."""

    kind: Literal["choice", "number", "bool", "secret", "text"]
    choices: list[SettingChoice] = []
    min: float | None = None
    max: float | None = None
    # Absent for a float, where any value between the bounds is fine.
    step: float | None = None
    # A blank answer saves as "not set".
    nullable: bool = False
    hint: str | None = None


class SettingRow(BaseModel):
    """One setting as the page shows it: its value, where that value comes from, and whether
    this page may change it. A secret's value is masked (`***`, or empty when none is stored)."""

    key: str
    value: Any
    source: Literal["env", "file", "database", "default"]
    # The environment variable or config.yaml key that sets it, when one does.
    override: str | None
    secret: bool
    # Saved in the database, but the secret key cannot decrypt it: the default is in use.
    unreadable: bool
    editable: bool
    input: SettingInput


class SettingsSection(BaseModel):
    name: str
    settings: list[SettingRow]


class SettingsView(BaseModel):
    config_path: str
    # Whether IMMICH_MEMORIES_SECRET_KEY is set, so a secret can be stored in the database.
    can_store_secrets: bool
    sections: list[SettingsSection]


class ConfigWarnings(BaseModel):
    """What loading the config warns about: removed, unknown or unsupported keys, a reader left off.

    Each line names keys, never their values: the same lines the server log carries.
    """

    warnings: list[str]


class PreflightCheck(BaseModel):
    """One `immich-memories preflight` row."""

    name: str
    status: Literal["ok", "warning", "error", "skipped"]
    message: str
    details: str | None


class SettingsForm(BaseModel):
    """The edited values, keyed by runtime path (`llm.model`); lists and mappings as JSON text."""

    values: dict[str, Any]


class TraceBlock(BaseModel):
    head: str
    lines: list[str]


class PoolCounts(BaseModel):
    pictures: int
    photos: int
    videos: int


class AskedFilm(BaseModel):
    # "pool", "special_day" or "none" (no film).
    route: str
    line: str
    outcome: str


class RuleDropView(BaseModel):
    rule: str
    why: str
    count: int
    # A few of its pictures, by Immich id, for their thumbnails.
    examples: list[str]


class RuleNoteView(BaseModel):
    rule: str
    why: str


class AskRules(BaseModel):
    """What the editor's rules would drop from the pool, asked before render."""

    # The prepared pool pictures the rules read; `passed` of them pass.
    checked: int
    passed: int
    # Pool pictures preparation has not read yet: no rule has checked them, the run reads them first.
    unread: int
    drops: list[RuleDropView]
    # Rules known only while cutting, and rules a film you asked for does not apply.
    at_cut: list[RuleNoteView]
    lifted: list[RuleNoteView]


class AskPreparationNotice(BaseModel):
    """The count and the estimate the preview shows before any picture is prepared."""

    pictures: int
    estimated_seconds: float
    message: str


class UnfinishedPeriod(BaseModel):
    """A film refused because its period is not over: which period, and when it will be."""

    label: str
    ready_on: date
    # The period itself, for a page to write in its own language; `label` is English.
    start: date | None = None
    end: date | None = None


class AskPreview(BaseModel):
    """`generate --ask --dry-run`'s translation: the trace by part, the pool, the rule preview
    and the verdict."""

    request: str
    blocks: list[TraceBlock]
    pool: PoolCounts
    # None when there is no pool to preview: a special day, or no film.
    rules: AskRules | None = None
    # "possible", "thin" or "not possible".
    verdict: str
    why: str
    film: AskedFilm
    # None when the request's window needs nothing prepared: no caption-dependent subject,
    # or every picture in it already has one.
    preparation: AskPreparationNotice | None = None
    # Set when the film was refused because its period is not over: the page offers the
    # override for the one film made from this preview.
    unfinished_period: UnfinishedPeriod | None = None


class RenderCapabilities(BaseModel):
    upload_available: bool
    upload_reason: str | None = None
    missing_upload: list[str]


class ModelArtifactView(BaseModel):
    label: str
    host: str
    size: str
    sha256: str | None = None
    revision: str | None = None
    ready: bool


class ModelAcquisitionStatus(BaseModel):
    plan_id: str
    ready: bool
    artifacts: list[ModelArtifactView]


class ModelFetchRequest(BaseModel):
    plan_id: str = Field(pattern=r"^[0-9a-f]{128}$", min_length=128, max_length=128)


class RosterChainStep(BaseModel):
    person: str
    # A relationship kind (`parent-of`): the client words it.
    kind: str
    other: str


class RosterLink(BaseModel):
    kind: str
    target_id: str
    target_name: str
    confidence: float
    via: str
    inferred: bool
    decision: str | None = None
    reverse_kind: str | None = None
    # detected, unnamed, rejected, named or suggested (the family tree implies it; `via`
    # names the chain): what the page offers for this row.
    status: str = "named"
    # A suggestion's chain as keys, for the client to word in the reader's language.
    chain: list[RosterChainStep] = []


class RosterPerson(BaseModel):
    person_id: str
    name: str
    birth_date: str | None
    tier: str
    count: int
    counts_reliable: bool
    evidence: str
    links: list[RosterLink]
    role: str | None = None
    notes: str | None = None
    # Every id this person answers to, by the account that reads it: {"primary": [...]}, or
    # with a bound partner account, {"primary": [...], "partner": [...]}.
    aliases: dict[str, list[str]] = {}
    # Where each alias id opens in Immich: its own account's address, or the public one.
    alias_urls: dict[str, str | None] = {}
    # Other accounts' people somebody said are not this one, by account.
    declined: dict[str, list[str]] = {}


class TreePerson(BaseModel):
    person_id: str
    name: str
    birth_year: int | None
    # Rows from the top, and the place along the row in person widths (partners stand 1 apart).
    generation: int
    x: float
    owner: bool


class TreeChild(BaseModel):
    person_id: str
    # In the family through a sibling, not a recorded parent: the line is drawn dashed.
    through_sibling: bool
    # Under a couple whose second parent is only suggested: the child's own leg is the
    # suggestion, drawn dotted.
    suggested: bool


class TreeFamily(BaseModel):
    # Empty for siblings whose parents aren't in the tree.
    parents: list[str]
    children: list[TreeChild]
    # The height the line to the children runs at, 0 lowest: families whose lines would meet
    # on one row get different heights.
    lane: int
    # Where the line to the children starts along the parents' row, in person widths: the
    # middle of two parents, a stub beside a single parent with a partner, or the parent.
    knot: float


class TreeSuggestion(BaseModel):
    source: str
    kind: str
    target: str


class FamilyTree(BaseModel):
    people: list[TreePerson]
    couples: list[tuple[str, str]]
    families: list[TreeFamily]
    # Close ties the tree implies and nobody confirmed, drawn dotted: `source` is `kind` `target`.
    suggestions: list[TreeSuggestion]
    # People with no confirmed parent, child, partner or sibling, so not drawn.
    left_out: int


class AccountPerson(BaseModel):
    id: str
    name: str
    birth_date: str | None
    pictures: int | None
    # The same name or birth date as the person being linked: offered first.
    suggested: bool
    # The registry person this one is already linked to, if any.
    linked_to: str | None


class TelemetryStatus(BaseModel):
    """Whether the server exports traces, and so whether the client loads its tracer."""

    traces: bool


class JobView(Job):
    command: str
    progress: JobProgress
    # Set for a failed cut whose admission dropped every picture.
    empty_cut: EmptyCut | None = None
    # Set for a failed cut or render refused because its period is not over yet.
    unfinished_period: UnfinishedPeriod | None = None


class ReasonDay(BaseModel):
    """A date inside a reason; `style` is how much of it is said."""

    day: date
    style: Literal["date", "month", "month_name", "day_of_year"]


class ReasonText(BaseModel):
    """A reason as the interface catalogue's message and its values, for the client to word."""

    template: str
    # A list is reasons said one after the other, or one name the catalogue may have.
    params: dict[str, int | str | ReasonDay | list[ReasonText]] = {}


class Suggestion(BaseModel):
    memory_key: str
    memory_type: str
    category: str
    # The English sentence; `reason_text` is the same one to translate. None in an answer kept
    # from before it was sent.
    reason: str
    reason_text: ReasonText | None = None
    person_names: list[str]
    date_range_start: str
    date_range_end: str
    asset_count: int


class Skipped(BaseModel):
    label: str
    rule: str
    label_text: ReasonText | None = None
    rule_text: ReasonText | None = None


class Suggestions(BaseModel):
    candidates: list[Suggestion]
    skipped: list[Skipped]
    notes: list[str] = Field(default_factory=list)
    note_texts: list[ReasonText] = Field(default_factory=list)
    error: str | None
    # When this list was worked out, and whether a fresher one is being worked out now.
    computed_at: datetime | None = None
    refreshing: bool = False
