<script lang="ts">
  import { Button, Heading, Text } from '@immich/ui';
  import { mdiAccountGroupOutline, mdiCheckCircleOutline, mdiContentSaveOutline, mdiDeleteOutline, mdiWifi } from '@mdi/js';
  import { onMount } from 'svelte';
  import { api, post } from '#lib/api.ts';
  import type { components } from '#lib/api-types.ts';
  import { fileSize } from '#lib/format.ts';
  import { internalHost } from '#lib/hosts.ts';
  import { N_, t } from '#lib/i18n.svelte.ts';
  import ModelSetup from '#lib/ModelSetup.svelte';
  import SettingsChecks from '#lib/SettingsChecks.svelte';
  import SettingsEditor from '#lib/SettingsEditor.svelte';
  import TrackFiles from '#lib/TrackFiles.svelte';
  import UpdateCheck from '#lib/UpdateCheck.svelte';

  type CacheStats = components['schemas']['CacheStats'];
  type Connection = components['schemas']['Connection'];

  // Bumped after the connection saves, so the settings below show where its values now come from.
  let reloads = $state(0);
  let modelReloads = $state(0);
  let caches = $state<CacheStats[]>([]);
  let note = $state('');

  let connection = $state<Connection | null>(null);
  let url = $state('');
  let key = $state('');
  let publicUrl = $state('');
  // Shown beside a URL only the app's network reaches, or once one is saved.
  const askPublicUrl = $derived(internalHost(url) || Boolean(connection?.public_url));
  let greeting = $state('');
  let refusal = $state('');
  let checking = $state(false);

  const CACHE_LABELS: Record<string, string> = {
    video: N_('Video cache'),
    thumbnail: N_('Thumbnail cache'),
    prepared_source: N_('Prepared-source cache'),
  };

  onMount(() => {
    void api<CacheStats[]>('/caches').then((found) => (caches = found));
    void api<Connection>('/connection').then((found) => {
      connection = found;
      // Someone who started typing before the answer came keeps what they typed.
      if (!url) url = found.url;
      if (!publicUrl) publicUrl = found.public_url;
    });
  });

  // The key field always loads empty: the stored key never comes to the browser. Empty means keep it.
  async function send(method: 'POST' | 'PUT') {
    checking = true;
    greeting = '';
    refusal = '';
    const response = await fetch(method === 'POST' ? '/api/v1/connection/test' : '/api/v1/connection', {
      method,
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ url, api_key: key, ...(askPublicUrl ? { public_url: publicUrl } : {}) }),
    });
    const body = await response.json().catch(() => ({}));
    checking = false;
    if (!response.ok) {
      refusal = typeof body.detail === 'string' ? t(body.detail) : t('The connection could not be checked.');
      return;
    }
    if (method === 'POST') {
      greeting = t('Connected as: {name}', { name: body.user });
      return;
    }
    connection = body;
    key = '';
    greeting = t('Saved to the database');
    reloads += 1;
  }

  async function clear(name: string) {
    const { body } = await post<{ removed: number }>(`/caches/${name}/clear`, {});
    note = t('Cleared {count} entries from the {cache}.', { count: body.removed, cache: t(CACHE_LABELS[name]).toLowerCase() });
    caches = await api<CacheStats[]>('/caches');
  }

</script>

<svelte:head><title>{t('Settings')} · Immich Memories</title></svelte:head>

