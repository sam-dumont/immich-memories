<script lang="ts">
  import { Alert, Button } from '@immich/ui';
  import { mdiContentCopy } from '@mdi/js';
  import { api, post, type FilmFeedback } from './api';
  import { t } from './i18n.svelte';
  import { clock, markedLabel, markReasonLabel } from './labels';

  // `film` is the player on this page; null when there is no film to play here.
  let { runId, film }: { runId: string; film: HTMLVideoElement | null } = $props();

  let feedback = $state<FilmFeedback | null>(null);
  let what = $state('picture');
  let because = $state('');
  let at = $state('');
  let note = $state('');
  let includeNotes = $state(false);
  let busy = $state(false);
  let copied = $state(false);
  let problem = $state('');

  const path = $derived(`/runs/${encodeURIComponent(runId)}/feedback`);
  const reasons = $derived(feedback?.reasons[what] ?? []);
  const noted = $derived(!!feedback?.marks.some((mark) => mark.note));

  $effect(() => {
    void load(false);
  });

  async function load(notes: boolean): Promise<boolean> {
    try {
      feedback = await api<FilmFeedback>(`${path}${notes ? '?include_notes=true' : ''}`);
      copied = false;
      return true;
    } catch {
      problem = t('The marks could not be loaded.');
      return false;
    }
  }

  // Whole seconds of the film, as somebody would type them: 1:05.
  const place = (seconds: number) =>
    `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;

  function start() {
    if (film?.currentTime && !at) at = place(film.currentTime);
  }

  async function keep(submitted: SubmitEvent) {
    submitted.preventDefault();
    busy = true;
    problem = '';
    const { status, body } = await post<FilmFeedback>(path, {
      what,
      because: reasons.length === 1 ? reasons[0] : because || null,
      at: at.trim() || null,
      note,
    });
    if (status >= 400) problem = body.detail ?? t('The mark could not be saved.');
    else {
      note = because = '';
      includeNotes = false;
      feedback = body;
      copied = false;
    }
    busy = false;
  }

  async function takeBack(number: number) {
    busy = true;
    problem = '';
    const response = await fetch(`/api/v1${path}/${number}`, { method: 'DELETE' });
    if (!response.ok) problem = t('The mark could not be saved.');
    includeNotes = false;
    await load(false);
    busy = false;
  }

  // A failed refresh keeps the text on screen, so the tick has to go back to what it shows.
  async function toggleNotes() {
    const shown = !includeNotes;
    if (!(await load(includeNotes))) includeNotes = shown;
  }

  async function copy() {
    problem = '';
    try {
      await navigator.clipboard.writeText(feedback?.text ?? '');
      copied = true;
    } catch {
      problem = t('Clipboard unavailable. Select the text below and copy it.');
    }
  }

  const field = 'rounded-lg border border-gray-300 bg-transparent px-3 py-2 dark:border-gray-700';
</script>

<details class="w-full rounded-xl border border-gray-200 p-4 dark:border-gray-800" data-testid="film-feedback" ontoggle={(event) => event.currentTarget.open && start()}>
  <summary class="cursor-pointer text-sm font-semibold"><h2 class="inline">{t('What did you think of the film?')}</h2></summary>
  <div class="mt-4 flex flex-col items-start gap-3">
    <form class="flex flex-wrap items-end gap-3 text-sm" onsubmit={keep}>
      <label class="flex flex-col gap-1">{t('What')}
        <select class={field} bind:value={what} onchange={() => (because = '')} disabled={busy}>
          {#each Object.keys(feedback?.reasons ?? {}) as choice (choice)}<option value={choice}>{markedLabel(choice)}</option>{/each}
        </select>
      </label>
      <label class="flex flex-col gap-1">{t('Shot number or time')}
        <input class={[field, 'w-32']} bind:value={at} placeholder="7 / 1:23" maxlength="20" disabled={busy} />
      </label>
      {#if film}<Button size="small" variant="ghost" disabled={busy} onclick={() => (at = place(film.currentTime))}>{t('Where the film is now')}</Button>{/if}
      {#if reasons.length > 1}
        <label class="flex flex-col gap-1">{t('Why')}
          <select class={field} bind:value={because} required disabled={busy}>
            <option value="" disabled>{t('Choose')}</option>
            {#each reasons as reason (reason)}<option value={reason}>{markReasonLabel(reason)}</option>{/each}
          </select>
        </label>
      {/if}
      <label class="flex flex-col gap-1">{t('Note (stays here unless you include it)')}
        <input class={[field, 'w-72 max-w-full']} bind:value={note} maxlength="1000" disabled={busy} />
      </label>
      <Button type="submit" size="small" disabled={busy}>{t('Add mark')}</Button>
    </form>
  {#if feedback?.marks.length}
    <ol class="flex flex-col gap-1 text-sm tabular-nums" aria-label={t('Your marks')}>
      {#each feedback.marks as mark (mark.number)}
        <li class="flex flex-wrap items-center gap-2">
          <span>{mark.number}.</span>
          {#if mark.seconds !== null}<span>{clock(Math.floor(mark.seconds))}</span>{/if}
          <span class="font-medium">{markedLabel(mark.what)}</span>
          <span>{markReasonLabel(mark.because)}</span>
          {#if mark.note}<span class="text-gray-600 dark:text-gray-400">{mark.note}</span>{/if}
          <Button size="tiny" variant="ghost" disabled={busy} onclick={() => takeBack(mark.number)}>{t('Take back')}</Button>
        </li>
      {/each}
    </ol>
    {#if noted}
      <label class="flex items-center gap-2 text-sm"><input type="checkbox" bind:checked={includeNotes} onchange={toggleNotes} disabled={busy} />{t('Include my notes')}</label>
    {/if}
    {#if includeNotes}
      <Alert color="warning" size="small">{t('Your notes are shared as you typed them. Take out anything private.')}</Alert>
    {:else}
      <p class="text-sm text-gray-600 dark:text-gray-400">{t('This is all that gets shared when you copy it: no pictures, names, places or dates. Nothing is sent automatically.')}</p>
    {/if}
    <pre aria-label={t('Text to share')} class="max-h-80 w-full overflow-auto rounded-lg bg-gray-100 p-3 text-xs whitespace-pre-wrap select-text dark:bg-gray-900">{feedback.text}</pre>
    <Button size="small" variant="outline" leadingIcon={mdiContentCopy} disabled={busy} onclick={copy}>{copied ? t('Copied') : t('Copy text')}</Button>
  {/if}
  {#if problem}<p class="text-sm text-danger" role="alert">{problem}</p>{/if}
  </div>
</details>
