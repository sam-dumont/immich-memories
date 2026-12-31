# Immich Memories survey

A tiny anonymous survey service: one static page, one challenge endpoint, one submit endpoint,
Postgres behind it. Own uv project, not part of the main package.

## Run locally

```bash
docker compose -f survey/docker-compose.yml up -d --wait     # postgres:17 on 127.0.0.1:55432
export SURVEY_DATABASE_URL=postgresql://survey:survey-local-dev@127.0.0.1:55432/survey
export SURVEY_ALTCHA_HMAC_KEY=$(openssl rand -hex 32)   # shorter or placeholder keys are refused
cd survey && SURVEY_PORT=8787 uv run python -m app.serve
```

Open `http://localhost:8787/` (the README version) or
`http://localhost:8787/?src=app&v=1.1.2&ui=gui` (what the app links to: version and interface
come pre-filled and read-only).

Tests: `uv run --project survey pytest survey/tests`. Set `SURVEY_TEST_DATABASE_URL` (a throwaway
database on the same server, never the real one: the tests truncate and drop its tables, and the
role tests create and drop a role, so the user needs CREATEROLE) to run the
Postgres-backed tests too; without it they are skipped.


## Reading the results

Two ways, one report: a private page to open in a browser, or two commands. Both put the words
first, newest first, then the charts. Under 20 answers (or in a group that small) the report shows
"2 of 3", not a percentage.

### The private page

`python -m app.results` (same image, a deployment of its own) reads the answers at each visit and
returns the report. It stores nothing, caches nothing (`no-store`) and writes no access log. It is a
separate process on purpose: the public form never loads this code, and its database role can't
read an answer.

**It has no login of its own.** Put a login proxy in front that lets in the operator only:

- The proxy sets `SURVEY_RESULTS_LOGIN_HEADER` (default `X-Forwarded-User`) to who logged in, and
  removes any copy a client sends. Without that header the page answers 403 and reads nothing, so
  a route that lost its login shows no answers.
- A network policy lets only the proxy reach the page, and lets the page reach only the database
  (and DNS).
- Turn off the proxy's access log for the route if you want no trace of your own visits either.

| Variable | Meaning |
|---|---|
| `SURVEY_RESULTS_DATABASE_URL` | DSN of the results role (required). The form's `SURVEY_DATABASE_URL` is ignored here |
| `SURVEY_RESULTS_LOGIN_HEADER` | the header the login proxy sets. Empty turns the check off, accepted only when `SURVEY_HOST` is a loopback address |
| `SURVEY_HOST`, `SURVEY_PORT`, `SURVEY_DAILY_CAP` | as for the form; the cap flags days that are likely bot-filled |

To look at it on your own machine, with the local database of "Run locally":

```bash
cd survey && SURVEY_RESULTS_DATABASE_URL=$SURVEY_DATABASE_URL SURVEY_RESULTS_LOGIN_HEADER= \
  SURVEY_PORT=8788 uv run python -m app.results
```

### The two commands

Two commands: export the rows to CSV, then build one self-contained HTML page (no network, no
JavaScript, light and dark, prints fine). If the database runs in Kubernetes, forward its port first
and point the DSN at the local end (names below are placeholders):

```bash
kubectl -n <namespace> port-forward svc/<postgres-service> 55432:5432 &
export SURVEY_DATABASE_URL=postgresql://<user>:<password>@127.0.0.1:55432/survey

uv run --project survey python survey/scripts/export_csv.py > responses.csv
uv run --project survey python survey/scripts/report.py responses.csv -o survey-report.html
```

`report.py` also reads stdin, and `--source app|readme|all` (default `all`) builds the report for
one source only. A day whose row count reached the service's cap is flagged as likely bot-filled
(`--daily-cap N`, default 2000; `--exclude-capped-days` drops those days). The free text comes from strangers: the report escapes every value, but treat the
HTML file as untrusted-content-in, not as something to publish. Respondents are self-selected and
cannot be de-duplicated; README replies are less trustworthy and small numbers are noise.

## Environment

