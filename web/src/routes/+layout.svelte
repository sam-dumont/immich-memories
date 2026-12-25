<script lang="ts">
  import '../app.css';
  import { page } from '$app/state';
  import { afterNavigate, beforeNavigate } from '$app/navigation';
  import { navigating, startTracing } from '#lib/tracing.ts';
  import { AppShell, AppShellHeader, AppShellSidebar, NavbarItem, ThemeSwitcher, TooltipProvider } from '@immich/ui';
  import { mdiAccountMultipleOutline, mdiCogOutline, mdiHistory, mdiLightbulbOutline, mdiMovieOpenStarOutline } from '@mdi/js';
  import { chooseLanguage, chosenLanguage, languages, t } from '#lib/i18n.svelte.ts';
  import { demoMode } from '#lib/demo-mode.svelte.ts';
  import UpdateBanner from '#lib/UpdateBanner.svelte';
  import SurveyBanner from '#lib/SurveyBanner.svelte';
  import { mdiEyeOffOutline, mdiEyeOutline, mdiLogout } from '@mdi/js';

  let { children, data } = $props();

  // Loads the tracer only when the server exports traces; otherwise this is one small request.
  // Not on the login page: the endpoint answers a signed-out browser with a 401, and a page
  // nobody has signed in to has nothing to trace yet. Asked once, when a signed-in page shows.
  let tracing = false;
  $effect(() => {
    if (bare || tracing) return;
    tracing = true;
    void startTracing();
  });
  let navigated: (() => void) | undefined;
  beforeNavigate(({ from, to }) => (navigated = navigating(from?.route.id ?? null, to?.route.id ?? null)));
  afterNavigate(() => {
    navigated?.();
    navigated = undefined;
  });
  const bare = $derived(page.url.pathname.startsWith('/app/login'));

  // WHY an effect: a class directive on <svelte:body> is not applied in Svelte 5.
  $effect(() => {
    // `server.enable_demo_mode` offers the switch; without it nothing is ever blurred.
    document.body.classList.toggle('demo-mode', !!data.session?.demo_mode_offered && demoMode.on);
  });

  // Pages not yet moved to this client open the server pages; each slice of #1395 moves one.
  const navigation = $derived([
    { title: t('Memory'), href: '/app/create', icon: mdiMovieOpenStarOutline },
    { title: t('Suggestions'), href: '/app/suggestions', icon: mdiLightbulbOutline },
    { title: t('Runs'), href: '/app/runs', icon: mdiHistory },
    { title: t('People'), href: '/app/settings/people', icon: mdiAccountMultipleOutline },
    { title: t('Settings'), href: '/app/settings', icon: mdiCogOutline },
  ]);
  // People lives under /settings, so Settings must not light up with it.
  const isActive = (href: string) =>
    page.url.pathname.startsWith(href) && !(href === '/app/settings' && page.url.pathname.startsWith('/app/settings/people'));
</script>

