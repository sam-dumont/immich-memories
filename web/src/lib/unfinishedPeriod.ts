import type { components } from './api-types';
import { locale, t } from './i18n.svelte';

type UnfinishedPeriod = components['schemas']['UnfinishedPeriod'];

const at = (day: string) => new Date(`${day}T00:00:00`);

/** The period as the reader writes it: a calendar year alone, else its two dates. */
function periodName({ label, start, end }: UnfinishedPeriod): string {
  if (!start || !end) return label;
  if (start.endsWith('-01-01') && end === `${start.slice(0, 4)}-12-31`) return start.slice(0, 4);
  return new Intl.DateTimeFormat(locale(), { dateStyle: 'medium' }).formatRange(at(start), at(end));
}

/** Why a film of a period that is not over was refused, and from which day it can be made. */
export const unfinishedReason = (period: UnfinishedPeriod) =>
  t('{period} is not over yet: its film can be made from {date}.', {
    period: periodName(period),
    date: at(period.ready_on).toLocaleDateString(locale(), { dateStyle: 'long' }),
  });
