import {Block, plain, toYaml} from './yaml.ts';
import {composeHostPort} from '../../compose-port.ts';

export type Platform = 'linux' | 'synology' | 'mac' | 'intel-mac' | 'kubernetes';
// A native Mac install: Apple Silicon, or an Intel Mac's reduced install.
export const isNativeMac = (platform: Platform): boolean => platform === 'mac' || platform === 'intel-mac';
export type Tier = 'basic' | 'gpu' | 'full';
export interface Setup {
  platform: Platform;
  tier: Tier;
  immichUrl: string;
  // What a browser opens Immich at, when immichUrl is only reachable from where the app runs.
  immichPublicUrl?: string;
  gpuBox: string;
  readerUrl: string;
  readerModel: string;
  cuda: boolean;
  version: string;
  uiPort?: number;
  namespace?: string;
  inline?: boolean;
  secretKey?: string;
  automation?: boolean;
  triggerToken?: string;
  // Docker Compose only: publish the UI on the LAN. The app login is optional: without one the first start generates a password.
  lanAccess?: boolean;
  authUsername?: string;
  authPassword?: string;
}
export interface Recipe {name: string; language: string; content: string; data?: unknown}

// The builder never asks for the Immich API key: files carry this placeholder and the
// person replaces it in their own editor, so the key never passes through a web form.
export const API_KEY_PLACEHOLDER = 'replace-with-your-immich-api-key';
export const READER_KEY_PLACEHOLDER = 'replace-with-your-reader-api-key';
const readerKey = (setup: Setup): string => (setup.readerUrl ? READER_KEY_PLACEHOLDER : '');
const readerStep = (files: string): string => `# Put your reader's API key in ${files} (replace "${READER_KEY_PLACEHOLDER}") if it needs one; leave it empty for a reader without auth.`;
const keyStep = (files: string): string => `# Put your Immich API key in ${files} (replace "${API_KEY_PLACEHOLDER}"): https://sam-dumont.github.io/immich-memories/docs/run/docker#the-api-key`;

// `data` is the JSON-shaped tree behind the text, so tests can check a rewrite changes layout only.
function yamlFile(name: string, tree: unknown, pin?: string): Recipe {
  const content = toYaml(tree);
  const data = plain(tree);
  return pin === undefined ? {name, language: 'yaml', content, data}
    : {name, language: 'yaml', content: pinVersion(content, pin), data: JSON.parse(pinVersion(JSON.stringify(data), pin))};
}

const repository = 'https://github.com/sam-dumont/immich-memories';
const quote = (value: string): string => `'${value.replace(/'/g, "'\\''")}'`;
const dotenv = (value: string): string => `'${value.replace(/'/g, "\\'")}'`;

function releaseVersion(version: string): string | null {
  return /^v?\d+\.\d+\.\d+(?:-rc\.\d+)?$/.test(version) ? version.replace(/^v/, '') : null;
}

export function assetBase(version: string): string {
  const release = releaseVersion(version);
  return release !== null
    ? `${repository}/releases/download/v${release}`
    : `${repository}/releases/latest/download`;
}

// Mirrors LAYA_MLX_REQUIREMENT in src/immich_memories/laya_checkpoints.py: the laya-mlx range
// re-run against the MLX threshold's calibration captions.
const LAYA_MLX_REQUIREMENT = 'laya-mlx>=0.2,<0.6';

// An Intel Mac gets the extras that resolve there: ONNX Runtime (`editorial`), PyTorch
// (`demucs`) and MLX publish no Intel Mac builds the app can use.
export function nativeInstallCommand(version: string, extras: 'all' | 'all-mac' | 'music,auth'): string {
  const release = releaseVersion(version);
  if (!release) return '';
  const python = release.replace('-rc.', 'rc');
  const spec = `immich-memories[${extras}]==${python}`;
  // if-necessary-or-explicit: allow a prerelease only for this explicitly pinned package
  // (an rc wheel). `allow` would let the whole resolve pick a prerelease anywhere in the
  // dependency tree, e.g. httpx's 1.0 dev line.
  return `uv tool install --python 3.13 --prerelease if-necessary-or-explicit "${spec}"${extras === 'all-mac' ? ` --with "${LAYA_MLX_REQUIREMENT}"` : ''}`;
}