| Variable | Meaning |
|---|---|
| `SURVEY_DATABASE_URL` | Postgres DSN (required). In production, the least-privilege runtime role (see "Database roles") |
| `SURVEY_MIGRATE_DATABASE_URL` | optional DSN with schema rights, used for migrations (by `python -m app.migrate`, or at start when `SURVEY_MIGRATE_ON_START` is on). Defaults to `SURVEY_DATABASE_URL` |
| `SURVEY_MIGRATE_ON_START` | `0` to skip migrations at start because a separate job runs them (default `1`) |
| `SURVEY_RUNTIME_ROLE` | read by `python -m app.migrate` only: the role to leave with the runtime privileges |
| `SURVEY_RESULTS_ROLE` | read by `python -m app.migrate` only: the role of the private results page, left with SELECT on the answers and nothing else |
| `SURVEY_ALTCHA_HMAC_KEY` | secret that signs ALTCHA challenges (required). Generate it with `openssl rand -hex 32`; anything else may be refused: it must be hex or base64 text carrying at least 32 random bytes, with no repeating block, no long run like `abcdef` or `76543210` and no placeholder word. The service refuses to start on a weaker one |
| `SURVEY_DAILY_CAP` | most rows stored per UTC day, all clients together (default 2000), 1 to 10,000,000; beyond it the API answers 429 and stores nothing |
| `SURVEY_DAILY_PER_BLOCK` | most rows stored per UTC day from one IPv6 /48 or one IPv4 /24 (default 5), 1 to 100,000, counted in memory only |
| `SURVEY_DAILY_PER_V6_32` | the same for one IPv6 /32, a whole ISP allocation (default ten times `SURVEY_DAILY_PER_BLOCK`, so 50), 1 to 1,000,000 |
| `SURVEY_POW_SLOTS` | proof-of-work checks running at once (default: the CPU count, at most 2), 1 to 64 |
| `SURVEY_LIMIT_CONCURRENCY` | requests in flight before uvicorn answers 503 at once (default 200), 1 to 100,000 |
| `SURVEY_TIMEOUT_KEEP_ALIVE` | seconds an idle keep-alive connection stays open (default 5), 1 to 3,600 |
| `SURVEY_FORWARDED_ALLOW_IPS` | proxies whose `X-Forwarded-For` uvicorn may believe, comma separated addresses or networks. Unset (the default) means proxy headers are ignored. `*` and any network wider than /8 (IPv4) or /32 (IPv6) are refused at start |
| `SURVEY_METRICS_PORT` | port of the metrics server, bound to `SURVEY_HOST` (default 9100), 1 to 65,535 and not `SURVEY_PORT`. See "Metrics" |
| `SURVEY_HOST`, `SURVEY_PORT` | bind address and port (default `127.0.0.1:8000`; the image binds `0.0.0.0`; the port is 1 to 65,535) |

A number outside its range, or not a number, stops the service at start with exit status 2 and one
line that names the variable and the allowed range, never the value.

## Privacy

Not stored: IP, User-Agent, headers, email, name, time of day, cookies (none are set). The row
holds the submission **day** only. Not logged by the app: access logs are off and application logs
never carry request data. The page says the same facts, in the same order:

- The visitor's address reaches the server to answer the request. The app never stores or logs it.
- In memory only, it keeps a salted hash of your address (IPv4) or /64 (IPv6) and of its wider
  network blocks, for 10 to 15 minutes after your last request (the rate limiter: the blocks are
  the IPv4 /24 and the IPv6 /56, /48 and /32, and an entry idle for 10 minutes is dropped by the
  next five-minute sweep), and
  a salted hash of your network block with a count of submissions until midnight UTC (the daily
  quota, which counts a stored answer against its IPv4 /24, IPv6 /48 and /32). Both are cleared
  by the same five-minute timer that prunes spent challenges, so they are gone shortly after
  those times even with no traffic.
- Someone with access to the server's memory could recover addresses from these hashes while they
  exist. The salt is random per process but lives in the same process memory, and an IPv4 address
  can be tried in full in minutes, so it protects nothing against a memory dump; it only keeps the
  hashes from being matched across restarts or to anything on disk.