<TooltipProvider>
{#if bare}
  <main class="mx-auto w-full max-w-7xl px-4 py-6">{@render children()}</main>
{:else}
<AppShell>
  <AppShellHeader>
    <header class="flex h-16 w-full items-center justify-between gap-2 px-4">
      <!-- A phone keeps the icon: the wordmark, the language and the theme toggle do not fit 390 px. -->
      <a href="/" class="flex shrink-0 items-center gap-2 text-lg font-semibold text-primary" aria-label="Immich Memories">
        <svg viewBox="0 0 24 24" class="size-7 fill-current" aria-hidden="true"><path d={mdiMovieOpenStarOutline} /></svg>
        <span class="max-sm:hidden">Immich Memories</span>
      </a>
      <div class="flex min-w-0 items-center gap-2">
        <!-- The Flash weights licence asks for this text, linked, on the screen where users create or play music. -->
        <a href="https://acemusic.ai" target="_blank" rel="noopener noreferrer" data-testid="ace-music-credit"
          class="shrink-0 text-sm text-gray-600 underline-offset-2 hover:text-primary hover:underline dark:text-gray-400">ACE Music</a>
        <select class="min-w-0 max-w-40 rounded-lg border border-gray-300 bg-light px-2 py-1 text-sm sm:max-w-none dark:border-gray-700" aria-label={t('Interface language')}
          value={chosenLanguage()} onchange={(event) => chooseLanguage(event.currentTarget.value)}>
          <option value="auto">{t('Automatic (browser)')}</option>
          {#each languages() as language (language.code)}<option value={language.code}>{language.name}</option>{/each}
        </select>
{#if data.session?.demo_mode_offered}
        <button type="button" class="rounded-full p-2 text-primary hover:bg-primary/10" aria-pressed={demoMode.on} aria-label={t('Demo mode')}
          title={t('Demo mode')} onclick={() => demoMode.toggle()}>
          <svg viewBox="0 0 24 24" class="size-5 fill-current" aria-hidden="true"><path d={demoMode.on ? mdiEyeOffOutline : mdiEyeOutline} /></svg>
        </button>
        {/if}
        <div class="shrink-0"><ThemeSwitcher /></div>
        {#if data.session?.auth_enabled && data.session?.signed_in}
          {#if data.session.username}<span class="max-w-40 truncate text-sm font-medium max-sm:hidden" title={data.session.username}>{data.session.username}</span>{/if}
          <form method="POST" action="/logout" class="shrink-0">
            <!-- A phone shows the icon: the longest translation of "Sign out" wrapped and squeezed the theme switch. -->
            <button type="submit" aria-label={t('Sign out')} title={t('Sign out')}
              class="flex items-center rounded-lg p-2 text-sm whitespace-nowrap text-gray-600 hover:text-primary sm:px-2 sm:py-1 dark:text-gray-400">
              <svg viewBox="0 0 24 24" class="size-5 fill-current sm:hidden" aria-hidden="true"><path d={mdiLogout} /></svg>
              <span class="max-sm:hidden">{t('Sign out')}</span>
            </button>
          </form>
        {/if}
      </div>
    </header>
  </AppShellHeader>
  <!-- Below md the shell draws its sidebar as an overlay, open by default: on a phone it covered
       the page and took every click. Phones navigate from the bar at the bottom instead. -->
  <AppShellSidebar class="max-md:hidden">
    <nav class="flex w-64 flex-col gap-1 p-3" aria-label={t('Main navigation')}>
      {#each navigation as item (item.href)}
        <NavbarItem {...item} active={isActive(item.href)} />
      {/each}
    </nav>
  </AppShellSidebar>
  <main class="mx-auto w-full max-w-7xl px-4 pt-6 pb-24 md:px-8 md:pb-6">
    <UpdateBanner />
    {#if page.url.pathname.startsWith('/app/create')}<SurveyBanner />{/if}
    {@render children()}
  </main>
</AppShell>

<nav class="fixed inset-x-0 bottom-0 z-10 flex justify-around border-t border-gray-200 bg-light/95 dark:border-gray-800 py-1 backdrop-blur md:hidden" aria-label={t('Main navigation')}>
  {#each navigation as item (item.href)}
    <a href={item.href} class={['flex min-w-0 flex-1 flex-col items-center gap-0.5 rounded-lg py-1 text-[11px]', isActive(item.href) ? 'text-primary' : 'text-gray-600 dark:text-gray-400']}>
      <svg viewBox="0 0 24 24" class="size-6 fill-current" aria-hidden="true"><path d={item.icon} /></svg>
      <span class="w-full truncate text-center">{item.title}</span>
    </a>
  {/each}
</nav>
{/if}
{#if data.version}
  <div class="px-4 pt-2 pb-20 text-center text-xs text-gray-500 md:pb-3" data-testid="build-version">Immich Memories {data.version}</div>
{/if}
</TooltipProvider>