// A cluster service name, a bare container name or the Docker host alias: addresses the app can
// reach but a browser on another machine cannot, so links built from them would not open.
export function looksInternal(url: string): boolean {
  let host: string;
  try { host = new URL(url).hostname; } catch { return false; }
  return host.endsWith('.svc.cluster.local') || host.endsWith('.svc') || host === 'host.docker.internal'
    || (!host.includes('.') && !host.includes(':') && host !== 'localhost');
}

export function validateSetup(setup: Setup): string | null {
  const uiPort = setup.uiPort ?? (isNativeMac(setup.platform) ? 8080 : composeHostPort(setup.version));
  if (['linux', 'synology', 'mac', 'intel-mac'].includes(setup.platform) &&
      (!Number.isInteger(uiPort) || uiPort < 1 || uiPort > 65535)) {
    return 'UI host port must be a whole number from 1 to 65535.';
  }
  if (setup.platform === 'kubernetes' && !/^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$/.test(setup.namespace ?? 'immich-memories')) {
    return 'Namespace must be a lowercase DNS label: letters, digits and dashes, up to 63 characters.';
  }
  if (['linux', 'synology'].includes(setup.platform)) {
    const user = setup.authUsername ?? '';
    const password = setup.authPassword ?? '';
    if (/[\r\n\0]/.test(user + password)) return 'Use one line for each setting.';
    if (user && password.length < 12) return 'Choose a password of at least 12 characters.';
    if (password && !user) return 'Enter a username for the password.';
  }
  if (setup.version === 'development') return 'Choose a published release version for these setup files.';
  if (!releaseVersion(setup.version) && setup.version !== 'latest') return 'Use a release version such as 1.0.0 or 1.0.0-rc.1.';
  if (setup.platform === 'kubernetes' && !releaseVersion(setup.version)) return 'Kubernetes needs a published release version to select its bundle.';
  for (const value of [setup.gpuBox, setup.readerModel, setup.immichUrl, setup.immichPublicUrl ?? '', setup.readerUrl]) {
    if (/[\r\n\0]/.test(value)) return 'Use one line for each setting.';
  }
  for (const [label, value] of [['Immich', setup.immichUrl], ['Immich browser address', setup.immichPublicUrl ?? ''], ['Reader', setup.readerUrl]]) {
    if (!value && label !== 'Immich') continue;
    try {
      const url = new URL(value);
      if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) {
        return `${label} needs an HTTP or HTTPS URL without embedded credentials.`;
      }
    } catch { return `${label} needs a complete URL.`; }
  }
  if (setup.platform === 'intel-mac' && setup.tier !== 'basic') {
    return 'An Intel Mac runs Basic natively. For GPU or Full, use an Apple Silicon Mac or the Docker image with a GPU or reader elsewhere.';
  }
  if (setup.gpuBox && ['mac', 'intel-mac', 'kubernetes'].includes(setup.platform)) return 'Remote GPU box setup is available for Docker Compose.';
  if ((setup.inline || setup.platform === 'kubernetes') && !/^[a-f0-9]{64}$/.test(setup.secretKey || '')) {
    return setup.platform === 'kubernetes'
      ? 'Generate a private settings key before exporting Kubernetes setup files.'
      : 'Generate a private settings key before exporting a single-file stack.';
  }
  if (setup.platform === 'kubernetes' && setup.automation && !/^[a-f0-9]{64}$/.test(setup.triggerToken || '')) {
    return 'Generate a trigger token before exporting the scheduled-film CronJobs.';
  }
  if (setup.gpuBox) {
    const raw = setup.gpuBox;
    const host = raw.includes(':') && !raw.includes('[') && raw.split(':').length > 2 ? `[${raw}]` : raw;
    try {
      const address = new URL(`http://${host}`);
      if (!address.hostname || address.username || address.password || address.pathname !== '/'
          || address.search || address.hash || raw.includes('/')) return 'GPU box needs a hostname or IP address, with an optional port.';
    } catch { return 'GPU box needs a hostname or IP address, with an optional port.'; }
  }
  if (setup.tier === 'full' && ((setup.platform !== 'mac' && !setup.readerUrl) || (setup.readerUrl && !setup.readerModel))) {
    return 'Full needs a reader URL and its served model name.';
  }
  return null;
}

