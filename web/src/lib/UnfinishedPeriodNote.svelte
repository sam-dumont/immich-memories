<script lang="ts">
  import type { components } from './api-types';
  import { locale, t } from './i18n.svelte';

  type UnfinishedPeriod = components['schemas']['UnfinishedPeriod'];

  // A cut or render refused because its period is not over. The box makes this one film anyway;
  // the page clears it once that film starts, so the next one asks again.
  let { period, allowed = $bindable() }: { period: UnfinishedPeriod; allowed: boolean } = $props();
  const ready = $derived(new Date(`${period.ready_on}T00:00:00`).toLocaleDateString(locale(), { dateStyle: 'long' }));
</script>

<section class="flex flex-col gap-2 rounded-2xl border border-gray-200 p-5 text-sm dark:border-gray-800" aria-label={t('Period not over yet')}>
  <p class="font-medium">{t('{period} is not over yet: its film can be made from {date}.', { period: period.label, date: ready })}</p>
  <label class="flex items-center gap-2"><input type="checkbox" bind:checked={allowed} />{t('Make it anyway: this period isn’t over, the film will stop at today')}</label>
</section>