- The service counts refusals by reason (see "Metrics"): a handful of numbers, no addresses, no
  hashes, no times and nothing a client wrote.
- A record that the anti-bot check was used is kept for up to about 90 minutes (see below), so it
  cannot be reused. It is not linked to the answers.
- **The reverse proxy in front may record errors with addresses.** The app cannot control that;
  see "Deploy" for how to keep the proxy's error log from naming clients.

The page loads nothing from other hosts: the ALTCHA widget (MIT) is vendored in `static/`. It sends
only what the recap screen shows, plus the proof-of-work token.

Stored per response: day, source (`app` or `readme`), version, interface, uses other interface,
scheduler answer, ticked feature slugs, the rough setup buckets (install tier, generated music,
CPU cores, type of acceleration, RAM, how it runs), four free-text answers (2000 chars each).
The acceleration is one of `apple`, `nvidia`, `intel`, `amd`, `other`, `none` or `unknown`: a
vendor family, never a model or a memory size. It lives in the `gpu` column, which held yes/no
before; old rows keep their value and the report labels them "yes (type not asked)" and "none".

Spent challenges are kept apart, in `used_challenges`: the sha256 of the challenge signature and the
challenge's expiry rounded up to the next whole hour (the real expiry, issue moment plus 20
minutes, is signed inside the challenge and is what a proof is checked against). A row lives from
the submission until that hour plus two minutes of grace, and expired rows are deleted every five
minutes, so one is kept for at most about 90 minutes. The app links nothing to an answer.

What the app does not hide, said plainly: the app itself stores only the day. But someone with
access to the database (the operator, a backup, the write-ahead log) can see in what order rows were
written and roughly when, because Postgres numbers every row version with its transaction, and a
spent challenge is written in the transaction just before its answer. Treat database and backup
access as access to that. The aim is that no answer carries an address, a header or a time of day,
not that the operator cannot learn the arrival order.

## Security

The code is public, so the attacker has read it and can send any HTTP from many addresses. Nothing
below depends on the browser.

- **Proof of work** (ALTCHA, PBKDF2), verified server-side. The cost is tuned so the client does
  the work and the server almost none: 3,125 iterations and a 3-hex-digit prefix (about 4,096
  attempts) is the same 12.8 million iterations for the client as 50,000 and 2 digits, but a bad
  proof costs the server 0.2 ms instead of 3.1 ms. The cheap checks (size, JSON, challenge
  signature and expiry) run first; the challenge is then marked spent in Postgres, before the body
  is checked against the schema and whether or not the proof turns out right, so a signed
  challenge buys one look at a body and at most one derivation, and stays spent across restarts.
  A body that fails the schema (422) burns its challenge too; the page fetches a fresh one before
  any retry. The derivation runs in a worker thread behind a small semaphore; when all
  slots stay busy the API answers 503 instead of queueing.
- **Rate limits** per client, in memory, bounded: IPv4 per address, IPv6 per /64, IPv4-mapped IPv6
  as IPv4. Every request is also counted against wider blocks, each with a larger bucket of its own:
  IPv6 per /56, per /48 and per /32 (one free tunnel is 65,536 /64s, an ISP allocation 65,536
  /48s) and IPv4 per /24. `POST /api/responses` is charged twice. Before its body is read, the
  client's own bucket and the blocks' **attempt** buckets, eight times the valid-challenge ones
  (IPv4 /24: burst 320, 128 a minute; IPv6 /56: 160 and 64; /48: 320 and 128; /32: 1,280 and 512,
  at the defaults), so one block cannot make the server parse junk without limit. Only a request
  whose proof of work has checked out is charged to the valid-challenge buckets (IPv4 /24:
  burst 40, 16 a minute).
  A signed challenge is free (`GET /api/challenge` hands them out), so junk with one and a fake
  solution is charged to the attempt buckets only and cannot spend the valid-challenge ones: it
  cannot lock a shared network out of them. The trade-off is the attempt bucket: one address is
  held to 5 junk posts and then 2 a minute by its own bucket, so a /24 needs about 64 attacking
  addresses posting at their limit, or 320 posts at once, before its neighbours see "resting" on
  POST. A neighbour with a valid proof still gets through after 30 addresses of the same /24
  have each sent a fresh signed challenge with a fake solution (a test covers this). An address
  that does not parse (a proxy passing on junk) is one shared "unknown" client everywhere. The tables hold at
  most 50,000 clients and 10,000 blocks each; a full table evicts the least recently used entry and
  never refuses a visitor. Keys are salted hashes, in memory, never logged or written.