type Mapping = {[key: string]: unknown};
export type Sources = {base: Mapping; gpu: Mapping; full: Mapping; cuda: Mapping; worker?: Mapping};
export interface Result {files: Recipe[]; commands: string; workerCommands?: string; accessCommands?: string; error: string | null}

function merge(base: Mapping, patch: Mapping): Mapping {
  const result = {...base};
  for (const [key, value] of Object.entries(patch)) {
    const previous = result[key];
    result[key] = value && previous && !Array.isArray(value) && !Array.isArray(previous)
      && typeof value === 'object' && typeof previous === 'object'
      ? merge(previous as Mapping, value as Mapping) : value;
  }
  return result;
}

// Resolve only Compose's template variables. Supplied dollars remain literal at launch.
function inlineValues(value: unknown, values: Record<string, string>): unknown {
  if (typeof value === 'string') return value.replace(/(?<!\$)\$\{([A-Z_]+)(?:(:-|:\?)([^}]*))?\}/g,
    (_match, name: string, operator: string, fallback: string) => {
      const supplied = values[name];
      const resolved = supplied || (operator === ':-' ? fallback : '');
      if (!resolved && operator === ':?') throw new Error(`Missing ${name}.`);
      return resolved.replace(/\$/g, '$$$$');
    });
  if (Array.isArray(value)) return value.map(item => inlineValues(item, values));
  if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).map(
    ([key, item]) => [key, inlineValues(item, values)],
  ));
  return value;
}

// The release asset pins its image tag; the generated file must too, or a file saved
// under the wrong .env name silently pulls the version the repository file names.
const pinVersion = (text: string, version: string): string =>
  text.replace(/\$\{IMMICH_MEMORIES_VERSION:-[^}]*\}/g, `\${IMMICH_MEMORIES_VERSION:-${version}}`);

function macRecipe(setup: Setup): Result {
  const full = setup.tier === 'full';
  const intel = setup.platform === 'intel-mac';
  const config: Mapping = {
    immich: {url: setup.immichUrl, ...(setup.immichPublicUrl ? {public_url: setup.immichPublicUrl} : {}), api_key: API_KEY_PLACEHOLDER}, tier: setup.tier,
    advanced: {
      // An empty caption_base_url is rejected by the app; Basic simply leaves the key out.
      ...(setup.tier === 'basic' || intel ? {} : {editorial: {preparation: {caption_base_url: 'http://127.0.0.1:8092/v1'}}}),
      llm: {enabled: full, base_url: setup.readerUrl, api_key: readerKey(setup), model: setup.readerModel || 'gemma-4-E4B-it-Q4_0'},
    },
  };
  const caption = setup.tier === 'basic' || intel ? [] : [
    'brew install lablup/tap/mlxcel',
    'SNAPSHOT=$(uvx --from huggingface-hub hf download mlx-community/SmolVLM2-500M-Video-Instruct-mlx --revision fa57db46815177fbdfd65cc85a2b3416a8332268)',
    'mlxcel serve --model "$SNAPSHOT" --alias smolvlm2-500m-base-public --host 127.0.0.1 --port 8092 > captioner.log 2>&1 &',
  ];
  return {error: null, files: [yamlFile('config.yaml', config)], commands: [
    `brew install uv ffmpeg${full && !setup.readerUrl ? ' llama.cpp' : ''}`,
    'ffmpeg -hide_banner -filters | grep zscale',
    '# No output? HDR conversion needs zscale: brew install ffmpeg-full, then put $(brew --prefix ffmpeg-full)/bin first on your PATH.',
    ...(intel ? ['# Intel Mac: the reduced install. Picture checks, Demucs and local MLX models need Apple Silicon or the Docker image.'] : []),
    nativeInstallCommand(setup.version, intel ? 'music,auth' : 'all-mac'),
    'umask 077',
    'mkdir -p ~/.immich-memories',
    '# Save the generated config.yaml in ~/.immich-memories (after umask 077, so only you can read your API key).',
    keyStep('~/.immich-memories/config.yaml'),
    ...(setup.readerUrl ? [readerStep('~/.immich-memories/config.yaml')] : []),
    'test -f ~/.immich-memories/secret-key || openssl rand -hex 32 > ~/.immich-memories/secret-key',
    'export IMMICH_MEMORIES_SECRET_KEY="$(cat ~/.immich-memories/secret-key)"',
    ...caption,
    `immich-memories config move-to-db tier ${setup.tier === 'basic' || intel ? '' : 'editorial.preparation.caption_base_url '}llm.enabled llm.base_url llm.model llm.api_key`,
    '# move-to-db keeps the full file as config.yaml.bak, API key included. Once the app runs, delete it:',
    '# rm ~/.immich-memories/config.yaml.bak',
    'immich-memories models fetch',
    'immich-memories preflight',
    'immich-memories capabilities',
    `immich-memories ui --host 127.0.0.1 --port ${setup.uiPort ?? 8080}`,
  ].join('\n')};
}

