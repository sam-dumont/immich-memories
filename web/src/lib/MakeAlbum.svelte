<script lang="ts">
  import { Button } from '@immich/ui';
  import { mdiImageAlbum } from '@mdi/js';
  import { post } from '#lib/api.ts';
  import type { components } from '#lib/api-types.ts';
  import { t } from '#lib/i18n.svelte.ts';

  type MadeAlbum = components['schemas']['MadeAlbum'];

  let { runId, albumUrl }: { runId: string; albumUrl: string | null } = $props();

  let photosOnly = $state(false);
  let sending = $state(false);
  let problem = $state('');
  let done = $state<MadeAlbum | null>(null);

  // Only a web link becomes one: the URL is built from a setting.
  const shown = $derived(done ? done.album_url : albumUrl);
  const link = $derived(shown && /^https?:\/\//i.test(shown) ? shown : null);

  async function make() {
    sending = true;
    problem = '';
    const { status, body } = await post<MadeAlbum>(`/runs/${encodeURIComponent(runId)}/album`, { photos_only: photosOnly });
    sending = false;
    if (status >= 400) {
      problem = body.detail ?? t('The album could not be made.');
      return;
    }
    done = body;
  }
</script>

<div class="flex flex-col items-start gap-2" data-testid="make-album">
  <form class="flex flex-wrap items-center gap-3" onsubmit={(event) => { event.preventDefault(); void make(); }}>
    <Button type="submit" size="small" variant="outline" leadingIcon={mdiImageAlbum} disabled={sending}>{t('Make an album')}</Button>
    <label class="flex items-center gap-2 text-sm">
      <input type="checkbox" bind:checked={photosOnly} disabled={sending} />{t('Photos only')}
    </label>
  </form>
  {#if problem}<p class="text-sm text-danger" role="alert">{problem}</p>{/if}
  {#if done}
    <p class="text-sm" role="status">
      {done.created ? t('Album {album} made: {count} new.', { album: done.name, count: done.added }) : t('Added to album {album}: {count} new.', { album: done.name, count: done.added })}
      {#if link}<a href={link} target="_blank" rel="noreferrer" class="underline">{t('View in Immich')}</a>{/if}
    </p>
  {:else if link}
    <p class="text-sm"><a href={link} target="_blank" rel="noreferrer" class="underline">{t('Open the album in Immich')}</a></p>
  {/if}
</div>
