<script lang="ts">
  import { Button } from '@immich/ui';
  import { api, post, thumbnail } from '#lib/api.ts';
  import type { components } from '#lib/api-types.ts';
  import { t } from '#lib/i18n.svelte.ts';

  type RunEvent = components['schemas']['RunEvent'];

  let { runId }: { runId: string } = $props();

  let event = $state<RunEvent | null>(null);
  let name = $state('');
  let sending = $state(false);
  let problem = $state('');
  let said = $state('');

  // Only a web link becomes one: the address was found by a search.
  const page = $derived(event?.page && /^https?:\/\//i.test(event.page) ? event.page : null);
  const path = $derived(`/runs/${encodeURIComponent(runId)}/event`);

  $effect(() => {
    void api<RunEvent>(path)
      .then((found) => {
        event = found;
        name = found.name ?? '';
      })
      .catch(() => (event = null));
  });

  const saved = () => t('Saved. Render the film again to use it.');

  async function change(body: { name?: string | null; not_of_it?: string; again?: boolean }, done: string) {
    sending = true;
    problem = said = '';
    const { status, body: answer } = await post<RunEvent>(path, body);
    sending = false;
    if (status >= 400) {
      problem = answer.detail ?? t('The event could not be saved.');
      return;
    }
    event = answer;
    name = answer.name ?? '';
    said = done;
  }
</script>

{#if event?.days.length}
  <form class="flex flex-col items-start gap-2" data-testid="film-event"
    onsubmit={(submitted) => { submitted.preventDefault(); void change({ name: name.trim() || null }, saved()); }}>
    <label class="flex flex-col gap-1 text-sm">{t('Event')}
      <input class="rounded-lg border border-gray-300 bg-transparent px-3 py-2 dark:border-gray-700" maxlength="80" placeholder={t('None')} bind:value={name} disabled={sending} />
    </label>
    {#each event.choices as choice (choice)}
      <p class="flex flex-wrap items-center gap-2 text-sm" data-testid="event-question">{t('Was this {name}?', { name: choice })}
        <Button size="small" variant="outline" disabled={sending} onclick={() => void change({ name: choice }, saved())}>{t('Yes')}</Button>
      </p>
    {/each}
    {#if page}<a href={page} target="_blank" rel="noreferrer" class="text-sm underline">{t('Where it was found')}</a>{/if}
    <div class="flex flex-wrap gap-2">
      <Button type="submit" size="small" variant="outline" disabled={sending}>{t('Save event')}</Button>
      {#if event.name || event.choices.length}<Button size="small" variant="ghost" disabled={sending} onclick={() => void change({ name: null }, saved())}>{t('No event')}</Button>{/if}
      {#if event.looked}<Button size="small" variant="ghost" disabled={sending} onclick={() => void change({ again: true }, t('Forgotten. The next film of this day looks again.'))}>{t('Look again')}</Button>{/if}
    </div>
    {#if event.pictures.length}
      <details class="text-sm">
        <summary>{t('Pictures of this event')}</summary>
        <ul class="mt-2 flex flex-wrap gap-2">
          {#each event.pictures as picture (picture)}
            <li class="flex w-24 flex-col gap-1">
              <img class="h-24 w-24 rounded-lg object-cover" src={thumbnail(picture)} alt="" loading="lazy" />
              <Button size="small" variant="ghost" disabled={sending} onclick={() => void change({ not_of_it: picture }, saved())}>{t('Not part of it')}</Button>
            </li>
          {/each}
        </ul>
      </details>
    {/if}
    {#if problem}<p class="text-sm text-danger" role="alert">{problem}</p>{/if}
    {#if said}<p class="text-sm" role="status">{said}</p>{/if}
  </form>
{/if}
