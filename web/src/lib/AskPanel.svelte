<script lang="ts">
  import { Badge, Button, Text, type Color } from '@immich/ui';
  import { mdiMovieOpenPlayOutline, mdiTextSearch } from '@mdi/js';
  import { onMount } from 'svelte';
  import { api, post, thumbnail, type AskAvailability, type AskPreview, type JobView } from './api';
  import { docsPage } from './docs';
  import { roughDuration as clockText } from './format';
  import { N_, t, tn } from './i18n.svelte';
  import { followJob } from './job.svelte';
  import JobPanel from './JobPanel.svelte';
  import UnfinishedPeriodNote from './UnfinishedPeriodNote.svelte';

  // The film is the page's ordinary cut of the same sentence: the page starts and follows it.
  // `accounts` is the page's own account picker (#2044): a preview must scope its pool the
  // same way the film it is previewing eventually will.
  // `allowUnfinished` makes this one film although its period is not over (#3185).
  let { onFilm, accounts }: {
    onFilm: (sentence: string, allowUnfinished: boolean) => Promise<string>;
    accounts: string[];
  } = $props();

  // The trace's parts as the CLI prints them, worded for reading.
  const HEADS: Record<string, string> = {
    READING: N_('How it read your words'),
    WHO: N_('Who'),
    WHEN: N_('When'),
    WHERE: N_('Where'),
    WHAT: N_('What'),
    FACTS: N_('What the library measures'),
    POOL: N_('The pool'),
    VERDICT: N_('Verdict'),
    FILM: N_('The film'),
  };
  const VERDICTS: Record<string, { label: string; color: Color }> = {
    possible: { label: N_('Possible'), color: 'success' },
    thin: { label: N_('Thin'), color: 'warning' },
    'not possible': { label: N_('Not possible'), color: 'danger' },
    'needs preparation': { label: N_('Needs preparation'), color: 'warning' },
    // The pool fits, but the period it asks for is not over: no film until it ends (#3185).
    'not yet': { label: N_('Not yet'), color: 'warning' },
  };

  let availability = $state<AskAvailability | null>(null);
  let sentence = $state('');
  let job = $state<JobView | null>(null);
  let preview = $state<AskPreview | null>(null);
  let problem = $state('');
  let stop: (() => void) | null = null;
  // A film refused because its period is not over: offered only for that refusal, never kept.
  let unfinished = $state(false);

  // A preview belongs to the words it read: edited words need a new one before a film.
  const current = $derived(preview !== null && preview.request === sentence.trim());
  // "needs preparation" has no pool yet (#2045): the page still offers to make the film,
  // which prepares the window for real and then answers, rather than hiding the button
  // behind a route that is "none" only because nothing has been read yet.
  // A preview refused only because its period is not over is filmable once the box is ticked.
  const refused = $derived(current ? (preview?.unfinished_period ?? null) : null);
  const filmable = $derived(
    current &&
      preview?.verdict !== 'not possible' &&
      (preview?.verdict === 'needs preparation' || preview?.film.route !== 'none' || (!!refused && unfinished)),
  );

  // The last preview survives a reload, like the page's last cut.
  const LAST_ASK = 'immich-memories:last-ask';
  // Whether the box is open is the browser's own habit, like the last ask: a restored ask never
  // forces it open.
  const ASK_OPEN = 'immich-memories:ask-open';
  const wasOpen = () => { try { return localStorage.getItem(ASK_OPEN) === '1'; } catch { return false; } };
  const rememberOpen = (value: boolean) => { try { localStorage.setItem(ASK_OPEN, value ? '1' : '0'); } catch { /* private window */ } };
  // Read after mount: the page is prerendered, where there is no localStorage to read.
  let open = $state(false);

  const remember = (id: string) => { try { localStorage.setItem(LAST_ASK, id); } catch { /* private window */ } };
  const recalled = () => { try { return localStorage.getItem(LAST_ASK); } catch { return null; } };

  async function show(finished: JobView) {
    if (finished.status !== 'succeeded') return;
    preview = await api<AskPreview>(`/ask/preview/${encodeURIComponent(finished.id)}`).catch(() => null);
    if (preview && !sentence.trim()) sentence = preview.request;
  }

  function follow(started: JobView) {
    job = started;
    preview = null;
    unfinished = false;
    remember(started.id);
    stop?.();
    stop = followJob(started.id, (update) => {
      job = update;
      void show(update);
    });
  }

  onMount(() => {
    open = wasOpen();
    void api<AskAvailability>('/ask').then((found) => (availability = found)).catch(() => (availability = null));
    void api<JobView | null>('/jobs/active').then(async (running) => {
      if (running?.kind === 'ask') return follow(running);
      const last = recalled();
      if (!last) return;
      const earlier = await api<JobView>(`/jobs/${encodeURIComponent(last)}`).catch(() => null);
      if (earlier?.kind !== 'ask') return;
      job = earlier;
      await show(earlier);
    });
    return () => stop?.();
  });

  async function start() {
    problem = '';
    const { status, body } = await post<JobView>('/ask/preview', { sentence: sentence.trim(), accounts });
    if (status === 202) follow(body);
    else if (status === 409 && body.job?.kind === 'ask') follow(body.job);
    else problem = body.detail ?? t('The preview could not start.');
  }

  async function film() {
    if (!preview) return;
    const allowed = !!refused && unfinished;
    // The override covers the film it was ticked for; the next one asks again.
    unfinished = false;
    problem = await onFilm(preview.request, allowed);
  }

  async function cancel() {
    if (job) job = (await post<JobView>(`/jobs/${encodeURIComponent(job.id)}/cancel`, {})).body;
  }
