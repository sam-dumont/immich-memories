const PREFERENCE_KEY = 'immich-memories.ui-language';

/** The interface language this browser chose, or "auto" to follow the browser. */
export function languagePreference(): string {
  try {
    return localStorage.getItem(PREFERENCE_KEY) ?? 'auto';
  } catch {
    return 'auto';
  }
}

export function keepLanguagePreference(code: string): void {
  try {
    localStorage.setItem(PREFERENCE_KEY, code);
  } catch {
    // A browser that keeps nothing still switches for this page.
  }
}

/** Sent with every API call, so the server words what it words (a run's warnings) in the page's language. */
export function languageHeader(): Record<string, string> {
  const chosen = typeof localStorage === 'undefined' ? 'auto' : languagePreference();
  return chosen === 'auto' ? {} : { 'x-ui-language': chosen };
}
