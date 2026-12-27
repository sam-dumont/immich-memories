---
paths:
  - "tests/**"
  - "src/**"
  - "web/**"
---

# Testing

Work test-first in vertical slices: one failing test for the next behaviour, the minimal code that
passes it, a refactor once it's green, then the next slice. Tests check behaviour through public
interfaces so they survive internal refactors. `.agents/skills/tdd/SKILL.md` has the full method.

While iterating, run the tests you're touching (`uv run pytest tests/<files>`). The pre-commit hook
runs the gates whose inputs you staged and the unit tests the commit can affect
(`scripts/hook_scope.py`, `make hook-tests`): it picks them from a map of what each test file ran on
the last green full run, imports each changed source module and collects the whole suite so an
import break anywhere still fails, then checks diff coverage. It runs the whole suite when it can't vouch for the selection: no map yet,
shared test infrastructure (`tests/conftest.py`, `tests/immich_fakes.py`, `tests/e2e/fake_*.py`),
`pyproject.toml`, `uv.lock`, `Makefile` or the hook config, or what the package loads on start.
`HOOK_FULL=1 git commit` or `make ci` runs everything on purpose. A push to `main`, the release and
the nightly always run every suite in CI; only pull requests and the hook are scoped
(`docs-site/docs/contribute/ci.md`).

A test the map can't see needs a name the selector reads: a test that reads a file names its path
or file name, a test that walks the repository starts from `REPO`/`ROOT`/`__file__`, and a test
that starts the app in a child process uses `sys.executable`.

## Tests run without the heavy optional packages

CI's unit shards install `uv sync --extra dev` only: no torch, demucs, mlx, ACE-Step or other
runtime extra. `make hook-tests` hides every installed package outside that set
(`tests/ci_parity.py`, derived from the installed metadata and the `dev-test` target), so a
`pytest.importorskip("torch")` test skips in the hook exactly as it does in CI, and its diff coverage
counts the same. Code that runs in CI's unit job is therefore tested without the optional package:
fake the module (`sys.modules` patch, a stub class at the import boundary). A test gated on a heavy
package covers that package's real behaviour only, and carries the `extras` marker (`make test-extras`);
it never carries the coverage of new lines.

## Test what users get

Unit tests against fakes have passed while advertised features were broken: a flag that never
reached the cut, an error that printed every secret, a fake client that accepted arguments the real
one rejected. To catch that class of bug:

- When a fix changes user-visible behaviour, test the real output: the cut, the rendered file, the
  printed message.
- Build fakes of the Immich client with `create_autospec` from the real client, so they reject what
  it rejects (`tests/immich_fakes.py`: `fake_immich_client()`, and `ImmichWire` for httpx fakes).
- A feature the docs advertise gets a feature test on the fixture library (epic #2128 tracks the
  build-out).

## Mocks

- Mock at most three boundaries in one test; needing more means the code under test has too many
  dependencies.
- Give each mock a `# WHY:` comment naming the boundary it replaces.
- Mock writes (uploads, database mutations) and use real reads (Immich fixtures, FFmpeg).
- Spend tests on behaviour, not on dataclass fields, property getters or Python arithmetic.

## Sealed runs

The suite moves `HOME` and the store to a throwaway directory, for integration runs too. Run pytest
with the default addopts or through a `make` target. Only the files named in `tests/home_seal.py`
see the real home, because they need something of the account's. To add one, name it there with the
reason. A launcher that sets `HOME` itself, as the Immich gates do, keeps it. A test that writes
under `Path.home()` asserts it is sealed before writing.

The suite and the processes it starts run in English on every machine: `tests/conftest.py` sets `LANG`
and drops the shell's other language variables. A test about another language sets one itself. A child
process given an environment of its own needs `LANG` in it.

## Parallel runs

The unit suite, the FFmpeg-only integration folders and the store suite run on pytest-xdist workers
(`TEST_WORKERS`: `auto` on CI, half the cores locally; `0` runs in one process). Each worker has its
own sealed home, store and fake services, and the order is whatever the scheduler picks. A test owns
the state it asserts on: don't count uploads, runs or log lines another test may have left, restore
module globals and logger levels you change, and swap imports with `monkeypatch.setitem(sys.modules,
...)`, not `patch.dict(sys.modules, ...)`. A test that passes only after another one gets fixed,
never run in series.

## Tiers

| Tier | Command | Needs |
|---|---|---|
| Unit | `make test` (`TEST_WORKERS=N`) | FFmpeg for media fixtures |
| Extras (torch family) | `make test-extras` | torch, demucs, face |
| Integration | `make test-integration` or a folder target | FFmpeg + Immich |
| Store | `make test-store` | Docker (postgres:16) |
| Launch | `make launch-check-ci`, `make launch-check-ci-postgres` | Playwright + FFmpeg (+ Docker) |
| Feature | `make test-features`, `make feature-check` | FFmpeg + LFS fixture library + `music` extra (`make dev-test-features`) |
| Real Immich gate | `make test-immich-gate` | Docker + FFmpeg |
| Built image | `make test-container` | Docker |
| Web client | `make e2e` | Playwright |

An FFmpeg pipeline change gets an integration test under `tests/integration/` and a run of that
folder's target (`assembly`, `audio`, `audio_mixing`, `titles`, `photos`, `processing`, `pipeline`,
`cli`, `live_photos`).

Coverage: 65% on core code (`fail_under`) and 80% on changed lines (`make diff-cover`). The Svelte
client in `web/` is covered by the Playwright suite; its API by the unit tests of
`src/immich_memories/web/`.
