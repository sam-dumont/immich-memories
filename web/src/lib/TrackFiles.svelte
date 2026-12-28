<script lang="ts">
  import { Button, Heading, Text } from '@immich/ui';
  import { mdiDeleteOutline, mdiMapMarkerPath } from '@mdi/js';
  import { onMount } from 'svelte';
  import { api } from './api';
  import type { components } from './api-types';
  import { hoursAndMinutes, kilometres } from './format';
  import { locale, N_, t } from './i18n.svelte';
  import TrackFolders from './TrackFolders.svelte';
  import { isTrack, isZip, uploadsIn } from './track-uploads';

  type Tracks = components['schemas']['Tracks'];
  type Status = components['schemas']['TrackStatus'];
  type Track = components['schemas']['Track'];

  let { reloads = 0, onSaved }: { reloads?: number; onSaved?: () => void } = $props();

  const PROBLEMS: Record<string, string> = {
    not_a_track: N_('Not a GPX, TCX or FIT file'),
    too_large: N_('Too large'),
    damaged: N_('Damaged or incomplete'),
    no_route: N_('No positions with a time in it'),
    not_outdoors: N_('Indoor or virtual ride: its places are not real'),
    no_access: N_("Can't be opened: check its permissions"),
    full: N_('The folder is full'),
    closed: N_("The app can't write in its own folder. Check who owns it and its permissions."),
  };

  const PAGE = 50;
  // The most the server gives in one answer.
  const MOST = 200;
  const WHILE_SCANNING_MS = 1000;
  const OTHERWISE_MS = 15_000;

  let status = $state<Status | null>(null);
  let found = $state<Tracks | null>(null);
  // How many rows the person asked for: every refresh brings that many.
  let wanted = PAGE;
  // Whether the list must be asked again, and which request for it is the newest.
  let stale = true;
  let newest = 0;
  let year = $state('');
  let sport = $state('');
  let failed = $state(false);
  let sending = $state(false);
  let progress = $state('');
  let deleting = $state(false);
  // The file whose deletion is being confirmed, by `rowOf`.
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

  const read = (folders: Status) => folders.folders.reduce((sum, folder) => sum + folder.files, 0) - folders.waiting;

  // The status is cheap to ask; the list is asked again only when it can have changed.
  async function load() {
    clearTimeout(timer);
    try {
      const before = status;
      status = await api<Status>('/tracks/status');
      if (before && (read(before) !== read(status) || (before.scanning && !status.scanning))) stale = true;
      if (stale) await list();
      failed = false;
    } catch {
      failed = true;
    }
    clearTimeout(timer);
    timer = setTimeout(load, status?.scanning ? WHILE_SCANNING_MS : OTHERWISE_MS);
  }

  const pageOf = (offset: number, limit: number) => {
    const query = new URLSearchParams({ offset: String(offset), limit: String(limit) });
    if (year) query.set('year', year);
    if (sport) query.set('sport', sport);
    return api<Tracks>(`/tracks?${query}`);
  };

  // As many as are wanted, so a scan in the background never folds the list up. When two of
  // these overlap, the one asked last counts, whichever answers first.
  async function list() {
    const mine = ++newest;
    stale = false;
    try {
      let page = await pageOf(0, Math.min(wanted, MOST));
      // By row: a file that comes in between two answers moves the others down.
      const rows = new Map(page.tracks.map((track) => [rowOf(track), track]));
      while (mine === newest && page.next_offset && page.next_offset < wanted) {
        page = await pageOf(page.next_offset, Math.min(wanted - page.next_offset, MOST));
        for (const track of page.tracks) rows.set(rowOf(track), track);
      }
      if (mine !== newest) return;
      // The last file of the chosen year or sport is gone: back to all of them.
      const [yearGone, sportGone] = [year && !page.years.includes(Number(year)), sport && !page.sports.includes(sport)];
      if (yearGone) year = '';
      if (sportGone) sport = '';
      if (yearGone || sportGone) await list();
      else found = { ...page, tracks: [...rows.values()] };
    } catch (error) {
      if (mine !== newest) return;
      stale = true;
      throw error;
    }
  }

  async function more() {
    if (!found?.next_offset) return;
    wanted = found.next_offset + PAGE;
    await list().catch(() => (failed = true));
  }

  async function choose() {
    found = found && { ...found, tracks: [] };
    wanted = PAGE;
    await list().catch(() => (failed = true));
  }

  async function scan() {
    await fetch('/api/v1/tracks/scan', { method: 'POST' }).catch(() => null);
    await load();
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
    await reload();
  }

  async function reload() {
    stale = true;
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
    await reload();
  }

  // The same file can be in two folders, under one name.
  const rowOf = (track: Track) => `${track.folder}/${track.name}`;
  // The hosts of `config/models/network.py`, which a test compares these with.
  const groundHosts = 'server.arcgisonline.com, s3.amazonaws.com, esa-worldcover.s3.eu-central-1.amazonaws.com, esa-worldcover-s2.s3.eu-central-1.amazonaws.com';
  const started = (track: Track) =>
    track.started ? new Intl.DateTimeFormat(locale(), { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(track.started)) : '';
  const facts = (track: Track) => [started(track), track.sport.replaceAll('_', ' '), kilometres(track.metres), hoursAndMinutes(track.seconds)].filter(Boolean).join(' · ');

  const choice = 'rounded-lg border border-gray-300 bg-light px-3 py-1.5 dark:border-gray-700';
</script>

<section class="flex max-w-3xl flex-col gap-3" aria-label={t('Track files')}>
  <Heading size="small" tag="h2">{t('Track files')}</Heading>
  <Text color="muted">{t('GPX, TCX and FIT files from a watch, a bike computer or a phone. They stay on your server, unchanged, until you delete them.')}</Text>
  <Text size="small" color="muted">{t('With Map tiles on, a film that shows a route asks {hosts} for the map tiles of its area. They never get a file or a position.', { hosts: groundHosts })}</Text>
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
  {#if status}<TrackFolders {status} {reloads} {onSaved} onScan={scan} />{/if}
  {#if failed}<p class="text-sm text-danger">{t('The track files could not be listed.')}</p>{/if}
  {#if found}
    {#if found.years.length > 1 || found.sports.length > 1}
      <div class="flex flex-wrap items-center gap-3 text-sm">
        <select class={choice} aria-label={t('Year')} bind:value={year} onchange={choose}>
          <option value="">{t('Every year')}</option>
          {#each found.years as one (one)}<option value={String(one)}>{one}</option>{/each}
        </select>
        <select class={choice} aria-label={t('Sport')} bind:value={sport} onchange={choose}>
          <option value="">{t('Every sport')}</option>
          {#each found.sports as one (one)}<option value={one}>{one.replaceAll('_', ' ')}</option>{/each}
        </select>
        <span class="text-gray-600 tabular-nums dark:text-gray-400">{t('Files: {count}', { count: found.total })}</span>
      </div>
    {/if}
    {#if found.tracks.length}
      <ul class="flex max-h-96 flex-col divide-y divide-gray-200 overflow-y-auto rounded-xl border border-gray-200 dark:divide-gray-800 dark:border-gray-800" data-testid="track-list">
        {#each found.tracks as track (rowOf(track))}
          <li class="flex flex-wrap items-center justify-between gap-2 px-4 py-2">
            <span class="min-w-0 flex-1">
              <span class="private-name block font-medium break-all">{track.name}</span>
              {#if track.problem}
                <span class="text-sm text-danger">{t(PROBLEMS[track.problem])}</span>
              {:else}
                <span class="text-sm text-gray-600 tabular-nums dark:text-gray-400">{facts(track)}</span>
                {#if track.duplicate}<span class="block text-sm text-gray-600 dark:text-gray-400">{t('Same activity as another file, not used')}</span>{/if}
              {/if}
              {#if !track.own}<span class="block text-sm text-gray-600 dark:text-gray-400" title={track.folder}>{t('In a folder the app only reads')}</span>{/if}
            </span>
            {#if asked === rowOf(track)}
              <span class="flex flex-wrap items-center gap-2 text-sm">
                {t('Delete this file for good?')}
                <Button size="small" color="danger" loading={deleting} onclick={() => remove(track)}>{t('Delete')}</Button>
                <Button size="small" variant="ghost" disabled={deleting} onclick={() => (asked = null)}>{t('Cancel')}</Button>
              </span>
            {:else if track.own && track.id}
              <Button size="small" variant="ghost" color="danger" leadingIcon={mdiDeleteOutline} aria-label={t('Delete {name}', { name: track.name })} onclick={() => (asked = rowOf(track))}>{t('Delete')}</Button>
            {/if}
          </li>
        {/each}
        {#if found.next_offset}
          <li class="px-4 py-2"><Button size="small" variant="ghost" onclick={more}>{t('Show more')}</Button></li>
        {/if}
      </ul>
    {:else if !status?.waiting}
      <Text size="small" color="muted">{t('No track files yet.')}</Text>
    {/if}
  {/if}
</section>
