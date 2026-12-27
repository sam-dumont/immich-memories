import type { components } from './api-types';
import { locale, N_, t } from './i18n.svelte';
import { ruleLabel } from './labels';

type ReasonText = components['schemas']['ReasonText'];
type ReasonDay = components['schemas']['ReasonDay'];
type Skipped = components['schemas']['Skipped'];

// How much of a date a reason says; the server words the same styles in English (`Day` in
// automation/reasons.py).
const DAY_STYLES: Record<ReasonDay['style'], Intl.DateTimeFormatOptions> = {
  date: { dateStyle: 'medium' },
  month: { month: 'long', year: 'numeric' },
  month_name: { month: 'long' },
  day_of_year: { day: 'numeric', month: 'long' },
};

function value(given: string | number | ReasonDay | ReasonText[]): string | number {
  if (Array.isArray(given)) return given.map((part) => reasonText(part, part.template)).join('; ');
  if (typeof given !== 'object') return given;
  return new Intl.DateTimeFormat(locale(), DAY_STYLES[given.style]).format(new Date(`${given.day}T00:00:00`));
}

/** Why automation proposes a film or leaves one out, in the reader's language; `english` when the
 *  server kept only that. */
export function reasonText(reason: ReasonText | null | undefined, english: string): string {
  if (!reason) return t(english);
  const values = Object.entries(reason.params ?? {}).map(([name, given]) => [name, value(given)]);
  return t(reason.template, Object.fromEntries(values));
}

/** Why a suggestion was set aside: a rotation rule, or how its last tries went. */
export function skipReason(item: Skipped): string {
  const rule = ruleLabel(item.rule);
  return rule === item.rule ? reasonText(item.rule_text, item.rule) : rule;
}

