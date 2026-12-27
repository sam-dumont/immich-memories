<script lang="ts">
  import type { components } from './api-types';
  import { t } from './i18n.svelte';
  import { unfinishedReason } from './unfinishedPeriod';

  type UnfinishedPeriod = components['schemas']['UnfinishedPeriod'];

  // A film refused because its period is not over. The box makes this one film anyway; the page
  // clears it once that film starts, so the next one asks again. `said`: the job's own panel,
  // right above, already gives the reason.
  let { period, said = false, allowed = $bindable() }: { period: UnfinishedPeriod; said?: boolean; allowed: boolean } = $props();
</script>

<section class="flex flex-col gap-2 rounded-2xl border border-gray-200 p-5 text-sm dark:border-gray-800" aria-label={t('Period not over yet')}>
  {#if !said}<p class="font-medium">{unfinishedReason(period)}</p>{/if}
  <label class="flex items-center gap-2"><input type="checkbox" bind:checked={allowed} />{t('Make it anyway: this period isn’t over, the film will stop at today')}</label>
</section>
