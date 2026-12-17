<script lang="ts">
  import { Button } from '@immich/ui';
  import type { components } from './api-types';
  import { N_, t } from './i18n.svelte';

  type EmptyCut = components['schemas']['EmptyCut'];

  // What dropped the pictures, by the kind source admission records (`admission_drops.py`).
  const KINDS: Record<EmptyCut['dropped'][number]['kind'], string> = {
    provenance: N_('No camera metadata (exported, downloaded or forwarded copies): {n}'),
    date: N_('Outside the film’s dates: {n}'),
    scope: N_('Outside the album, library or place the film asks for: {n}'),
    copy: N_('Other files of pictures already in the pool: {n}'),
    too_long: N_('Videos too long to fetch, or with no length: {n}'),
    hidden: N_('Hidden from the Immich timeline: {n}'),
    other: N_('Left out for another reason: {n}'),
  };

  let { empty, accepted, onAccept }: { empty: EmptyCut; accepted: boolean; onAccept: () => void } = $props();
  const dropped = $derived(empty.dropped.reduce((sum, row) => sum + row.count, 0));
</script>

<section class="flex flex-col gap-2 rounded-2xl border border-gray-200 p-5 text-sm dark:border-gray-800" aria-label={t('Why the cut is empty')}>
  <p class="font-medium">{t('No pictures left for this film: {found} found, {dropped} dropped.', { found: empty.found, dropped })}</p>
  <ul class="list-inside list-disc">
    {#each empty.dropped as row (row.kind)}<li>{t(KINDS[row.kind], { n: row.count })}</li>{/each}
  </ul>
  {#if empty.fix === 'accept_any_provenance'}
    {#if accepted}
      <p role="status">{t('Turned on. Cut again to use them.')}</p>
    {:else}
      <p>{t('“Accept forwarded and downloaded media” in Length and pictures keeps them.')}</p>
      <Button size="small" class="w-fit" onclick={onAccept}>{t('Turn it on')}</Button>
    {/if}
  {/if}
</section>
