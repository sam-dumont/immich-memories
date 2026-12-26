<script lang="ts">
  import { Button, Heading, Text } from '@immich/ui';
  import { mdiDeleteOutline, mdiMapMarkerPath } from '@mdi/js';
  import { onMount } from 'svelte';
  import { api } from './api';
  import type { components } from './api-types';
  import { hoursAndMinutes, kilometres } from './format';
  import { locale, N_, t } from './i18n.svelte';
  import { isTrack, isZip, uploadsIn } from './track-uploads';

  type Tracks = components['schemas']['Tracks'];
  type Track = components['schemas']['Track'];

  const PROBLEMS: Record<string, string> = {
    not_a_track: N_('Not a GPX, TCX or FIT file'),
    too_large: N_('Too large'),
    damaged: N_('Damaged or incomplete'),
    no_route: N_('No positions with a time in it'),
    not_outdoors: N_('Indoor or virtual ride: its places are not real'),
    no_access: N_("Can't be opened: check its permissions"),
    full: N_('The folder is full'),
    closed: N_("The app can't open all of this folder. Check who owns it and its permissions."),
  };

  let found = $state<Tracks | null>(null);
  let failed = $state(false);
  let sending = $state(false);
  let progress = $state('');
  let deleting = $state(false);
  // The file whose deletion is being confirmed.
  let asked = $state<string | null>(null);
  let result = $state('');
  // What was skipped, by reason: a history of years can hold hundreds of indoor rides.
  let refusals = $state<{ reason: string; names: string[] }[]>([]);
  let picker = $state<HTMLInputElement>();
  let folderPicker = $state<HTMLInputElement>();
  let timer: ReturnType<typeof setTimeout> | undefined;

  onMount(() => {
    void load();
    return () => clearTimeout(timer);
  });

  async function load() {
    clearTimeout(timer);
    try {
      found = await api<Tracks>('/tracks');
      failed = false;
      // A folder that was just filled by hand is read a few seconds at a time.
      if (found.waiting) timer = setTimeout(load, 1000);
    } catch {
      failed = true;
    }
  }

  const reasonFor = (code: unknown) => t(PROBLEMS[String(code)] ?? N_('The upload failed'));

  // One request a file, so one bad file never costs the others.
  async function send(event: Event) {
    const input = event.currentTarget as HTMLInputElement;
    const chosen = [...(input.files ?? [])];
    // A folder holds whatever it holds; files picked one by one are all meant.
    const files = input.webkitdirectory ? chosen.filter((file) => isTrack(file) || isZip(file)) : chosen;
    if (!chosen.length) return;
    sending = true;
    result = '';
    refusals = [];
    let added = 0;
    let known = 0;
    let done = 0;
    // Nobody knows how many files a zip holds before its end.
    const countable = !files.some(isZip);
    const skipped = new Map<string, string[]>();
    const skip = (name: string, code: unknown) =>
      skipped.set(reasonFor(code), [...(skipped.get(reasonFor(code)) ?? []), name]);
    for await (const { name, content, problem } of uploadsIn(files)) {
      done += 1;
      progress = countable ? t('File {number} of {count}', { number: done, count: files.length }) : t('Files done: {count}', { count: done });
      if (!content) {
        skip(name, problem);
        continue;
      }
      const body = new FormData();
      body.append('file', content, name);
      try {
        const response = await fetch('/api/v1/tracks', { method: 'POST', body });
        // The server's outer size limit answers in plain text.
        const answer = await response.json().catch(() => ({ detail: response.status === 413 ? 'too_large' : '' }));
        if (!response.ok) skip(name, answer.detail);
        else if (answer.new) added += 1;
        else known += 1;
      } catch {
        skip(name, '');
      }
    }
    input.value = '';
    sending = false;
    progress = '';
    refusals = [...skipped].map(([reason, names]) => ({ reason, names }));
    result = [
      added ? t('Files added: {count}', { count: added }) : '',
      known ? t('Activities already there: {count}', { count: known }) : '',
      skipped.size ? t('Files skipped: {count}', { count: done - added - known }) : '',
      done ? '' : t('No GPX, TCX or FIT files in there'),
    ].filter(Boolean).join(' · ');
    await load();
  }

  async function remove(track: Track) {
    deleting = true;
    result = '';
    refusals = [];
    const response = await fetch(`/api/v1/tracks/${encodeURIComponent(track.id)}`, { method: 'DELETE' }).catch(() => null);
    deleting = false;
    asked = null;
    if (response?.ok) result = t('File deleted');
    else refusals = [{ reason: t('The file could not be deleted'), names: [track.name] }];
    await load();
  }

  const started = (track: Track) =>
    track.started ? new Intl.DateTimeFormat(locale(), { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(track.started)) : '';
  const facts = (track: Track) => [started(track), kilometres(track.metres), hoursAndMinutes(track.seconds)].join(' · ');
</script>

<section class="flex max-w-3xl flex-col gap-3" aria-label={t('Track files')}>
  <Heading size="small" tag="h2">{t('Track files')}</Heading>
  <Text color="muted">{t('GPX, TCX and FIT files from a watch, a bike computer or a phone. They stay on your server, unchanged, until you delete them.')}</Text>
  {#if found}<Text size="small" color="muted">{t('Files copied into this folder are found too:')} <code class="break-all">{found.folder}</code></Text>{/if}
  <div class="flex flex-wrap items-center gap-3">
    <input class="hidden" type="file" multiple accept=".gpx,.tcx,.fit,.gz,.zip" aria-label={t('Add track files')} bind:this={picker} onchange={send} />
    <input class="hidden" type="file" webkitdirectory aria-label={t('Add a folder')} bind:this={folderPicker} onchange={send} />
    <Button size="small" variant="outline" leadingIcon={mdiMapMarkerPath} loading={sending} onclick={() => picker?.click()}>{t('Add track files')}</Button>
    <Button size="small" variant="ghost" disabled={sending} onclick={() => folderPicker?.click()}>{t('Add a folder')}</Button>
    <span class="text-sm" role="status">{progress || result}</span>
  </div>
  {#if refusals.length}
    <ul class="flex flex-col gap-1 text-sm break-words text-danger" role="alert">
      {#each refusals as { reason, names } (reason)}
        <li>
          {#if names.length === 1}
            {names[0]}: {reason}
          {:else}
            <details><summary>{reason} ({names.length})</summary><span class="text-gray-600 dark:text-gray-400">{names.join(', ')}</span></details>
          {/if}
        </li>
      {/each}
    </ul>
  {/if}
  {#if failed}
    <p class="text-sm text-danger">{t('The track files could not be listed.')}</p>
  {:else if found}
    {#if found.closed}<p class="text-sm text-danger" role="alert">{t(PROBLEMS['closed'])}</p>{/if}
    {#if found.waiting}<p class="text-sm" role="status">{t('Files still to be read: {count}', { count: found.waiting })}</p>{/if}
    {#if found.ignored}<p class="text-sm text-danger">{t('Files past the limit, not read: {count}', { count: found.ignored })}</p>{/if}
    {#if found.tracks.length}
      <ul class="flex max-h-96 flex-col divide-y divide-gray-200 overflow-y-auto rounded-xl border border-gray-200 dark:divide-gray-800 dark:border-gray-800" data-testid="track-list">
        {#each found.tracks as track (track.name)}
          <li class="flex flex-wrap items-center justify-between gap-2 px-4 py-2">
            <span class="min-w-0 flex-1">
              <span class="private-name block font-medium break-all">{track.name}</span>
              {#if track.problem}
                <span class="text-sm text-danger">{t(PROBLEMS[track.problem])}</span>
              {:else}
                <span class="text-sm text-gray-600 tabular-nums dark:text-gray-400">{facts(track)}</span>
                {#if track.duplicate}<span class="block text-sm text-gray-600 dark:text-gray-400">{t('Same activity as another file, not used')}</span>{/if}
              {/if}
            </span>
            {#if asked === track.name}
              <span class="flex flex-wrap items-center gap-2 text-sm">
                {t('Delete this file for good?')}
                <Button size="small" color="danger" loading={deleting} onclick={() => remove(track)}>{t('Delete')}</Button>
                <Button size="small" variant="ghost" disabled={deleting} onclick={() => (asked = null)}>{t('Cancel')}</Button>
              </span>
            {:else if track.id}
              <Button size="small" variant="ghost" color="danger" leadingIcon={mdiDeleteOutline} aria-label={t('Delete {name}', { name: track.name })} onclick={() => (asked = track.name)}>{t('Delete')}</Button>
            {/if}
          </li>
        {/each}
      </ul>
    {:else if !found.waiting}
      <Text size="small" color="muted">{t('No track files yet.')}</Text>
    {/if}
  {/if}
</section>
