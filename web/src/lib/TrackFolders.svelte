<script lang="ts">
  import { Button, Text } from '@immich/ui';
  import { mdiFolderPlusOutline, mdiRefresh } from '@mdi/js';
  import { ago } from './ago';
  import { api, post } from './api';
  import type { components } from './api-types';
  import { N_, t } from './i18n.svelte';

  type Status = components['schemas']['TrackStatus'];
  type SettingsView = components['schemas']['SettingsView'];
  type SettingRow = components['schemas']['SettingRow'];

  let { status, reloads = 0, onScan, onSaved }: {
    status: Status;
    // Bumped by the page when the settings below saved something.
    reloads?: number;
    onScan: () => Promise<void>;
    onSaved?: () => void;
  } = $props();

  const KEY = 'tracks.folders';
  const STATES: Record<string, string> = {
    partly: N_("The app can't open a folder inside this one. Check its permissions."),
    closed: N_("The app can't open this folder. Check who owns it and its permissions."),
    missing: N_('This folder is not there now.'),
    empty: N_('This folder is empty. If that is meant, take it out of the list.'),
    silent: N_("This folder doesn't answer."),
  };

  let setting = $state<SettingRow | null>(null);
  let path = $state('');
  let saving = $state(false);
  let refusal = $state('');

  const named = $derived((setting?.value ?? []) as string[]);

  $effect(() => {
    void reloads;
    void api<SettingsView>('/settings').then(read).catch(() => (setting = null));
  });

  function read(view: SettingsView) {
    setting = view.sections.flatMap((section) => section.settings).find((row) => row.key === KEY) ?? null;
  }

  async function save(folders: string[]) {
    saving = true;
    refusal = '';
    const { status: code, body } = await post<SettingsView>('/settings', { values: { [KEY]: JSON.stringify(folders) } });
    saving = false;
    if (code !== 200) {
      refusal = body.detail ?? t('The settings could not be saved.');
      return;
    }
    path = '';
    read(body);
    onSaved?.();
    await onScan();
  }

  // The setting may write a folder as `~/tracks`, so its entry is the one at the same place.
  const canRemove = $derived(setting?.editable && named.length === status.folders.length - 1);
</script>

<div class="flex flex-col gap-3">
  <ul class="flex flex-col divide-y divide-gray-200 rounded-xl border border-gray-200 dark:divide-gray-800 dark:border-gray-800" data-testid="track-folders">
    {#each status.folders as folder, place (folder.path)}
      <li class="flex flex-wrap items-center justify-between gap-2 px-4 py-2">
        <span class="min-w-0 flex-1">
          <code class="private-name block text-sm break-all">{folder.path}</code>
          <span class="block text-sm text-gray-600 dark:text-gray-400">
            {folder.own ? t('Uploads go here. Files copied into it are found too.') : t('Only read: the app changes nothing in it.')}
          </span>
          <span class="block text-sm text-gray-600 tabular-nums dark:text-gray-400">
            {folder.looked_at
              ? `${t('Files: {count}', { count: folder.files })} · ${t('Last look: {when}', { when: ago(folder.looked_at) })}`
              : t('Not looked at yet')}
          </span>
          {#if folder.state && STATES[folder.state]}
            <span class="block text-sm text-danger">
              {t(STATES[folder.state])}
              {#if folder.away}{t('Files remembered but not used: {count}', { count: folder.away })}{/if}
            </span>
          {/if}
        </span>
        {#if canRemove && !folder.own}
          <Button size="small" variant="ghost" disabled={saving} aria-label={t('Remove {name}', { name: folder.path })}
            onclick={() => save(named.filter((_, number) => number !== place - 1))}>{t('Remove')}</Button>
        {/if}
      </li>
    {/each}
  </ul>

  {#if setting?.editable}
    <form class="flex flex-wrap items-end gap-3" onsubmit={(event) => { event.preventDefault(); void save([...named, path.trim()]); }}>
      <label class="flex min-w-0 flex-1 flex-col gap-1 text-sm font-medium">{t('Another folder on the server')}
        <input class="w-full rounded-lg border border-gray-300 bg-light px-3 py-1.5 dark:border-gray-700" bind:value={path} placeholder="/tracks" autocomplete="off" />
      </label>
      <Button type="submit" size="small" variant="outline" leadingIcon={mdiFolderPlusOutline} loading={saving} disabled={!path.trim()}>{t('Use this folder')}</Button>
    </form>
  {:else if setting}
    <Text size="small" color="muted">
      {setting.source === 'env'
        ? t('Set by {name} (environment)', { name: setting.override ?? '' })
        : t('Set in config.yaml as {key}', { key: setting.override ?? '' })}
    </Text>
  {/if}
  {#if refusal}<p class="text-sm text-danger" role="alert">{refusal}</p>{/if}

  <div class="flex flex-wrap items-center gap-3">
    <Button size="small" variant="ghost" leadingIcon={mdiRefresh} loading={status.scanning} onclick={onScan}>{t('Look for new files now')}</Button>
    {#if status.waiting}<span class="text-sm" data-testid="tracks-waiting">{t('Files still to be read: {count}', { count: status.waiting })}</span>{/if}
    {#if status.failed && !status.scanning}<span class="text-sm text-danger">{t('The last look ended with an error. The server log says which.')}</span>{/if}
  </div>
  {#if status.ignored}
    <p class="text-sm text-danger">{t('The app reads {limit} files at most. Not read: {count}', { limit: status.limit, count: status.ignored })}</p>
  {/if}
</div>