<div class="flex flex-col gap-8">
  <div class="flex flex-col gap-1">
    <Heading size="large" tag="h1">{t('Settings')}</Heading>
    <Text color="muted">{t('Every setting and where its value comes from. What you save here goes to the database; config.yaml and the environment are never written, and they win over it.')}</Text>
  </div>

  <section class="flex max-w-3xl flex-col gap-3" aria-label={t('Immich Connection')}>
    <Heading size="small" tag="h2">{t('Immich Connection')}</Heading>
    <form class="grid gap-3 sm:grid-cols-2" onsubmit={(event) => { event.preventDefault(); void send('POST'); }}>
      <label class="flex flex-col gap-1 text-sm font-medium">{t('Immich Server URL')}
        <input class="rounded-lg border border-gray-300 bg-light px-3 py-2 dark:border-gray-700" type="url" bind:value={url} placeholder="https://photos.example.com" autocomplete="url" />
      </label>
      <label class="flex flex-col gap-1 text-sm font-medium">{t('API Key')}
        <input class="rounded-lg border border-gray-300 bg-light px-3 py-2 dark:border-gray-700" type="password" bind:value={key} autocomplete="off"
          placeholder={connection?.has_key ? t('Saved - type a new key to replace it') : ''} />
      </label>
      {#if askPublicUrl}
        <label class="flex flex-col gap-1 text-sm font-medium sm:col-span-2">{t('Public URL')}
          <input class="rounded-lg border border-gray-300 bg-light px-3 py-2 dark:border-gray-700" type="url" bind:value={publicUrl} placeholder="https://photos.example.com" autocomplete="url" />
          <span class="text-xs font-normal text-gray-600 dark:text-gray-400">{t('Links to Immich in your browser use this address.')}</span>
        </label>
      {/if}
      <div class="flex flex-wrap items-center gap-2 sm:col-span-2">
        <Button type="submit" size="small" variant="outline" leadingIcon={mdiWifi} loading={checking}>{t('Test Connection')}</Button>
        <Button size="small" leadingIcon={mdiContentSaveOutline} disabled={checking} onclick={() => send('PUT')}>{t('Save Config')}</Button>
        {#if greeting}<span class="flex items-center gap-1 text-sm text-success" role="status"><svg viewBox="0 0 24 24" class="size-4 fill-current" aria-hidden="true"><path d={mdiCheckCircleOutline} /></svg>{greeting}</span>{/if}
        {#if refusal}<span class="text-sm text-danger" role="alert">{refusal}</span>{/if}
      </div>
    </form>
  </section>

  <a href="/app/settings/people" class="flex w-fit items-center gap-3 rounded-2xl border border-gray-200 px-4 py-3 hover:border-primary dark:border-gray-800">
    <svg viewBox="0 0 24 24" class="size-6 fill-current text-primary" aria-hidden="true"><path d={mdiAccountGroupOutline} /></svg>
    <span><span class="block font-medium">{t('People')}</span><span class="text-sm text-gray-600 dark:text-gray-400">{t('Who is who, their roles and relationships.')}</span></span>
  </a>

  <TrackFiles reloads={reloads + modelReloads} onSaved={() => reloads++} />

  <UpdateCheck />

  <SettingsChecks reloads={reloads + modelReloads} />
  <ModelSetup reloads={reloads + modelReloads} />
  <SettingsEditor {reloads} onSaved={() => modelReloads++} />

  <section class="flex flex-col gap-3" aria-label={t('Caches')}>
    <Heading size="small" tag="h2">{t('Caches')}</Heading>
    <ul class="flex flex-col divide-y divide-gray-200 rounded-xl border border-gray-200 dark:divide-gray-800 dark:border-gray-800">
      {#each caches as cache (cache.name)}
        <li class="flex flex-wrap items-center justify-between gap-2 px-4 py-2">
          <span><span class="font-medium">{t(CACHE_LABELS[cache.name])}</span> <span class="text-sm text-gray-600 tabular-nums dark:text-gray-400">{t('Entries: {count}', { count: cache.items })} · {fileSize(cache.bytes)}</span></span>
          <Button size="small" variant="ghost" color="danger" leadingIcon={mdiDeleteOutline} disabled={!cache.items} onclick={() => clear(cache.name)}>{t('Clear')}</Button>
        </li>
      {/each}
    </ul>
    {#if note}<p class="text-sm" role="status">{note}</p>{/if}
  </section>
</div>