- **Daily quota per block**: at most `SURVEY_DAILY_PER_BLOCK` (default 5) stored rows per UTC day
  from one IPv6 /48 or IPv4 /24, and `SURVEY_DAILY_PER_V6_32` (default 50) from one IPv6 /32,
  counted in memory and reset at midnight, never persisted. Over it the API answers 429 "resting"
  and stores nothing.
- **Daily cap**: `SURVEY_DAILY_CAP` stored rows per UTC day (default 2000), counted in the database
  in the same transaction as the insert. This bounds disk use whatever else fails: an answer is at
  most about 16 KB (the body limit), so a full day is at most about 32 MB. Once the database has
  said a day is full, the app remembers it in memory and answers 429 right after the cheap checks
  for the rest of that UTC day, without spending a challenge, a proof or a query.
- **Cheap refusals first**: a cross-site, wrong-content-type or wrong-method request is refused
  before any limiter, so it cannot spend a visitor's bucket. A request body that takes more than
  10 seconds to arrive is cut off with 408.
- **Database roles**: the service should not run as the database owner. `python -m app.migrate`
  (run as a Job with the owner's DSN in `SURVEY_MIGRATE_DATABASE_URL`, and `SURVEY_RUNTIME_ROLE`
  naming the runtime role) creates the tables and leaves that role with only: CONNECT on the
  database (granted to the role itself: some hosts, CloudNativePG among them, don't let `PUBLIC`
  connect), INSERT on
  `survey_responses` plus SELECT of its `day` column (the daily cap counts today's rows), INSERT on
  `used_challenges`, and EXECUTE on `prune_used_challenges()`, a `SECURITY DEFINER` function that
  deletes only challenges that expired more than two minutes ago. It cannot read an answer back,
  change or delete one, read a challenge hash, delete a live spent challenge (that would let a
  proof be replayed), create or drop anything. ("Create" holds on PostgreSQL 15 or later, where
  `CREATE` on the `public` schema is no longer granted to everyone; on an older server, or an
  upgraded database that kept the old default, run `REVOKE CREATE ON SCHEMA public FROM PUBLIC` as
  the schema's owner. The migration does not do it for you.) The migration also revokes `TEMPORARY` on the
  database from `PUBLIC`; that needs the database owner, which is who runs it. Run the service itself with `SURVEY_MIGRATE_ON_START=0`. Migrations hold an advisory
  lock, so two processes starting on an empty database take turns.
- **The results role** (`SURVEY_RESULTS_ROLE`, optional) is a third one, for the private results
  page only: CONNECT, and SELECT on the exported columns of `survey_responses`. The grant is per
  column, so it can't read Postgres's system columns either, whose transaction numbers tell the
  order answers arrived in. The page's session is read-only on top of that.
- **Spent challenges stay bounded**: one is stored only for a submission that passed the client's own
  and the attempt limiters (eight times the valid-challenge ones), so the table cannot grow faster
  than they allow, and expired rows are deleted every five minutes.
- **Logs**: unhandled errors, even inside uvicorn, log the exception type and nothing else: no
  traceback, no request line, no address, and the database driver's messages (host, port, user)
  are reduced to the exception type too. A client that hangs up mid-request leaves no trace.
  uvicorn's per-request warnings (invalid request, concurrency limit, upgrade requests) are
  dropped, so a flood of them cannot flood the log; its start and stop lines and its errors stay.
- **Client address**: the app reads only the TCP peer. It never parses `X-Forwarded-For`; uvicorn
  does, and only for the proxies listed in `SURVEY_FORWARDED_ALLOW_IPS` (`*` and any network wider than /8 or /32 are refused
  at start). That is only as good as the proxy: see "Deploy".
- **Requests**: `POST /api/responses` needs `Content-Type: application/json` (415 otherwise) and
  is refused with 403 when `Sec-Fetch-Site` or `Origin` says it came from another site. Bodies
  over 16 KB are refused before parsing, and request headers over 16 KB are answered 431 (uvicorn
  measures its own header limit only for a block that arrives in pieces, so the app holds the bound). Control characters are rejected, bidi and zero-width
  format characters are stripped from free text.
- **Responses**: CSP, `nosniff`, `no-referrer`, frame denial, COOP and CORP `same-origin`, a
  deny-all `Permissions-Policy` and HSTS on every response, errors and static files included.
  Unexpected errors answer a plain 500 and log only the exception type.
- **Export**: `export_csv.py` prefixes any cell that starts like a spreadsheet formula with `'`;
  `report.py` shows it without. The report page carries its own CSP.

What these do not stop, said plainly:

- The hidden `website` field and the 8 s minimum fill time only stop naive bots. Anyone who reads
  the code skips both.
- The proof of work is a speed bump, not a wall. A scripted solver does about 24 proofs a second
  on a fast laptop. The real protection is the per-/64 rate limit and the daily cap.
- The daily cap works both ways: a patient bot spread across many networks (each /48 and /24 gets
  its 5 rows a day, each /32 its 50) can still fill a day's 2000 rows with junk. At 5 per block
  that takes about 400 different /24 or /48 blocks (and at least 40 /32s) in one day; then real
  answers get "resting" until the next UTC day. The cap protects cost, not data quality.
  `report.py` flags a day whose row count reached the cap (`--daily-cap`, default 2000) as likely
  bot-filled;
  `--exclude-capped-days` leaves such days out.
- A visitor who shares a network with someone replaying one valid challenge (the bucket for the
  wider block is charged per proven submission) can still be rate limited for a minute or two, and
  the challenge endpoint's block buckets are charged per request. Both are bounded by their
  per-minute refill; neither stores anything.
- **Every field is self-reported.** Source, version, interface and setup answers come from the
  client and nobody can check them; a reply that says it came from the app is not more trustworthy
  than one that says it came from the README. Read the results as opinions from self-selected
  strangers.

## Metrics

A second, tiny server answers `GET /metrics` in the Prometheus text format on `SURVEY_METRICS_PORT`
(default 9100), bound to `SURVEY_HOST`. It is on by default, on its own port: the public app on
`SURVEY_PORT` answers 404 to `/metrics`. Everything else on the metrics port is 404 too; it reads
at most 8 KB per request, keeps at most 8 connections, closes each after one answer and logs
nothing. **It must never be routed publicly**: keep it out of the Service and the Ingress and let
a NetworkPolicy admit the monitoring namespace only (the example manifest does).

Counters only, and no label ever holds anything a client wrote: `reason` and `scope` come from
fixed lists in the code, so there is no address, hash, path, user agent, origin, version, answer
or timestamp in any series. Every series exists from the start at zero.

| Series | Meaning |
|---|---|
| `survey_challenges_issued_total` | anti-bot challenges handed out |
| `survey_answers_stored_total` | answers stored |
| `survey_refusals_total{reason="..."}` | one count per refusal, by reason (below) |
| `survey_refusals_total{reason="rate_limited",scope="..."}` | rate limits, by which bucket was empty |

Reasons, in the order a submission meets them:

- `bad_origin`: `Sec-Fetch-Site` or `Origin` says another site made the request (403)
- `bad_content_type`: a submission that is not `application/json` (415)
- `header_too_large`: request headers over 16 KB (431)
- `rate_limited`: a token bucket was empty (429). `scope` says which: `client` (the client's own
  bucket, on challenges and submissions), `attempt_block` (a wider block's generous pre-body
  bucket) or `block` (a wider block's bucket, charged per challenge and per proven submission)
- `too_large`: body over 16 KB (413)
- `slow_body`: the body took over 10 seconds (408)
- `cut_off`: the client hung up mid-body
- `bad_json`: the body is not a JSON object (422)
- `bad_challenge`: no challenge this service signed, or an expired one (400)
- `block_quota`: the network block had its daily share of stored rows (429)
- `daily_cap`: the day's rows are all stored (429)
- `store_failed`: the database failed while spending a challenge or inserting (503)
- `replayed`: the challenge was already spent (400)
- `invalid_answer`: the body fails the schema (422)
- `honeypot`: the hidden field was filled; answered `ok`, nothing stored
- `busy`: every proof-check slot stayed busy (503)
- `bad_proof`: the proof of work does not check out (400)
- `too_fast`: filled in faster than a person; answered `ok`, nothing stored
- `internal_error`: an unexpected exception (500)

Useful alerts: a sustained rate of `bad_proof`, `replayed`, `honeypot` or `rate_limited` far above
the stored answers is a bot; `daily_cap` above zero means the day is full; any `store_failed` or
`internal_error` is an operator problem. `/healthz` and static files are not counted.

## Deploy

`deploy/` holds a Dockerfile and examples (a Postgres cluster, a Deployment, a ClusterIP Service
and an Ingress, NetworkPolicies, probes and a locked-down security context) behind a reverse proxy
with its access log off. Keep one replica: the rate limiter is per process. `GET /healthz` is the
readiness endpoint; it touches nothing. The image is built in two stages (no `uv` in the final
image), pins its base images by digest, runs as a non-root user and starts fine with
`--read-only --cap-drop ALL`; the deploy example takes your image by digest too.

Things that are easy to get wrong:

- **Never expose uvicorn directly.** It has no timeout for a request that arrives slowly and
  `SURVEY_LIMIT_CONCURRENCY` counts open connections, so a few hundred idle sockets make it answer
  503 to everyone, `/healthz` included. A buffering reverse proxy (it reads the whole request
  before passing it on, and times out slow headers and bodies) is mandatory, and it absorbs that
  attack. The example Service is `ClusterIP`.
- **The client address must be the one that connected to the proxy, and must never be a value a
  client wrote.** The load balancer must preserve the client's source address
  (`externalTrafficPolicy: Local`, or PROXY protocol from the load balancer only). With
  `externalTrafficPolicy: Local` do **not** enable `use-forwarded-headers` on ingress-nginx (or
  `forwardedHeaders.trustedIPs` on Traefik): the proxy then sees the real peer and overwrites
  `X-Forwarded-For` with it. Enabling it makes the proxy believe a client's own header (ingress-nginx
  trusts every source unless `proxy-real-ip-cidr` limits it), and anyone could choose their own rate
  limit bucket. Enable it only behind a trusted layer-7 load balancer that adds the address itself,
  with `proxy-real-ip-cidr` (Traefik: `trustedIPs`) set to that load balancer only. The ingress
  controller's pod network goes in `SURVEY_FORWARDED_ALLOW_IPS`. If the load balancer rewrites the
  source to its own, every visitor shares one bucket and the survey rests after a few requests.
- **The proxy must not log addresses.** Access logging off, a 32 KB body limit, short timeouts and a
  connection limit are set as annotations in the example Ingress (for ingress-nginx; other
  controllers name them differently). The client header and body timeouts are controller-wide.
  The proxy's error log names clients too: set ingress-nginx's `error-log-level: crit` in its
  ConfigMap, or keep Traefik's `log.level` at `ERROR` with no access log. The privacy text says
  the proxy may still record errors.
- **Probes**: readiness over HTTP, liveness over TCP only. A flood that fills the concurrency limit
  makes `/healthz` answer 503, and a liveness restart would wipe the in-memory limits and daily
  quotas that were holding the flood back.
- **Egress is closed.** The example NetworkPolicy lets the app reach the database and DNS only.
- **Disk**: an answer is at most about 16 KB, the cap is 2000 rows a day, so at most about 32 MB a
  day; spent challenges are a few dozen bytes each and pruned within about 90 minutes. The example
  database volume is 1 Gi.