// Everything the server can say, listed so the catalogues carry it: the templates `because()`
// words in src/immich_memories/automation, which a test holds equal to these.
N_("Album '{album}', a {days}-day trip, has grown from {before} to {count} pictures");
N_('Left out {count} album(s): a film already shows the same days and pictures');
N_('a trip waits {days} days after it ends');
N_('filmed albums need {count} more pictures and {ratio} times their previous size');
N_("Album '{album}' has grown from {before} to {count} pictures");
N_("New album '{album}', a {days}-day trip, {count} pictures, never filmed");
N_('new albums need {count} pictures');
N_("New album '{album}', {count} pictures, never filmed");
N_('Left out {count} album(s) that span more than six months: a collection, not a moment');
N_('No album film: {reasons}');
N_('shared albums are excluded');
N_('albums span more than six months');
N_('albums already have hand-made films');
N_('the library has no albums');
N_('No missed month film: no older unfilmed month from this year or last has {count} pictures');
N_('{count} pictures in {month}, no film yet');
N_('No month film: the last completed month has no pictures');
N_('No month film: the last completed month already has a film');
N_('No year film: no unfilmed year with pictures has reached January 15 of the following year');
N_('No person spotlight film: the eligible people already have films for the previous year');
N_('No birthday film for {person}: {count} pictures, it needs {needed}');
N_('Birthday ({age} years old), {count} assets');
N_('Birthday ({age} years old)');
N_('{count} assets, most recent month');
N_('{count} assets, never generated');
N_('No person spotlight film: no named person with pictures in the previous year is eligible');
N_('#{rank} most featured person, {count} assets');
N_('#{rank} most featured person');
N_('No on this day film: this month has pictures in {years} prior years; it needs {needed}');
N_("No on this day film: today's film already exists");
N_('No birthday film: no unfilmed birthday from 2 to 60 days ago has enough pictures');
N_('No birthday film for {person}: {count} pictures over {days} days, it needs {needed} days');
N_('Memories from this date across {years} years ({span})');
N_('{count} assets across the year, never generated');
N_('No {kind} film: its detector failed ({error})');
N_('Could not read {what} from Immich ({error}); that detector skipped');
N_('{days}-day trip to {place}, {count} assets');
N_('No trip film: no unfilmed trip meets the distance and duration rules and ended at least seven days ago');
N_('{ratio}x average activity ({count} assets vs {average} avg)');
N_('No busy month film: no unfilmed month in the last year exceeds {ratio} times its earlier monthly average');
N_('{first} & {second} together, ~{count} shared moments');
N_('No people together film: no unfilmed pair has enough shared pictures in the previous year');
N_('No trip film: the home base is not set');
N_('No trip film: no location data was available');
N_('No busy month film: at least two months of history are needed');
N_('No people together film: fewer than two named people have pictures in the previous year');
N_('failed {count}x, retrying after {days}d');
N_('{film}: {start} to {end}');
N_('failed {count}x, retrying after {hours}h');
N_('{film}: {day}');
N_('{reason}, retrying after 7d');
N_('No group film: no saved group has an unfilmed year with pictures');
N_("Saved group '{group}', {count} assets");
N_("Saved group '{group}'");
N_('No {month} film for {people}: under {count} pictures over {days} days');
N_('No person month film: no named people are marked close in the people registry');
N_('No person month film: no unfilmed month in the last three has {count} pictures over {days} days');
N_('{person} in {month}, {count} pictures over {days} days');
N_('{count} close people');
N_('No holiday film: no unfilmed holiday is due');
N_('No holiday film: no unfilmed holiday stands out in {years} years: the day needs {count} pictures and {ratio} times the days around it');
N_('No season film: the season already has a film');
N_('No season film: no season ended between 3 and 30 days ago');
N_('No season film: the home base is not set (trips.homebase_latitude and trips.homebase_longitude), so the hemisphere is unknown');
N_('No {season} film: {count} pictures over {days} days, it needs {needed} pictures over {needed_days} days');
N_('{season} just ended, {count} pictures over {days} days');
N_('{holiday}: the day stands out in {marked} years ({years}), {count} pictures on it across {span} years');
N_('{years} years ago on {day}');
N_('1 year ago on {day}');
N_('1 year ago today');
N_('{years} years ago today');
N_('No special day film: no unfilmed anniversary is within three days of today');
N_('No special day film: the catalogue has no days to suggest');
N_('No special day film of {day} yet: it waits for {holiday}');
N_('No special day film of {day}: a film may use none of its pictures');
N_('{when} · {count} photos over {hours} hours');
// Why a suggestion has its place in the order (automation/candidate_scorer.py).
N_('{reason} · {place}');
N_('first, while it is recent');
N_('once a week');
N_("now, it can't wait");
N_('about {minutes} min of film');
N_('short, for a night with nothing bigger');
// The holidays the app knows by name (memory_types/date_builders.py).
N_("New Year's Day");
N_("Valentine's Day");
N_('Halloween');
N_('Christmas Eve');
N_('Christmas');
N_("New Year's Eve");
N_('Easter');
N_('Thanksgiving');
N_("Mother's Day");
N_("Father's Day");
// How a suggestion somebody ran ended (automation/runner.py, automation/models.py).
N_('generation completed');
N_('nothing worth a film in this period');
N_('nothing worth a film');
N_('no eligible candidates');
N_('interrupted: the process running it stopped before it finished');
N_('Automation is already running.');
// Why a picture was left out, or is in the cut, and what holds it (operations/candidate_fates.py,
// operations/picture_holds.py); a test holds these equal to the server's wording.
N_('In the cut at {time}');
N_('In the cut at {time}: {reason}');
N_('Shown with other pictures of the cut at {time}');
N_('Left out at {stage}: {reason}');
N_('Undecided at {stage}: {reason}');
N_('Outside this memory: kept by {stage}, never offered to the editor');
N_('No reason recorded');
N_("Not in this cut's pool");
N_('Outcome not recorded for this cut');
N_('kept by every pass, not used in the plan');
N_('marked never to be used by {source}');
N_('the family-viewing check held it ({finding})');
N_('a nudity detector flagged it');
N_('a nudity detector flagged its motion clip');
N_('its caption describes a person wearing only underwear');
N_('most of the pictures taken around it are flagged for nudity');
N_('its caption names a private moment');
N_('an older reading saw someone uncovered');
// The editor's stages, as the pool and the cut page name them (operations/reader_words.py).
N_('the family-viewing check');
N_('the shareability check');
N_('the duplicate review');
N_('the edited-export check');
N_('the picture review');
N_("the owner's tick, after the family-viewing check");
N_("the owner's tick");
N_('the memory-worthy read');
N_('the standing read');
N_('the period read');
N_('the story weighing');
N_('the recurring-activity question');
N_('the cull');
N_('the first cull');
N_('the source check');
N_('the final cut');
N_('the timing trim');
N_('the structure pass');