export function buildSetup(setup: Setup, sources: Sources, buildVersion: string): Result {
  const version = releaseVersion(buildVersion);
  if (!version) return {files: [], commands: '', error: 'This docs build has no published release. Use release docs to export setup files.'};
  if (releaseVersion(setup.version) !== version) return {
    files: [], commands: '', error: `These setup files require the docs build version ${version}.`,
  };
  const error = validateSetup(setup);
  if (error) return {files: [], commands: '', error};
  if (isNativeMac(setup.platform)) return macRecipe(setup);
  if (setup.platform === 'kubernetes') {
    const tag = releaseVersion(setup.version)!;
    const ns = setup.namespace ?? 'immich-memories';
    const root = setup.tier === 'basic' ? 'base' : `overlays/tier-${setup.tier}`;
    const secret = {apiVersion: 'v1', kind: 'Secret', metadata: {
      name: 'immich-memories-secrets', namespace: ns,
    }, type: 'Opaque', stringData: {IMMICH_URL: setup.immichUrl, ...(setup.immichPublicUrl ? {IMMICH_MEMORIES_IMMICH__PUBLIC_URL: setup.immichPublicUrl} : {}), IMMICH_API_KEY: API_KEY_PLACEHOLDER, IMMICH_MEMORIES_SECRET_KEY: setup.secretKey!, ...(setup.automation ? {IMMICH_MEMORIES_SERVER__TRIGGER_TOKEN: setup.triggerToken!} : {}), ...(readerKey(setup) ? {IMMICH_MEMORIES_DEPLOYMENT_READER_API_KEY: readerKey(setup)} : {})}};
    const ports = new Set<number>([Number(new URL(setup.immichUrl).port || (setup.immichUrl.startsWith('https:') ? 443 : 80))]);
    if (setup.tier === 'full') ports.add(Number(new URL(setup.readerUrl).port || (setup.readerUrl.startsWith('https:') ? 443 : 80)));
    const egress = {target: {kind: 'NetworkPolicy', name: 'immich-memories'}, patch: new Block(toYaml([{
      op: 'add', path: '/spec/egress/-', value: {ports: [...ports].map(port => ({port, protocol: 'TCP'}))},
    }]))};
    const tierPreset = {target: {kind: 'Deployment', name: 'immich-memories'}, patch: new Block(toYaml({
      apiVersion: 'apps/v1', kind: 'Deployment', metadata: {name: 'immich-memories'},
      // The init container resolves the tier on its own, so it is pinned too.
      spec: {template: {spec: {
        initContainers: [{name: 'fetch-models', env: [{name: 'IMMICH_MEMORIES_DEPLOYMENT_TIER', value: setup.tier}]}],
        containers: [{name: 'immich-memories', env: [
          {name: 'IMMICH_MEMORIES_DEPLOYMENT_TIER', value: setup.tier},
        ]}],
      }}},
    }))};
    const files = [
      yamlFile('deploy/kubernetes/custom/secret.yaml', secret),
      yamlFile('deploy/kubernetes/custom/kustomization.yaml', {
        apiVersion: 'kustomize.config.k8s.io/v1beta1', kind: 'Kustomization', namespace: ns,
        resources: [`../${root}`, 'secret.yaml'], patches: [egress, tierPreset],
      }),
    ];
    if (setup.tier === 'full') files.push(yamlFile('deploy/kubernetes/overlays/tier-full/reader-config.yaml', {
      apiVersion: 'v1', kind: 'ConfigMap', metadata: {name: 'immich-memories-reader'},
      data: {url: setup.readerUrl, model: setup.readerModel},
    }));
    return {files, error: null, commands: [
      `curl -fLO ${quote(`${repository}/releases/download/v${tag}/immich-memories-deploy-${tag}.tar.gz`)}`,
      `tar -xzf ${quote(`immich-memories-deploy-${tag}.tar.gz`)}`,
      'mkdir -p deploy/kubernetes/custom',
      '# Save the generated files at their labelled paths.',
      keyStep('deploy/kubernetes/custom/secret.yaml'),
      ...(setup.readerUrl ? [readerStep('deploy/kubernetes/custom/secret.yaml')] : []),
      '# The Secret holds IMMICH_MEMORIES_SECRET_KEY, which seals the credentials saved in Settings.',
      '# Keep a copy: a restored store needs the same key.',
      ...(setup.tier === 'basic' ? [] : [
        '# GPU tier: the GPU serves inference and captions; the app pod encodes video and animates title text on the CPU.',
        '# For NVENC encoding and CUDA titles in the app pod, add components: [../components/gpu] to deploy/kubernetes/custom/kustomization.yaml.',
        '# That component requests another GPU allocation for the app pod.',
      ]),
      ...(setup.automation ? [
        '# Scheduled films: switch on the two CronJobs in the base. They read the trigger token from secret.yaml.',
        "sed -i.bak 's/^  # - cronjobs.yaml$/  - cronjobs.yaml/' deploy/kubernetes/base/kustomization.yaml && rm deploy/kubernetes/base/kustomization.yaml.bak",
      ] : []),
      '# Before applying: choose local/block storage for immich-memories-cache (SQLite).',
      '# NFS/SMB app-data storage is refused at startup; use PostgreSQL for a network database.',
      '# Storage choices: https://sam-dumont.github.io/immich-memories/docs/run/kubernetes#prerequisites',
      `kubectl kustomize deploy/kubernetes/custom`,
      'kubectl apply -k deploy/kubernetes/custom',
      `kubectl rollout status -n ${ns} deploy/immich-memories`,
      // The app is Ready long before the model services are; a preflight in between warns about GPUs that are only still loading.
      ...(setup.tier === 'basic' ? [] : [
        `kubectl rollout status -n ${ns} deploy/immich-memories-inference`,
        `kubectl rollout status -n ${ns} deploy/immich-memories-captioner`,
      ]),
      `kubectl exec -n ${ns} deploy/immich-memories -- immich-memories models fetch`,
      `kubectl exec -n ${ns} deploy/immich-memories -- immich-memories preflight`,
      `kubectl exec -n ${ns} deploy/immich-memories -- immich-memories capabilities`,
      ...(setup.automation ? [
        '# Try a schedule now:',
        `kubectl create job -n ${ns} --from=cronjob/immich-memories-auto trigger-test`,
        `kubectl wait -n ${ns} --for=condition=complete job/trigger-test --timeout=120s`,
        '# The Job only says the trigger was accepted: follow the film in the app (Runs) or with runs list.',
        '# The first trigger on a fresh library can pick a whole year: about an hour on 4 CPUs.',
        '# The app image has no curl, so follow it from your machine: the attempt id is in the Job log, the bearer is the trigger token.',
        `TOKEN=$(kubectl get secret -n ${ns} immich-memories-secrets -o jsonpath='{.data.IMMICH_MEMORIES_SERVER__TRIGGER_TOKEN}' | base64 -d)`,
        `ATTEMPT=$(kubectl logs -n ${ns} job/trigger-test | sed -n 's/.*"attempt_id":"\\([^"]*\\)".*/\\1/p')`,
        `kubectl port-forward -n ${ns} svc/immich-memories 8081:80 >/dev/null 2>&1 & sleep 3`,
        'curl -s -H "Host: localhost" -H "Authorization: Bearer $TOKEN" "http://localhost:8081/api/trigger/$ATTEMPT"; kill %1',
      ] : []),
      '# Keep this private forwarding command running in this terminal.',
      `kubectl port-forward -n ${ns} svc/immich-memories 8080:80`,
      '# Open http://localhost:8080 in your browser and start your first monthly cut.',
    ].join('\n')};
  }
  const uiPort = setup.uiPort ?? composeHostPort(setup.version);
  let compose = sources.base;
  if (setup.tier !== 'basic' && !setup.gpuBox) compose = merge(compose, sources.gpu);
  if (setup.tier === 'full') compose = merge(compose, sources.full);
  if (setup.cuda && !setup.gpuBox && setup.tier !== 'basic') compose = merge(compose, sources.cuda);
  // The single generated file starts all the services selected by this form.
  const services = compose.services as Mapping;
  compose = {...compose, services: Object.fromEntries(Object.entries(services).map(([key, value]) => {
    const service = {...value as Mapping};
    delete service.profiles;
    // Only when set: even an empty environment value would pin the key against config.yaml and Settings.
    if (key === 'immich-memories' && setup.immichPublicUrl) {
      service.environment = {...service.environment as Mapping, IMMICH_MEMORIES_IMMICH__PUBLIC_URL: setup.immichPublicUrl};
    }
    if (key === 'immich-memories' && Array.isArray(service.ports)) {
      service.ports = service.ports.map(port => typeof port === 'string'
        ? port.replace(/:\d+:8080$/, `:${uiPort}:8080`) : port);
    }
    return [key, service];
  }))};
  const env = [
    `IMMICH_MEMORIES_VERSION=${releaseVersion(setup.version) || 'latest'}`,
    `TIER=${setup.tier}`,
    `IMMICH_URL=${dotenv(setup.immichUrl)}`, `IMMICH_API_KEY=${API_KEY_PLACEHOLDER}`,
    ...(setup.lanAccess ? ['UI_BIND_ADDRESS=0.0.0.0'] : []),
    ...(setup.authUsername ? [
      `IMMICH_MEMORIES_AUTH_USERNAME=${dotenv(setup.authUsername)}`,
      `IMMICH_MEMORIES_AUTH_PASSWORD=${dotenv(setup.authPassword ?? '')}`,
    ] : []),
    ...(setup.gpuBox ? [`GPU_BOX=${dotenv(setup.gpuBox)}`] : []),
    ...(setup.tier === 'full' ? [
      'READER_ENABLED=true', `READER_URL=${dotenv(setup.readerUrl)}`,
      `READER_MODEL=${dotenv(setup.readerModel)}`,
      `READER_API_KEY=${readerKey(setup)}`,
    ] : []),
  ];
  if (setup.inline) {
    const app = compose.services as Mapping;
    const service = app['immich-memories'] as Mapping;
    compose = {...compose, volumes: {...compose.volumes as Mapping, 'immich-memories-output': {}},
      services: {...app, 'immich-memories': {...service, volumes: (service.volumes as string[]).map(
        volume => volume === './output:/app/output' ? 'immich-memories-output:/app/output' : volume,
      )}}};
    compose = inlineValues(compose, {
      IMMICH_MEMORIES_VERSION: releaseVersion(setup.version) || 'latest', TIER: setup.tier,
      IMMICH_URL: setup.immichUrl, IMMICH_API_KEY: API_KEY_PLACEHOLDER, GPU_BOX: setup.gpuBox,
      READER_ENABLED: setup.tier === 'full' ? 'true' : 'false', READER_URL: setup.readerUrl,
      READER_MODEL: setup.readerModel, READER_API_KEY: readerKey(setup),
      IMMICH_MEMORIES_SECRET_KEY: setup.secretKey!,
      UI_BIND_ADDRESS: setup.lanAccess ? '0.0.0.0' : '',
      IMMICH_MEMORIES_AUTH_USERNAME: setup.authUsername ?? '',
      IMMICH_MEMORIES_AUTH_PASSWORD: setup.authPassword ?? '',
    }) as Mapping;
  }
  const workerFiles: Recipe[] = [];
  const workerCommands: string[] = [];
  if (setup.gpuBox && sources.worker) {
    const host = setup.gpuBox.split(':').length > 2 && !setup.gpuBox.startsWith('[') ? `[${setup.gpuBox}]` : setup.gpuBox;
    const port = new URL(`http://${host}`).port || '8092';
    const workerServices = sources.worker.services as Mapping;
    const worker = {...sources.worker, services: {...workerServices, 'gpu-worker': {
      ...workerServices['gpu-worker'] as Mapping,
      ports: [`${'${GPU_WORKER_BIND_ADDRESS:-127.0.0.1}'}:${port}:8092`],
    }}};
    workerFiles.push(yamlFile('gpu-worker/docker-compose.yml', worker, setup.version.replace(/^v/, '')),
      {name: 'gpu-worker/.env', language: 'dotenv', content: [
        `IMMICH_MEMORIES_VERSION=${releaseVersion(setup.version) || 'latest'}`,
        `IMMICH_URL=${dotenv(setup.immichUrl)}`, 'GPU_WORKER_BIND_ADDRESS=0.0.0.0',
      ].join('\n')});
    workerCommands.push('', '# On the NVIDIA GPU box: save gpu-worker files in their own directory.',
      '# Permit this port only from your app host on the private network; model routes are unauthenticated.',
      'cd gpu-worker', `printf 'RENDER_WORKER_TOKEN=%s\\n' "$(openssl rand -hex 32)" >> .env`,
      'docker compose up -d',
      '# Optional render offload: set render.worker_base_url and render.worker_token in app Settings.',
      '# Use this same private worker address and the token in gpu-worker/.env. Offload is not enabled by this recipe.');
  }
  return {error: null, files: [
    yamlFile('docker-compose.yml', compose, setup.version.replace(/^v/, '')),
    ...(!setup.inline ? [{name: '.env', language: 'dotenv', content: env.join('\n')}] : []),
    ...workerFiles,
  ], workerCommands: workerCommands.join('\n'), accessCommands: [
    '# From your computer, when the app runs on a headless host:',
    `ssh -L ${uiPort}:localhost:${uiPort} your-ssh-user@your-host`,
    `# Open http://localhost:${uiPort} in your browser.`,
  ].join('\n'), commands: [
    '# On the app host:',
    'mkdir -p immich-memories/output && cd immich-memories',
    ...(setup.inline ? ['# Save docker-compose.yml here, or paste it into your stack editor.', keyStep('docker-compose.yml'), ...(setup.readerUrl ? [readerStep('docker-compose.yml')] : [])] : [
      '# Save the two generated files here, then create your private settings key.', keyStep('.env'), ...(setup.readerUrl ? [readerStep('.env')] : []),
      `printf 'IMMICH_MEMORIES_SECRET_KEY=%s\\n' "$(openssl rand -hex 32)" >> .env`,
    ]),
    'docker compose up -d',
    'docker compose exec -T immich-memories immich-memories models fetch',
    'docker compose exec -T immich-memories immich-memories preflight',
    'docker compose exec -T immich-memories immich-memories capabilities',
    `# Open http://localhost:${uiPort} in your browser.`,
  ].join('\n')};
}
