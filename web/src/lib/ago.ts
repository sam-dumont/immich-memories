import { locale, t } from './i18n.svelte';

/** "3 hours ago", in the interface language. */
export function ago(when: string): string {
  const seconds = Math.round((new Date(when).getTime() - Date.now()) / 1000);
  const [value, unit]: [number, Intl.RelativeTimeFormatUnit] =
    Math.abs(seconds) < 60 ? [seconds, 'second']
    : Math.abs(seconds) < 3600 ? [Math.round(seconds / 60), 'minute']
    : Math.abs(seconds) < 86400 ? [Math.round(seconds / 3600), 'hour']
    : [Math.round(seconds / 86400), 'day'];
  return new Intl.RelativeTimeFormat(locale(), { numeric: 'auto' }).format(value, unit);
}

/** "Updated 3 hours ago", for an answer the server worked out earlier. */
export const updatedAgo = (when: string | null | undefined) => (when ? t('Updated {when}', { when: ago(when) }) : '');
