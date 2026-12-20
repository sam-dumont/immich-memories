<script lang="ts">
  import { Button } from '@immich/ui';
  import { onMount } from 'svelte';
  import { api, post } from './api';
  import type { components } from './api-types';
  import { t } from './i18n.svelte';

  type SurveyBanner = components['schemas']['SurveyBanner'];
  type Choice = components['schemas']['SurveyChoice']['choice'];

  let banner = $state<SurveyBanner | null>(null);

  // The server decides (opt-outs, what was chosen, the version). Both calls stay on this app.
  onMount(() => {
    void api<SurveyBanner>('/survey').then((found) => (banner = found)).catch(() => (banner = null));
  });

  async function choose(choice: Choice) {
    // Open the tab first, inside the click, so a popup blocker lets it through.
    if (choice === 'taken' && banner) window.open(banner.url, '_blank', 'noopener,noreferrer');
    if (banner) banner.show = false;
    await post('/survey/choice', { choice }).catch(() => undefined);
  }
</script>

{#if banner?.show}
  <aside class="mb-4 flex flex-col gap-3 rounded-2xl bg-primary/10 px-4 py-3 text-sm" aria-label={t('A small favour?')} data-testid="survey-banner">
    <div class="flex flex-col gap-1">
      <span class="font-medium">{t('A small favour?')}</span>
      <span>{t("Immich Memories has no telemetry, on purpose, so I can't see how you use it or where it gets in your way. If you have three minutes, this anonymous survey would help a lot: no email, no name, your IP isn't stored, and you see exactly what gets sent before you send it.")}</span>
    </div>
    <div class="flex flex-wrap items-center gap-2">
      <Button size="small" onclick={() => choose('taken')}>{t('Take the survey')}</Button>
      <Button size="small" variant="outline" onclick={() => choose('later')}>{t('Later')}</Button>
      <Button size="small" variant="ghost" color="secondary" onclick={() => choose('never')}>{t("Don't ask me again")}</Button>
    </div>
  </aside>
{/if}