</script>

<details class="rounded-2xl border border-gray-200 p-5 dark:border-gray-800" bind:open ontoggle={(event) => rememberOpen(event.currentTarget.open)}>
  <!-- Saved on the click itself: the toggle event comes a task later, and a reload right
       after the click would otherwise lose it. A click on the badge's link is not a toggle. -->
  <summary class="flex cursor-pointer flex-wrap items-center gap-3"
    onclick={(event) => { if (!(event.target as Element).closest('a')) rememberOpen(!open); }}>
    <h2 id="ask-heading" class="text-base font-semibold">{t('Describe the film in your own words')}</h2>
    <!-- The filled badge picks its own text colour; amber text on white read at 1.9:1. -->
    <a href={docsPage('make/free-text')} target="_blank" rel="noopener noreferrer" class="rounded-full hover:opacity-80">
      <Badge size="small" color="warning">{t('Experimental')}</Badge>
    </a>
  </summary>
  <div class="mt-4 flex flex-col gap-4">

  {#if availability && !availability.available}
    <Text size="small" color="muted">
      {t('A film from a sentence needs the model tier: set advanced.llm.base_url and advanced.llm.model to the reader that answers it (tier: full).')}
    </Text>
  {:else if availability}
    <Text size="small" color="muted">{t('The model reads your words against your prepared library. Preview first: it shows what each part of the sentence became and how many pictures fit, and films nothing.')}</Text>
    {#if job && job.status === 'running'}
      <JobPanel {job} onCancel={cancel} />
    {:else}
      <form class="flex flex-col gap-3" onsubmit={(event) => { event.preventDefault(); void start(); }}>
        <textarea class="min-h-20 rounded-lg border border-gray-300 bg-light px-3 py-2 dark:border-gray-700" bind:value={sentence} maxlength="500"
          aria-label={t('Describe the film you want')} placeholder={t('our cat along the years')}></textarea>
        {#if problem}<p class="text-sm text-danger" role="alert">{problem}</p>{/if}
        {#if job && (job.status === 'failed' || job.status === 'interrupted')}<JobPanel {job} onCancel={cancel} />{/if}
        <div class="flex flex-wrap gap-2">
          <Button type="submit" variant={filmable ? 'outline' : 'filled'} leadingIcon={mdiTextSearch} disabled={!sentence.trim()}>{t('Preview')}</Button>
          {#if filmable && preview}
            <Button type="button" leadingIcon={mdiMovieOpenPlayOutline} onclick={film}>{t('Make the film')}</Button>
          {/if}
        </div>
      </form>
    {/if}

    {#if preview}
      {@const verdict = VERDICTS[preview.verdict] ?? { label: preview.verdict, color: 'secondary' as Color }}
      <div class={['flex flex-col gap-4', !current && 'opacity-60']} aria-label={t('Preview')}>
        <div class="flex flex-col gap-2 rounded-xl bg-gray-100 p-4 dark:bg-gray-900">
          <div class="flex flex-wrap items-center gap-3">
            <Badge color={verdict.color}>{t(verdict.label)}</Badge>
            {#if preview.verdict !== 'needs preparation'}
              <span class="text-sm tabular-nums">{t('{pictures}: {photos}, {videos}', {
                pictures: tn('{n} picture', '{n} pictures', preview.pool.pictures),
                photos: tn('{n} photo', '{n} photos', preview.pool.photos),
                videos: tn('{n} video', '{n} videos', preview.pool.videos),
              })}</span>
            {/if}
          </div>
          {#if preview.verdict !== 'needs preparation'}<p class="text-sm">{preview.why}</p>{/if}
          {#if preview.preparation}
            <p class="text-sm font-medium" role="alert">
              {tn("{n} picture in this period isn't prepared yet; preparing it first takes about {amount}", "{n} pictures in this period aren't prepared yet; preparing them first takes about {amount}", preview.preparation.pictures, { amount: clockText(preview.preparation.estimated_seconds) })}
              {t('Making the film prepares them first.')}
            </p>
          {/if}
          {#if preview.verdict === 'not possible'}
            <p class="text-sm font-medium">{t('No film: the library cannot show this. Try other words, or read below what each part of the sentence found.')}</p>
          {:else if preview.verdict === 'thin'}
            <p class="text-sm">{t('Fewer than 12 pictures fit: the film will be short.')}</p>
          {/if}
          {#if preview.film.route !== 'none'}<p class="text-sm text-gray-600 dark:text-gray-400">{preview.film.line}</p>{/if}
          {#if !current}<p class="text-sm text-gray-600 dark:text-gray-400">{t('The words changed since this preview: preview again before making the film.')}</p>{/if}
        </div>
        {#if refused}<UnfinishedPeriodNote period={refused} bind:allowed={unfinished} />{/if}

        {#if preview.rules}
          {@const rules = preview.rules}
          <section class="flex flex-col gap-3 text-sm" aria-labelledby="ask-rules-heading">
            <h3 id="ask-rules-heading" class="font-semibold">{t("What the editor's rules would drop")}</h3>
            <!-- An unprepared picture has nothing for the rules to read: it is not counted as passing. -->
            {#if rules.unread}
              <p class="tabular-nums">{t('{passed} of {checked} prepared pictures pass the rules checked before cutting; {unread} are not prepared yet.', { passed: rules.passed, checked: rules.checked, unread: rules.unread })}</p>
            {:else}
              <p class="tabular-nums">{t('{passed} of {checked} pictures pass the rules checked before cutting.', { passed: rules.passed, checked: rules.checked })}</p>
            {/if}
            {#if rules.drops.length}
              <ul class="flex flex-col gap-3">
                {#each rules.drops as drop (drop.rule)}
                  <li class="flex flex-col gap-2">
                    <div class="flex flex-wrap items-center gap-2">
                      <span class="font-medium">{drop.rule}</span>
                      <Badge size="small" color="secondary">{drop.count}</Badge>
                    </div>
                    <p class="break-words text-gray-700 dark:text-gray-300">{drop.why}</p>
                    <ul class="flex flex-wrap gap-2" aria-label={t('Some of its pictures')}>
                      {#each drop.examples as asset (asset)}
                        <li class="shrink-0"><img src={thumbnail(asset)} alt="" loading="lazy" class="h-16 w-16 rounded-lg object-cover" /></li>
                      {/each}
                    </ul>
                  </li>
                {/each}
              </ul>
            {:else}
              <p>{t('No rule the preview can check would drop a picture.')}</p>
            {/if}
            <dl class="flex flex-col gap-2">
              {#each [{ head: t('Decided while cutting'), notes: rules.at_cut }, { head: t('Not applied to a film you asked for'), notes: rules.lifted }] as group (group.head)}
                {#if group.notes.length}
                  <div class="grid gap-1 sm:grid-cols-[10rem_1fr] sm:gap-4">
                    <dt class="font-semibold">{group.head}</dt>
                    <dd class="flex min-w-0 flex-col gap-1">
                      {#each group.notes as note (note.rule)}
                        <p class="break-words text-gray-700 dark:text-gray-300"><span class="font-medium">{note.rule}</span>: {note.why}</p>
                      {/each}
                    </dd>
                  </div>
                {/if}
              {/each}
            </dl>
          </section>
        {/if}

        <dl class="flex flex-col gap-3 text-sm" aria-label={t('How the sentence was read')}>
          <!-- The rules have their own section above, with thumbnails in place of hashed ids. -->
          {#each preview.blocks.filter((block) => block.head !== 'RULES') as block (block.head)}
            <div class="grid gap-1 sm:grid-cols-[10rem_1fr] sm:gap-4">
              <dt class="font-semibold">{HEADS[block.head] ? t(HEADS[block.head]) : block.head}</dt>
              <dd class="flex min-w-0 flex-col gap-1">
                {#each block.lines as line, index (index)}
                  {#if block.head === 'POOL' && index === 0}
                    <ol class="flex flex-wrap items-center gap-1" aria-label={t('Pictures left after each step')}>
                      {#each line.split(' -> ') as step, n (n)}
                        <li class="flex items-center gap-1">
                          {#if n}<span aria-hidden="true" class="text-gray-500">→</span>{/if}
                          <span class="rounded-full border border-gray-300 px-2 py-0.5 text-xs tabular-nums dark:border-gray-700">{step}</span>
                        </li>
                      {/each}
                    </ol>
                  {:else}
                    <p class="break-words text-gray-700 dark:text-gray-300">{line}</p>
                  {/if}
                {/each}
              </dd>
            </div>
          {/each}
        </dl>
      </div>
    {/if}
  {/if}
  </div>
</details>
