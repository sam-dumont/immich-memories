<script lang="ts">
  import { goto } from '$app/navigation';
  import { Alert, Badge, Button, Heading, Text } from '@immich/ui';
  import { mdiArrowLeft, mdiContentSaveOutline, mdiDownload, mdiPlay, mdiUndo } from '@mdi/js';
  import { api, ApiError, thumbnail, type CutShot } from '#lib/api.ts';
  import RenderPanel from '#lib/RenderPanel.svelte';
  import UploadFilm from '#lib/UploadFilm.svelte';
  import FilmFeedback from '#lib/FilmFeedback.svelte';
  import FilmEvent from '#lib/FilmEvent.svelte';
  import MakeAlbum from '#lib/MakeAlbum.svelte';
  import RelabelFilm from '#lib/RelabelFilm.svelte';
  import RunReport from '#lib/RunReport.svelte';
  import type { components } from '#lib/api-types.ts';
  import { CutEditor } from '#lib/cut-edits.svelte.ts';
  import { monthOf, seconds } from '#lib/format.ts';
  import { locale, N_, t } from '#lib/i18n.svelte.ts';
  import { clock, memoryTypeLabel, sourceLabel, statusLabel, weightLabel } from '#lib/labels.ts';
  import ShotInspector from '#lib/ShotInspector.svelte';

  let { data } = $props();
  const run = $derived(data.run);
  const cut = $derived(data.cut);
  const uploadIncomplete = $derived(['pending', 'abandoned'].includes(run.delivery_status) && !!run.delivery_error);
  const canDownload = $derived(run.film || run.film_available || (run.delivery_status === 'delivered' && !!run.immich_asset_id));
  const story = $derived(data.story);
  // Only a web link becomes one: the URL is built from a setting, and a link is the one place
  // a `javascript:` value would run.
  const immichLink = $derived(
    run.immich_asset_url && /^https?:\/\//i.test(run.immich_asset_url) ? run.immich_asset_url : null,
  );

  type Revision = components['schemas']['Revision'];

  // A fresh editor per loaded run: moving from one run's page to another reuses this component.
  const editor = $derived(data.cut ? new CutEditor(data.cut) : null);
  let revisions = $state<Revision[]>([]);
  let saving = $state(false);
  let refusal = $state('');
  let saved = $state<{ number: number; edits: string } | null>(null);
  // The edits the last save wrote, or the revision opened: saving them again would only duplicate it.
  const unsaved = $derived(!!editor && JSON.stringify(editor.edits) !== saved?.edits);
  // Edits no saved revision holds yet: a render or the pool works from a saved one, so they'd be left out.
  const pending = $derived(!!editor?.count && unsaved);
  // The revision the address asked for, until the revisions arrive and it is opened (or not found):
  // the Pool link must start from it even when clicked before it has loaded.
  let opening = $state<number | null>(null);
  // The revision on screen, the one Render and the pool start from; none while it is the cut as chosen.
  const showing = $derived(opening ?? (editor?.count ? (saved?.number ?? null) : null));
  const poolHref = (number: number | null) =>
    `/app/runs/${encodeURIComponent(run.run_id)}/pool${number == null ? '' : `?revision=${number}`}`;

  function open(revision: Revision) {
    if (!editor) return;
    editor.load(revision);
    saved = { number: revision.number, edits: JSON.stringify(editor.edits) };
  }

  // Edits not yet saved go into a revision first, so the pool never starts without them.
  async function openPool(event: MouseEvent) {
    if (!pending) return;
    event.preventDefault();
    const number = await save();
    if (number != null) void goto(poolHref(number));
  }

  $effect(() => {
    const id = data.run.run_id;
    const hasCut = !!data.cut;
    revisions = [];
    saved = null;
    refusal = '';
    // The pool's Preview lands here with the revision it saved, opened and ready to render.
    const asked = Number(new URLSearchParams(location.search).get('revision'));
    opening = hasCut && asked > 0 ? asked : null;
    if (hasCut)
      void api<Revision[]>(`/runs/${encodeURIComponent(id)}/revisions`).then((found) => {
        revisions = found;
        const opened = found.find((revision) => revision.number === asked);
        if (opened) open(opened);
        opening = null;
      });
  });

  async function save(): Promise<number | null> {
    if (!editor) return null;
    saving = true;
    refusal = '';
    try {
      const response = await fetch(`/api/v1/runs/${encodeURIComponent(run.run_id)}/revisions`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(editor.edits),
      });
      const body = await response.json();
      if (!response.ok) throw new ApiError(response.status, body.detail);
      revisions = [...revisions, body as Revision];
      saved = { number: body.number, edits: JSON.stringify(editor.edits) };
      return body.number;
    } catch (reason) {
      refusal = reason instanceof ApiError && reason.detail ? reason.detail : t('The revision could not be saved.');
      return null;
    } finally {
      saving = false;
    }
  }

  // The player on this page, so a mark can take the moment it is at.
  let film = $state<HTMLVideoElement | null>(null);

  let view = $state<'sheet' | 'stories'>('sheet');
  let filter = $state<'all' | 'videos' | 'stills'>('all');
  let selectedId = $state<string | null>(null);
  let inspecting = $state(false);

  // The cut's own shots and the pictures added from the pool, in the order the film plays them.
  const shots = $derived(
    (editor?.shots ?? cut?.shots ?? []).filter((shot) => filter === 'all' || (filter === 'videos') === shot.motion),
  );
  const selected = $derived(shots.find((shot) => shot.asset_id === selectedId) ?? shots[0]);
  const videos = $derived((cut?.shots ?? []).filter((shot) => shot.motion).length);

  function chooseCarrier(assetId: string) {
    filter = 'all';
    selectedId = assetId;
    inspecting = true;
  }

  function choose(shot: CutShot) {
    selectedId = shot.asset_id;
    inspecting = true;
  }

  // Left and right walk the sheet in playback order, the way a contact sheet is read.
  function walk(event: KeyboardEvent) {
    if (editor && event.key === 'z' && (event.metaKey || event.ctrlKey)) {
      editor.undo();
      event.preventDefault();
      return;
    }
    if (!selected || (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft')) return;
    if ((event.target as HTMLElement).closest('input, select, textarea, video')) return;
    const index = shots.indexOf(selected) + (event.key === 'ArrowRight' ? 1 : -1);
    const next = shots[Math.min(Math.max(index, 0), shots.length - 1)];
    selectedId = next.asset_id;
    document.getElementById(`shot-${next.asset_id}`)?.focus();
    event.preventDefault();
  }

  const VIEWS = [
    ['sheet', N_('Contact sheet')],
    ['stories', N_('Stories')],
  ] as const;

  const FILTERS = [
    ['all', N_('All pictures')],
    ['videos', N_('Videos')],
    ['stills', N_('Stills')],
  ] as const;
</script>

<svelte:head><title>{run.album_name ? `${run.album_name} · ` : ''}{memoryTypeLabel(run.memory_type)} · {t('Runs')} · Immich Memories</title></svelte:head>
<svelte:window onkeydown={walk} />

<div class="flex flex-col gap-6">
  <div class="flex flex-col gap-3">
    <a href="/app/runs" class="flex w-fit items-center gap-1 text-sm text-gray-600 hover:text-primary dark:text-gray-400">
      <svg viewBox="0 0 24 24" class="size-4 fill-current" aria-hidden="true"><path d={mdiArrowLeft} /></svg>{t('Back to runs')}
    </a>
    <div class="flex flex-wrap items-center gap-3">
      <Heading size="large" tag="h1">{memoryTypeLabel(run.memory_type)}</Heading>
      <Badge color={run.status === 'completed' ? 'success' : run.status === 'failed' ? 'danger' : 'secondary'}>{statusLabel(run.status)}</Badge>
    </div>
    {#if run.album_name}<p class="font-medium">{run.album_name}</p>{/if}
    <p class="flex flex-wrap gap-x-3 text-sm text-gray-600 tabular-nums dark:text-gray-400">
      <span>{run.run_id}</span>
      <span>{sourceLabel(run.source)}</span>
      {#if cut}
        <span>{t('Pictures: {count}', { count: cut.shots.length })}</span>
        <span>{t('Videos: {count}', { count: videos })}</span>
        <span>{t('{content} of pictures and video', { content: clock(cut.content_seconds) })}</span>
        {#if cut.film_seconds}<span>{t('about {film} of film', { film: clock(cut.film_seconds) })}</span>{/if}
      {/if}
    </p>
    {#if run.film_available}
      <!-- svelte-ignore a11y_media_has_caption -->
      <video bind:this={film} class="w-full max-w-3xl rounded-2xl bg-black" controls preload="metadata" aria-label={t('The film')}
        src={`/api/v1/runs/${encodeURIComponent(run.run_id)}/film`}></video>
    {:else if run.film && run.delivery_status === 'delivered'}
      <Alert color="info" size="small">
        {t('Delivered to Immich. The local file was removed to save disk space.')}
        {#if immichLink}
          <a href={immichLink} target="_blank" rel="noreferrer" class="underline">{t('View in Immich')}</a>
        {:else if run.immich_asset_id}
          <span class="tabular-nums">{run.immich_asset_id}</span>
        {/if}
      </Alert>
    {/if}
    {#if canDownload}
      <div class="flex flex-col items-start gap-2">
        {#if uploadIncomplete}<Alert color="warning" size="small">{run.delivery_error}</Alert>{/if}
        <a href={`/api/v1/runs/${encodeURIComponent(run.run_id)}/download`}
          class={['inline-flex items-center gap-2 rounded-full px-4 py-2 text-sm font-medium', uploadIncomplete ? 'bg-primary text-light' : 'border border-gray-300 text-primary dark:border-gray-700']}>
          <svg viewBox="0 0 24 24" class="size-4 fill-current" aria-hidden="true"><path d={mdiDownload} /></svg>
          {t('Download film')}
        </a>
      </div>
    {/if}
    {#if run.film && run.status === 'completed'}<UploadFilm runId={run.run_id} filmAvailable={run.film_available} />{/if}
    {#if run.immich_asset_id && run.status === 'completed'}<RelabelFilm runId={run.run_id} />{/if}
    {#if run.has_cut && run.status === 'completed'}<MakeAlbum runId={run.run_id} albumUrl={run.immich_album_url ?? null} />{/if}
    {#if run.has_cut}{#key run.run_id}<FilmEvent runId={run.run_id} />{/key}{/if}
    {#if run.film && run.status === 'completed'}{#key run.run_id}<FilmFeedback runId={run.run_id} {film} />{/key}{/if}
    {#if cut?.thesis}<p class="max-w-4xl text-lg">{cut.thesis}</p>{/if}
    {#if story?.preparation}<Text size="small" color="muted">{t(story.preparation)}</Text>{/if}
    {#each run.warnings as warning, index (index)}
      <Alert color="warning" size="small">{warning}</Alert>
    {/each}
    <RunReport runId={run.run_id} />
  </div>

  {#if cut}
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex flex-wrap items-center gap-4">
        {#if story?.stories.length}
          <div class="flex rounded-full border border-gray-200 p-0.5 dark:border-gray-800" role="radiogroup" aria-label={t('View')}>
            {#each VIEWS as [value, label] (value)}
              <button type="button" role="radio" aria-checked={view === value} onclick={() => (view = value)}
                class={['rounded-full px-3 py-1 text-sm', view === value ? 'bg-primary text-light' : 'text-gray-600 hover:text-primary dark:text-gray-400']}>{t(label)}</button>
            {/each}
          </div>
        {/if}
        {#if view === 'sheet'}
          <div class="flex flex-wrap gap-2" role="radiogroup" aria-label={t('Show')}>
            {#each FILTERS as [value, label] (value)}
              <Button size="small" shape="round" role="radio" aria-checked={filter === value}
                variant={filter === value ? 'filled' : 'outline'} color={filter === value ? 'primary' : 'secondary'}
                onclick={() => (filter = value)}>{t(label)}</Button>
            {/each}
          </div>
        {/if}
      </div>
      <div class="flex items-center gap-3">
        <Text size="small" color="muted">{t('Order and timecodes from the saved cut.')}</Text>
        <Button size="small" variant="outline" href={poolHref(showing)} onclick={openPool}>{t('Pool')}</Button>
      </div>
    </div>

    <div class="grid items-start gap-8 lg:grid-cols-[minmax(0,1fr)_24rem]">
      {#if view === 'stories' && story}
        <ol class="flex flex-col gap-4" aria-label={t('Stories')}>
          {#each story.stories as part (part.key)}
            <li class="flex flex-col gap-3 rounded-2xl border border-gray-200 p-4 dark:border-gray-800">
              <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <Heading size="tiny" tag="h3" class="line-clamp-2 min-w-0" title={part.title}>{part.title}</Heading>
                {#if weightLabel(part.weight)}<Badge size="small" color={part.weight === 'dominant' ? 'primary' : 'secondary'}>{weightLabel(part.weight)}</Badge>{/if}
                <span class="text-sm text-gray-600 tabular-nums dark:text-gray-400">{part.day}</span>
                <span class="text-sm text-gray-600 dark:text-gray-400">{t('Pictures: {count}', { count: part.carriers.length })}</span>
              </div>
              {#if part.purpose}<p class="text-sm">{part.purpose}</p>{/if}
              <ul class="grid grid-cols-[repeat(auto-fill,minmax(7rem,1fr))] gap-2">
                {#each part.carriers as carrier (carrier.asset_id)}
                  <li>
                    <button type="button" onclick={() => chooseCarrier(carrier.asset_id)} aria-pressed={selected?.asset_id === carrier.asset_id}
                      class={['flex w-full flex-col gap-1 rounded-lg p-1 text-left', selected?.asset_id === carrier.asset_id ? 'bg-primary/10 ring-2 ring-primary' : 'hover:bg-gray-100 dark:hover:bg-gray-900']}>
                      <span class="relative block aspect-[4/3] overflow-hidden rounded-md bg-gray-100 dark:bg-gray-900">
                        <img src={thumbnail(carrier.asset_id)} alt={carrier.reason || part.title} loading="lazy" decoding="async" class="size-full object-contain" />
                        {#if carrier.motion}<span class="absolute right-1 bottom-1 rounded bg-black/60 p-0.5 text-white"><svg viewBox="0 0 24 24" class="size-3 fill-current" aria-label={t('Video')}><path d={mdiPlay} /></svg></span>{/if}
                      </span>
                      <span class="line-clamp-2 text-[11px]">{carrier.reason}</span>
                    </button>
                  </li>
                {/each}
              </ul>
            </li>
          {/each}
        </ol>
      {:else}
      <ol class="grid grid-cols-[repeat(auto-fill,minmax(9.5rem,1fr))] gap-x-3 gap-y-4" aria-label={t('Cut contact sheet')}>
        {#each shots as shot (shot.asset_id)}
          {#if shot.chapter}
            <li class="col-span-full pt-2 text-sm font-semibold" aria-hidden="true">{monthOf(shot.taken) || shot.chapter}</li>
          {/if}
          <li>
            <button id={`shot-${shot.asset_id}`} type="button" onclick={() => choose(shot)} aria-pressed={selected?.asset_id === shot.asset_id}
              class={['group flex w-full flex-col gap-1.5 rounded-xl p-1 text-left outline-offset-2 focus-visible:outline-2 focus-visible:outline-primary',
                selected?.asset_id === shot.asset_id ? 'bg-primary/10 ring-2 ring-primary' : 'hover:bg-gray-100 dark:hover:bg-gray-900']}>
              <span class="relative block aspect-[4/3] overflow-hidden rounded-lg bg-gray-100 dark:bg-gray-900">
                <img src={thumbnail(editor?.playing(shot) ?? shot.asset_id)} alt={shot.reason || shot.story_title} loading="lazy" decoding="async"
                  class={['size-full object-contain', editor?.isRemoved(shot) && 'opacity-30 grayscale']} />
                {#if editor?.isRemoved(shot)}
                  <span class="absolute inset-x-0 top-1/2 -translate-y-1/2 text-center text-xs font-semibold">{t('Removed')}</span>
                {:else if editor?.isAdded(shot)}
                  <span class="absolute top-1 right-1 rounded bg-primary px-1.5 text-[11px] font-semibold text-light">{t('Added')}</span>
                {:else if editor && editor.playing(shot) !== shot.asset_id}
                  <span class="absolute top-1 right-1 rounded bg-primary px-1.5 text-[11px] font-semibold text-light">{t('Swapped')}</span>
                {/if}
                <span class="absolute top-1 left-1 rounded bg-black/60 px-1.5 text-[11px] font-semibold text-white tabular-nums">{shot.position}</span>
                <span class="absolute right-1 bottom-1 flex items-center gap-0.5 rounded bg-black/60 px-1.5 text-[11px] text-white tabular-nums">
                  {#if shot.motion}<svg viewBox="0 0 24 24" class="size-3 fill-current" aria-label={t('Video')}><path d={mdiPlay} /></svg>{/if}
                  {seconds(editor?.seconds(shot) ?? shot.seconds)}
                </span>
              </span>
              <span class="flex justify-between gap-2 px-0.5 text-[11px] text-gray-600 tabular-nums dark:text-gray-400">
                <span class={shot.new_day ? 'font-semibold text-dark' : ''}>{shot.day}</span><span>{clock(shot.start)}</span>
              </span>
              <span class="line-clamp-2 px-0.5 text-xs">{shot.reason || shot.story_title}</span>
            </button>
          </li>
        {:else}
          <li class="col-span-full"><Text color="muted">{t('No pictures match this filter.')}</Text></li>
        {/each}
      </ol>
      {/if}

      {#if selected}
        <!-- Beside the sheet on a wide screen; over it, closable, on a phone. -->
        <div class={['lg:sticky lg:top-4 lg:block', inspecting ? 'fixed inset-0 z-20 overflow-y-auto bg-light p-4' : 'hidden', 'lg:static lg:z-auto lg:bg-transparent lg:p-0']}>
          <div class="mb-3 lg:hidden">
            <Button size="small" variant="ghost" leadingIcon={mdiArrowLeft} onclick={() => (inspecting = false)}>{t('Back to pictures')}</Button>
          </div>
          {#if editor}<ShotInspector shot={selected} modelPolish={cut.model_polish} captionsRead={cut.captions_read} {editor} poolHref={poolHref(showing)} onpool={openPool} />{/if}
        </div>
      {/if}
    </div>
    {#if editor && (editor.count || editor.history.length)}
      <div class="sticky bottom-20 z-10 flex flex-wrap items-center gap-3 rounded-2xl border border-gray-200 bg-light/95 p-3 shadow-lg backdrop-blur md:bottom-4 dark:border-gray-800">
        <p class="text-sm tabular-nums">
          {t('Changes: {count}', { count: editor.count })} ·
          <span>
            {editor.grows && cut.content_budget_seconds != null
              ? t('{content}: the film grows past its {budget} to hold them', { content: clock(editor.contentSeconds), budget: clock(cut.content_budget_seconds) })
              : clock(editor.contentSeconds)}
          </span>
        </p>
        <div class="ml-auto flex gap-2">
          <Button size="small" variant="ghost" leadingIcon={mdiUndo} disabled={!editor.history.length} onclick={() => editor.undo()}>{t('Undo')}</Button>
          <Button size="small" variant="ghost" disabled={!editor.count} onclick={() => editor.discard()}>{t('Discard changes')}</Button>
          <Button size="small" leadingIcon={mdiContentSaveOutline} loading={saving} disabled={!editor.count || !unsaved}
            onclick={save}>{t('Save revision')}</Button>
        </div>
        {#if refusal}<p class="w-full text-sm text-danger" role="alert">{refusal}</p>{/if}
        {#if saved && !unsaved}<p class="w-full text-sm text-success" role="status">{t('Saved as revision {number}.', { number: saved.number })}</p>{/if}
      </div>
    {/if}

    {#if revisions.length}
      <section class="flex flex-col gap-2">
        <Heading size="tiny" tag="h2">{t('Revisions')}</Heading>
        <ul class="flex flex-col gap-1 text-sm tabular-nums">
          {#each revisions as revision (revision.number)}
            <li class="flex flex-wrap items-center gap-3">
              <span class="font-medium">{t('Revision {number}', { number: revision.number })}</span>
              <span class="text-gray-600 dark:text-gray-400">{new Intl.DateTimeFormat(locale(), { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(revision.created_at))}</span>
              <span>{clock(revision.content_seconds)}</span>
              <Button size="tiny" variant="ghost" onclick={() => open(revision)}>{t('Open')}</Button>
            </li>
          {/each}
        </ul>
      </section>
    {/if}
  {:else if run.status === 'cancelled'}
    <Text color="muted">{t('Stopped before it saved a film. The cut it came from is under Runs, in its own run.')}</Text>
  {:else}
    <Text color="muted">{t('No saved cut is available for this run.')}</Text>
  {/if}

  <!-- Its job, its choices and an override ticked there are this run's own. -->
  {#key run.run_id}
    {#if cut}<RenderPanel runId={run.run_id} {revisions} current={showing} unsaved={pending} onSave={save} />{/if}
  {/key}

  <section class="flex flex-col gap-3 border-t border-gray-200 pt-6 dark:border-gray-800">
    <Heading size="tiny" tag="h2">{t('Run details')}</Heading>
    {#if run.output_path}<p class="text-sm break-all">{t('Saved to: {output_path}', { output_path: run.output_path })}</p>{/if}
    <p class="text-sm">{t('Immich delivery: {value}', { value: run.delivery_status.replaceAll('_', ' ') })}</p>
    {#if run.phases.length}
      <dl class="grid w-fit grid-cols-[auto_auto] gap-x-6 gap-y-1 text-sm tabular-nums">
        {#each run.phases as phase, index (index)}
          <dt class="capitalize">{phase.name.replaceAll('_', ' ')}</dt><dd>{seconds(phase.seconds)}</dd>
          {#each phase.errors as problem, index (index)}<dd class="col-span-2 text-xs whitespace-pre-wrap text-danger">{problem}</dd>{/each}
        {/each}
      </dl>
    {/if}
    {#if run.child_output}
      <Button href={`/api/v1/runs/${encodeURIComponent(run.run_id)}/child-output`} size="small" variant="outline" leadingIcon={mdiDownload} class="w-fit">{t('Download child output')}</Button>
    {:else if run.source !== 'manual'}
      <Text size="small" color="muted">{t('No child output was retained for this run.')}</Text>
    {/if}
  </section>
</div>
