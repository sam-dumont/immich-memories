import { N_, t } from './i18n.svelte';

// The msgids the server pages already use, so every language's translation carries over.
const MEMORY_TYPES: Record<string, string> = {
  year_in_review: N_('Year in Review'),
  season: N_('Season'),
  person_spotlight: N_('Person Spotlight'),
  multi_person: N_('Multi-Person'),
  monthly_highlights: N_('Monthly Highlights'),
  on_this_day: N_('On This Day'),
  album: N_('Album'),
  trip: N_('Trip'),
  holiday: N_('Holiday'),
  special_day: N_('Special day'),
  // What automation proposes for a close person's month and for a month it never made.
  person_monthly: N_('Person month'),
  monthly_backfill: N_('Missed month'),
  custom: N_('Custom date range'),
};

export const memoryTypeLabel = (value: string | null) => t(MEMORY_TYPES[value ?? 'custom'] ?? N_('Memory'));

export const RUN_STATUSES = ['completed', 'running', 'failed', 'cancelled', 'interrupted'] as const;
export type RunStatus = (typeof RUN_STATUSES)[number];

// A run's status, and how an automation attempt ended, in the reader's words.
const STATUSES: Record<string, string> = {
  all: N_('All'),
  completed: N_('Completed'),
  running: N_('Running'),
  failed: N_('Failed'),
  cancelled: N_('Cancelled'),
  interrupted: N_('Interrupted'),
  skipped: N_('Skipped'),
};

export const statusLabel = (status: string) => t(STATUSES[status] ?? status);

const SOURCES: Record<string, string> = { manual: N_('Manual'), scheduled: N_('Scheduled'), auto: N_('Automatic') };

export const sourceLabel = (value: string) => t(SOURCES[value] ?? value);

// What a seat the model polish filled means; the same msgids as the server pages.
const SEATS: Record<string, string> = {
  'vote-weak': N_('Replaced a picture the model doubted.'),
  'vote-bad': N_('Took the seat of a picture the model removed from this story.'),
  'gate-refused': N_('Took the seat of a picture a check refused.'),
  notable: N_('Added for a moment the catalogue records as notable.'),
};

export const seatLabel = (seat: string) => (SEATS[seat] ? t(SEATS[seat]) : seat);

/** 0:56 style clock for a position or a length in the film. */
export const clock = (seconds: number) => {
  const whole = Math.round(seconds);
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
};

// Why automation set a candidate aside; the same sentences the server pages showed.
const RULES: Record<string, string> = {
  same_category_as_previous: N_('The previous automatic memory used this category.'),
  category_limit_two_of_six: N_('This category already appears twice in the last six memories.'),
  on_this_day_made_this_week: N_('On This Day already had its film this week.'),
  special_day_or_holiday_made_this_week: N_('A special day or a holiday already had its film this week.'),
  anniversary_film_last_night: N_('Another film about this time of year was made the night before.'),
  long_film_made_this_week: N_('A long film was already made this week.'),
  monthly_review_already_completed_this_month: N_('A monthly review already finished this month.'),
  person_in_last_two_person_runs: N_('These people appear in the last two people memories.'),
};

export const ruleLabel = (rule: string) => (RULES[rule] ? t(RULES[rule]) : rule);

// The editor weighs each story in its own words; a weight with no reader word gets no badge.
const WEIGHTS: Record<string, string> = {
  dominant: N_('Main story'),
  major: N_('Important'),
  minor: N_('Supporting'),
  glimpse: N_('Small moment'),
};

export const weightLabel = (weight: string) => (WEIGHTS[weight] ? t(WEIGHTS[weight]) : '');

// The server words the reduced preparation tiers (operations/story_view.py); listed so the
// catalogues carry them.
N_('Edited without descriptions — picture content was classified, not read.');
N_('Some pictures were edited without descriptions.');
N_('Edited from metadata only — picture content was neither classified nor read, so every picture is held to family viewing.');
// Sign-in refusals (web/server.py), shown as the server words them.
N_('Invalid username or password');
N_('Too many failed attempts. Try again later.');
// The connection's refusals (web/connection.py), shown as the server words them.
N_('The server URL changed: enter the API key for the new server.');
N_('Please enter both URL and API key');
// The music upload's refusals (web/job_routes.py).
N_('That file is too large for a soundtrack');

// A mark on a finished film (operations/feedback_marks.py): what it is about, and why.
const MARKED: Record<string, string> = {
  picture: N_('Picture'),
  join: N_('Transition'),
  group: N_('Pictures shown together'),
  ramp: N_('Speed change'),
  map: N_('Map'),
  title: N_('Title'),
  music: N_('Music'),
  missing: N_('Something is missing'),
};
const MARK_REASONS: Record<string, string> = {
  'not-in-film': N_("Shouldn't be in it"),
  'looks-like-another': N_('Looks like another one'),
  'badly-cut': N_('Badly cut'),
  'wrong-moment': N_('Wrong moment'),
  wrong: N_('Wrong'),
  'too-busy': N_('Too busy'),
  'too-fast': N_('Too fast'),
  nice: N_('Nice'),
  other: N_('Something else'),
  'should-be-in': N_('Should be in it'),
};

export const markedLabel = (what: string) => (MARKED[what] ? t(MARKED[what]) : what);
export const markReasonLabel = (reason: string) => (MARK_REASONS[reason] ? t(MARK_REASONS[reason]) : reason);

const PROGRESS_UNITS: Record<string, string> = {
  clips: N_('{done} of {total} clips'),
  pictures: N_('{done} of {total} pictures'),
  checks: N_('{done} of {total} checks'),
  bytes: N_('{done} of {total} bytes'),
};
export const progressCount = (unit: string, done: number, total: number) =>
  t(PROGRESS_UNITS[unit] ?? N_('{done} of {total}'), { done, total });
