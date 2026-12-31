"""Shared test fixtures and factories for immich-memories."""

from __future__ import annotations

import ipaddress
import logging
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import uuid
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner
from rich.console import Console

from immich_memories.api.models import Asset, AssetType, ExifInfo, VideoClipInfo
from immich_memories.config import loader as config_loader
from immich_memories.config.loader import Config

# `make hook-tests` hides the packages CI's unit job lacks, so importorskip skips as in CI (#2742).
from tests import ci_parity, home_seal

# CI's unit shards collect only their own files (`--shard-files`, tests/shard_files.py).
from tests.shard_files import pytest_addoption, pytest_ignore_collect  # noqa: F401

ci_parity.activate_from_env()

_TEST_ROOT: Path | None = None
_TEST_ENV_KEYS = {
    "IMMICH_MEMORIES_CACHE__DATABASE": "cache.db",
    "IMMICH_MEMORIES_CACHE__DIRECTORY": "cache",
    "IMMICH_MEMORIES_INFERENCE_CACHE_DIR": "inference-cache",
    "IMMICH_MEMORIES_OUTPUT__DIRECTORY": "output",
    # The scene-print encoder defaults to a model under the developer's home. A machine that
    # fetched it read real scene prints of synthetic previews, and a suite green in CI failed
    # there. No test reads a model it did not put in place itself.
    "IMMICH_MEMORIES_TRIAGE__ENCODER": "models/triage/dinov2-small.onnx",
    "IMMICH_MEMORIES_EDITORIAL__LAYA_CHECKPOINT": "models/laya/checkpoint",
    "IMMICH_MEMORIES_FREE_TEXT__WORDNET": "models/wordnet/wordnet.zip",
    # The first-open import reads legacy files from here, never from the developer's home.
    "IMMICH_MEMORIES_IMPORT_FROM": "legacy",
}
_STORE_URL_ENV = "IMMICH_MEMORIES_DATABASE_URL"
_ORIGINAL_TEST_ENV: dict[str, str | None] = {}
# The shell's own connections: the CLI reads these as aliases, so a developer who exports
# them for daily use pointed every CliRunner test at a live Immich or a paid model (#1540).
_SHELL_CONNECTION_KEYS = (
    "IMMICH_URL",
    "IMMICH_API_KEY",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_BASE_URL",
    "ZAI_API_KEY",
    "ZAI_BASE_URL",
)
# The suite's own settings, read by conftests and CI jobs rather than by the product: a
# throwaway PostgreSQL, the image under test, the private-terms list. Everything else under
# IMMICH_MEMORIES_ configures the product and is dropped (#1540).
_HARNESS_ENV_PREFIXES = tuple(
    f"IMMICH_MEMORIES_{name}"
    for name in ("TEST_", "E2E_", "CONTAINER_", "PARITY_", "PROFILE_", "PRIVATE_TERMS")
)
# Runs whose subject is the real world (a live Immich, the built image) may reach other hosts.
# Which home they get is `tests/home_seal.py`'s to say.
_REAL_WORLD_MARKERS = ("integration", "container")
# Tools that keep their downloads under HOME; a moved HOME must still find them.
_HOME_CACHES = {
    "PLAYWRIGHT_BROWSERS_PATH": ("Library/Caches/ms-playwright", ".cache/ms-playwright"),
    "UV_CACHE_DIR": ("Library/Caches/uv", ".cache/uv"),
}

# The width every CLI render is pinned to. Wide enough that a sentence with a
# pytest temporary path in it still fits on one line.
_CLI_WIDTH = 200
_TERMINAL_PATCHES = pytest.MonkeyPatch()


def pytest_configure(config: pytest.Config) -> None:
    """Route test configuration paths to one disposable session directory."""
    global _TEST_ROOT
    _TEST_ROOT = Path(tempfile.mkdtemp(prefix="immich-memories-pytest-"))
    sealed = not _selects_the_real_world(config.option.markexpr)

    _speak_english()
    if sealed:
        _leave_the_accounts_home(_TEST_ROOT / "home")
    else:
        _choose_the_integration_home(config)
    for key, relative in _TEST_ENV_KEYS.items():
        _ORIGINAL_TEST_ENV[key] = os.environ.get(key)
        os.environ[key] = str(_TEST_ROOT / relative)
    # Every config load reads the settings saved in the store. Without this a developer's
    # ~/.immich-memories/store.db would feed its saved settings into the unit suite.
    _ORIGINAL_TEST_ENV[_STORE_URL_ENV] = os.environ.get(_STORE_URL_ENV)
    os.environ[_STORE_URL_ENV] = f"sqlite:///{_TEST_ROOT / 'store.db'}"

    _pin_the_cli_width()
    _refuse_the_developers_store()
    _refuse_a_literal_tilde_path()
    if sealed:
        _refuse_the_accounts_config()
        _refuse_outside_connections()
    # In every run: `no_account_file_opened` leaves out the files that need the account.
    _refuse_any_file_under_the_accounts_data()


def _speak_english() -> None:
    """Give every run, and the processes its tests start, one language.

    The app takes its language from these variables, and from macOS when there are none: about 90
    tests failed for whoever ran them from a background job on a Mac that isn't in English. Only
    LANG is set, the one the others go before, so a test that wants another language sets any.
    """
    for key in list(os.environ):
        if key == "LANGUAGE" or key.startswith("LC_"):
            _swap_env(key, None)
    _swap_env("LANG", "en_US.UTF-8")


_IN_THE_ACCOUNTS_HOME = False


def _choose_the_integration_home(config: pytest.Config) -> None:
    """Leave the account's home, unless the launcher did or a selected file needs it."""
    global _IN_THE_ACCOUNTS_HOME
    account, home = _account_home(), Path.home().resolve()
    selected = home_seal.selected_paths(config.args, config.invocation_params.dir)
    _IN_THE_ACCOUNTS_HOME = home_seal.stays_in_the_accounts_home(selected, home, account)
    if home != account or _IN_THE_ACCOUNTS_HOME:
        return
    for key, value in home_seal.download_folders(account).items():
        _swap_env(key, value)
    assert _TEST_ROOT is not None
    _leave_the_accounts_home(_TEST_ROOT / "home")


@pytest.fixture(autouse=True, scope="module")
def a_home_of_its_own(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[None]:
    """A throwaway home for each module that doesn't need the account's, in a run that kept it."""
    if not _IN_THE_ACCOUNTS_HOME or home_seal.needs_the_account(request.path):
        yield
        return
    with pytest.MonkeyPatch.context() as patch:
        for key, value in home_seal.download_folders(_account_home()).items():
            patch.setenv(key, value)
        for key, value in home_seal.home_variables(tmp_path_factory.mktemp("home")).items():
            patch.setenv(key, value)
        for key in _product_settings(os.environ):
            patch.delenv(key)
        yield


def _selects_the_real_world(markexpr: str) -> bool:
    """Whether this run's `-m` can select an integration or container test, and so the network.

    Decided once for the run, before any conftest imports: the Immich gate reads its config
    at import time, which a per-test fixture comes too late to hand back. The unit suite's
    `-m 'not integration and not e2e and not container'` selects none, so it stays sealed.
    """
    if not markexpr:
        return True
    from _pytest.mark.expression import Expression

    expression = Expression.compile(markexpr)
    return any(
        expression.evaluate(lambda name, *_, marker=marker, **__: name == marker)
        for marker in _REAL_WORLD_MARKERS
    )


def _swap_env(key: str, value: str | None) -> None:
    _ORIGINAL_TEST_ENV.setdefault(key, os.environ.get(key))
    if value is None:
        os.environ.pop(key, None)
    else:
        os.environ[key] = value


def _leave_the_accounts_home(home: Path) -> None:
    """Point HOME, the XDG dirs and every setting the CLI reads at a disposable home.

    A test that builds a Config or invokes the CLI with no config of its own used to fall
    through to ~/.immich-memories/config.yaml and the shell's IMMICH_URL: one `generate`
    test read the owner's config and spent five minutes talking to their Immich (#1540).
    A test that needs a config writes one under this home or passes --config.
    """
    for key, candidates in _HOME_CACHES.items():
        if key not in os.environ:
            found = next((Path.home() / c for c in candidates if (Path.home() / c).is_dir()), None)
            if found is not None:
                _swap_env(key, str(found))
    home.mkdir(parents=True)
    for key, value in home_seal.home_variables(home).items():
        _swap_env(key, value)
    for key in _product_settings(os.environ):
        _swap_env(key, None)


def _product_settings(environ: Iterable[str]) -> list[str]:
    """The shell's variables that configure the product, as opposed to the suite's own."""
    managed = {*_TEST_ENV_KEYS, _STORE_URL_ENV}
    return [
        key
        for key in environ
        if key in _SHELL_CONNECTION_KEYS
        or (
            key.startswith("IMMICH_MEMORIES_")
            and key not in managed
            and not key.startswith(_HARNESS_ENV_PREFIXES)
        )
    ]


_REAL_CONFIG_READS: list[str] = []


def _account_config_dirs() -> tuple[Path, ...]:
    home = _account_home()
    return home / ".immich-memories", home / ".config" / "immich-memories"


def _refuse_the_accounts_config() -> None:
    """Fail any test whose config load reads a file under the account's own home.

    The moved HOME covers the default path; this catches a test that names the real path
    itself, or restores HOME through a CliRunner env. Recorded as well as raised, like the
    store guard: a caller that swallows the error must not hide the read.
    """
    from immich_memories.config import sources as config_sources

    def guarded(module: Any, name: str) -> None:
        read = getattr(module, name)

        def check(path: Path, *args: Any, **kwargs: Any) -> Any:
            resolved = Path(path).expanduser().resolve()
            if any(resolved.is_relative_to(d) for d in _account_config_dirs()):
                _REAL_CONFIG_READS.append(str(resolved))
                raise RuntimeError(f"a test read the developer's own config: {resolved}")
            return read(path, *args, **kwargs)

        _TERMINAL_PATCHES.setattr(module, name, check)

    guarded(config_loader, "load_yaml_data")
    guarded(config_sources, "_raw_yaml")


@pytest.fixture(autouse=True)
def no_real_config_read() -> Iterator[None]:
    """Fail the test that read the developer's own config, even if the error was caught."""
    _REAL_CONFIG_READS.clear()
    yield
    if _REAL_CONFIG_READS:
        read = sorted(set(_REAL_CONFIG_READS))
        _REAL_CONFIG_READS.clear()
        pytest.fail(f"this test read the developer's own config: {read}")


class OutsideConnectionRefused(ConnectionRefusedError):
    """A unit test tried to reach a host other than this machine."""


_OUTSIDE_CONNECTIONS: list[str] = []


def _is_loopback(address: Any) -> bool:
    if not isinstance(address, tuple):  # an AF_UNIX path
        return True
    host = str(address[0])
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


def _refuse_outside_connections() -> None:
    """Refuse a socket connection to anything but this machine.

    A test's Immich, model server or webhook is a fake on loopback or a mocked transport;
    a connection anywhere else is a test reaching a real service. A run that selects
    integration or container tests never installs this: real services are their subject.
    """

    def guard(name: str) -> None:
        connect = getattr(socket.socket, name)

        def check(self: socket.socket, address: Any) -> Any:
            if not _is_loopback(address):
                _OUTSIDE_CONNECTIONS.append(str(address))
                raise OutsideConnectionRefused(f"a unit test connected outside: {address}")
            return connect(self, address)

        _TERMINAL_PATCHES.setattr(socket.socket, name, check)

    guard("connect")
    guard("connect_ex")


@pytest.fixture(autouse=True)
def no_outside_connection() -> Iterator[None]:
    """Fail the test that connected to another host, even if the error was caught."""
    _OUTSIDE_CONNECTIONS.clear()
    yield
    if _OUTSIDE_CONNECTIONS:
        reached = sorted(set(_OUTSIDE_CONNECTIONS))
        _OUTSIDE_CONNECTIONS.clear()
        pytest.fail(f"this test connected to a host outside this machine: {reached}")


_REAL_STORE_OPENS: list[str] = []


@pytest.fixture(autouse=True)
def no_real_store_opened() -> Iterator[None]:
    """Fail the test that tried to open the developer's own store, even if the error was caught."""
    _REAL_STORE_OPENS.clear()
    yield
    if _REAL_STORE_OPENS:
        opened = sorted(set(_REAL_STORE_OPENS))
        _REAL_STORE_OPENS.clear()
        pytest.fail(f"this test tried to open the developer's own store: {opened}")


_ACCOUNT_FILE_OPENS: list[str] = []
_AUDITING_ACCOUNT_FILES = False
_AUDIT_HOOK_INSTALLED = False


def _refuse_any_file_under_the_accounts_data() -> None:
    """Record every file a sealed test opens under the account's own ~/.immich-memories.

    The guards above cover the config loader and the store engine; a test that opens a model
    file or a cache by path walks round both (a WordNet test did, until it built its own
    corpus). An audit hook sees every `open` in this process, whatever called it.
    """
    global _AUDITING_ACCOUNT_FILES, _AUDIT_HOOK_INSTALLED
    protected = tuple(str(d) for d in _account_config_dirs())

    def audit(event: str, args: tuple[Any, ...]) -> None:
        if event != "open" or not _AUDITING_ACCOUNT_FILES or not args:
            return
        target = args[0]
        if isinstance(target, (str, bytes, os.PathLike)):
            opened = os.fsdecode(target)
            if opened.startswith(protected):
                _ACCOUNT_FILE_OPENS.append(opened)

    _AUDITING_ACCOUNT_FILES = True
    if not _AUDIT_HOOK_INSTALLED:
        sys.addaudithook(audit)
        _AUDIT_HOOK_INSTALLED = True


@pytest.fixture(autouse=True)
def no_account_file_opened(request: pytest.FixtureRequest) -> Iterator[None]:
    """Fail the test that opened a file under the developer's own ~/.immich-memories."""
    _ACCOUNT_FILE_OPENS.clear()
    yield
    if _ACCOUNT_FILE_OPENS and not home_seal.needs_the_account(request.path):
        opened = sorted(set(_ACCOUNT_FILE_OPENS))
        _ACCOUNT_FILE_OPENS.clear()
        pytest.fail(f"this test opened files under the developer's own data: {opened}")


@pytest.fixture(autouse=True)
def no_heartbeat_outlives_its_test() -> Iterator[None]:
    """Fail the test that left a phase heartbeat beating: it writes into later tests' logs.

    A heartbeat thread that outlived its run once put "process alive; no new progress" into
    another test's captured output on the same worker, failing that test instead.
    """
    yield
    import threading

    alive = [t for t in threading.enumerate() if t.name == "phase-heartbeat" and t.is_alive()]
    if alive:
        pytest.fail(f"this test left {len(alive)} phase heartbeat thread(s) running")


def _account_home() -> Path:
    """The account's own home, whatever $HOME says.

    Suites that point HOME at a disposable directory (the real-Immich gate, agents in a
    worktree) keep their stores there; only the account's real home is protected.
    """
    try:
        import pwd

        return Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    except (ImportError, KeyError):  # WHY: no passwd database on Windows
        return Path.home().resolve()


def _refuse_the_developers_store() -> None:
    """Fail any test that opens a store under the developer's real ~/.immich-memories.

    The environment URL above covers `open_store()`, but a test that clears it (a CliRunner
    `env={"IMMICH_MEMORIES_DATABASE_URL": None}`) and loads a config without `database.url`
    falls back to `~/.immich-memories/store.db`. Opening a store migrates it, so a branch
    with a new revision upgraded the owner's live store past what main can read. Every
    engine goes through this check first; a test that sets HOME to a temp dir still passes.
    """
    from immich_memories.db import engine as engine_module
    from immich_memories.db import store as store_module

    real_home = _account_home() / ".immich-memories"
    create_engine = engine_module.create_store_engine

    def guarded(location: Any, *args: Any, **kwargs: Any) -> Any:
        # The default URL is `sqlite:///~/...`: compare the expanded path, not the text.
        path = location.sqlite_path
        if path is not None and path.expanduser().resolve().is_relative_to(real_home):
            # Recorded as well as raised: config loading swallows store errors, and a
            # leak that only raises would pass silently.
            _REAL_STORE_OPENS.append(str(path))
            raise RuntimeError(f"a test opened the developer's own store: {path}")
        return create_engine(location, *args, **kwargs)

    # Both names: store.py bound it at import, migrations/env.py looks it up at call time.
    _TERMINAL_PATCHES.setattr(engine_module, "create_store_engine", guarded)
    _TERMINAL_PATCHES.setattr(store_module, "create_store_engine", guarded)


_LITERAL_TILDE_PATHS: list[str] = []


def _refuse_a_literal_tilde_path() -> None:
    """Fail any test whose code creates a directory with a literal `~` path segment.

    `expanduser()` turns `~` into the real home before anything is made; a path that still
    carries a bare `~` component was built from a string like "~/.immich-memories" without
    expanding it first, and `mkdir` resolves that relative to the current directory instead
    of home — the literal `./~/.immich-memories/store.db` this guards against (#2009).
    """
    mkdir = Path.mkdir

    def guarded(self: Path, *args: Any, **kwargs: Any) -> Any:
        if "~" in self.parts:
            _LITERAL_TILDE_PATHS.append(str(self))
            raise RuntimeError(f"a test created a path with a literal '~' segment: {self}")
        return mkdir(self, *args, **kwargs)

    _TERMINAL_PATCHES.setattr(Path, "mkdir", guarded)


@pytest.fixture(autouse=True)
def no_literal_tilde_path() -> Iterator[None]:
    """Fail the test that created a literal '~' path, even if the error was caught."""
    _LITERAL_TILDE_PATHS.clear()
    yield
    if _LITERAL_TILDE_PATHS:
        created = sorted(set(_LITERAL_TILDE_PATHS))
        _LITERAL_TILDE_PATHS.clear()
        pytest.fail(f"this test created a path with a literal '~' segment: {created}")


def _pin_the_cli_width() -> None:
    """Render CLI output at one width instead of at the developer's terminal's.

    Nothing in a CliRunner run replaces the terminal, so the width reached the
    CLI from whatever window the suite ran in: a message wrapped in a different
    place on every machine, and an assertion on a phrase that landed across the
    break passed or failed by luck (#880). Two seams ask for that width, so both
    are pinned here rather than in the tests that happen to trip over them.

    A Rich console takes its width from $COLUMNS when it is built and keeps it,
    and the CLI builds its console at import time — before any fixture could
    reach it — so the width goes in at construction. `runs why` instead wraps its
    reasons with shutil.get_terminal_size at the moment it prints, which reads
    $COLUMNS live; CliRunner already applies `env` for the length of an
    invocation and puts it back after, so pinning it there leaves pytest's own
    report at the terminal's real width.
    """
    console_init = Console.__init__
    runner_init = CliRunner.__init__

    def sized_console(self: Console, **kwargs: Any) -> None:
        if kwargs.get("width") is None:
            kwargs["width"] = _CLI_WIDTH
        console_init(self, **kwargs)

    def sized_runner(self: CliRunner, *args: Any, **kwargs: Any) -> None:
        runner_init(self, *args, **kwargs)
        self.env = {"COLUMNS": str(_CLI_WIDTH), **self.env}

    _TERMINAL_PATCHES.setattr(Console, "__init__", sized_console)
    _TERMINAL_PATCHES.setattr(CliRunner, "__init__", sized_runner)


def pytest_unconfigure(config: pytest.Config) -> None:
    """Restore the process environment and remove the validated test root."""
    del config
    global _TEST_ROOT, _AUDITING_ACCOUNT_FILES

    _AUDITING_ACCOUNT_FILES = False

    _TERMINAL_PATCHES.undo()

    for key, original_value in _ORIGINAL_TEST_ENV.items():
        if original_value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = original_value
    _ORIGINAL_TEST_ENV.clear()

    if _TEST_ROOT is None:
        return

    test_root = _TEST_ROOT
    _TEST_ROOT = None
    temp_root = Path(tempfile.gettempdir()).resolve()
    resolved_test_root = test_root.resolve()
    if not (
        test_root.name.startswith("immich-memories-pytest-")
        and resolved_test_root.is_relative_to(temp_root)
    ):
        raise RuntimeError(f"Refusing to remove unvalidated pytest root: {test_root}")

    shutil.rmtree(test_root)


@pytest.fixture(autouse=True)
def no_render_worker_is_known() -> Iterator[None]:
    """What a render worker said in one test says nothing about another test's."""
    from immich_memories.processing.render_worker_abilities import forget_abilities

    forget_abilities()
    yield
    forget_abilities()


@pytest.fixture(autouse=True)
def isolated_inference_compute(monkeypatch) -> None:
    # WHY: optional runtimes on the developer's host must not make unit fixtures demand services.
    monkeypatch.setattr(
        "immich_memories.config.compute.local_inference_acceleration",
        lambda: (False, "No GPU runtime in this unit-test fixture"),
    )


@pytest.fixture(autouse=True)
def video_stages_on_the_cpu(monkeypatch) -> None:
    # WHY: a host whose FFmpeg runs libplacebo on a GPU must not change the graphs tests read;
    # tests of the GPU conversions set the probe's answer themselves.
    monkeypatch.setattr("immich_memories.processing.gpu_transfer.gpu_transfer_works", lambda: False)
    # WHY: likewise for photo moves, whose GPU path starts the kernel library's device.
    monkeypatch.setattr("immich_memories.photos.gpu_moves.gpu_cutter", lambda _layers: None)
    # WHY: and for the ground of a route map.
    monkeypatch.setattr("immich_memories.route_map.gpu_view._view_kernels", lambda: None)


@pytest.fixture(autouse=True)
def test_clients_name_a_local_host(monkeypatch) -> None:
    """Point every TestClient that names no host at `http://localhost`, as a local browser would.

    Starlette's default, `testserver`, is a foreign Host to the app, and with authentication
    off the app refuses foreign hosts with 421. A test about the Host check names its own.
    """
    from starlette.testclient import TestClient

    # WHY: the default sits in the signature, so it is the one place every client reads it.
    defaults = TestClient.__init__.__defaults__ or ()
    monkeypatch.setattr(TestClient.__init__, "__defaults__", ("http://localhost", *defaults[1:]))


@pytest.fixture(autouse=True)
def isolated_store(monkeypatch) -> Iterator[None]:
    """Give every test its own empty default store, so none reads or writes the developer's.

    `open_store()` with no location resolves `~/.immich-memories/store.db`; the environment
    beats that, and a fresh file per test keeps one test's people out of the next.
    """
    from immich_memories.db import close_stores

    assert _TEST_ROOT is not None
    home = _TEST_ROOT / "stores" / uuid.uuid4().hex
    home.mkdir(parents=True)
    monkeypatch.setenv("IMMICH_MEMORIES_DATABASE_URL", f"sqlite:///{home / 'store.db'}")
    # The automation lease's lock file sits beside the cache database. Shared by every test on
    # a worker, a trigger still running after its test held it, and each later test was refused.
    monkeypatch.setenv("IMMICH_MEMORIES_CACHE__DATABASE", str(home / "cache.db"))
    yield
    # Answers still waiting for their batch go to this test's store while it exists; left for
    # the interpreter's exit, each bank retries a deleted file and warns.
    from immich_memories.cache.judgment_cache import flush_judgments

    flush_judgments()
    close_stores()
    # The inference clients are pooled for a whole run; a test that swapped the transport
    # must not leave its client behind for the next one. Only if the module was ever loaded.
    facts = sys.modules.get("immich_memories.analysis.preparation.remote_facts")
    if facts is not None:
        facts.close_shared_clients()
    # Likewise the caption provider check: one test's accepted server is not the next one's.
    caption_requests = sys.modules.get("immich_memories.analysis.captions.requests")
    if caption_requests is not None:
        caption_requests.forget_provider_checks()


@pytest.fixture(autouse=True)
def fresh_ffmpeg_capabilities() -> Iterator[None]:
    """Forget which filters and version FFmpeg has, before and after every test.

    Each answer is cached for the process. A test that stubs `ffmpeg -filters` as
    having zscale left that answer behind, and a later test rendering with the real
    FFmpeg then used a filter the runner's build lacked; a stubbed banner left a
    version of 0, and a later audio mix used an option FFmpeg 9 removed (#2456).
    """
    from tests.ffmpeg_capabilities import forget_ffmpeg_capabilities

    forget_ffmpeg_capabilities()
    yield
    forget_ffmpeg_capabilities()


@pytest.fixture(autouse=True)
def root_logging_restored() -> Iterator[None]:
    """Take away the root log handlers a test's command left behind.

    An in-process CLI run points the root logger at the stream it was given, a CliRunner's
    buffer that is closed once the run ends. A later test's first log line, before its own
    command set logging up again, then printed "--- Logging error ---" into that test's
    output and broke its JSON. pytest's own capture handlers come and go with each phase.
    """
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    for handler in list(root.handlers):
        if handler not in handlers and type(handler).__module__ != "_pytest.logging":
            root.removeHandler(handler)
    root.setLevel(level)


@pytest.fixture(autouse=True)
def fresh_health_snapshot() -> None:
    """Start each test with the readiness snapshot a new server process has: none.

    /health/ready caches its answer for ten seconds in a module global. A test that read it
    left its own app's answer behind, and the next test on that worker, within those ten
    seconds, was served it: a scheduler reported off that its own app had just run.
    """
    health = sys.modules.get("immich_memories.web.health")
    if health is not None:
        health._health_snapshot_cache = None


@pytest.fixture(autouse=True)
def isolated_user_paths() -> Iterator[Path]:
    """Reset cached settings and assert tests never resolve user directories."""
    assert _TEST_ROOT is not None
    # The path too: a test that loaded a named file left every later reload reading it.
    config_loader._config = None
    config_loader._config_path = None
    yield _TEST_ROOT
    config_loader._config = None
    config_loader._config_path = None

    config = Config()
    resolved_paths = (
        config.cache.database_path,
        config.cache.cache_path,
        config.output.output_path,
        config.triage.encoder_path,
        config.free_text.wordnet_path,
    )
    # Anything under the account's home is the developer's, unless it is under the temporary
    # directory the suite and its tmp_paths live in (a TMPDIR inside the home is still ours).
    scratch = Path(tempfile.gettempdir()).resolve()
    assert not [
        path
        for path in resolved_paths
        if path.resolve().is_relative_to(_account_home())
        and not path.resolve().is_relative_to(scratch)
    ]


@pytest.fixture(autouse=True)
def _no_inherited_git_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the commit hook's GIT_DIR, GIT_INDEX_FILE and friends away from every test.

    The pre-commit hook runs this suite with them set. They beat `-C` and `cwd`, so any
    `git init` a test runs in its tmp_path re-initialises the real repository instead, and
    with no work tree in sight git marks it bare: every checkout of the project stops
    working. Tests that need one of these variables set it themselves.
    """
    for name in [name for name in os.environ if name.startswith("GIT_")]:
        monkeypatch.delenv(name)


@pytest.fixture()
def git_checkout_factory() -> Callable[[Path, int], Path]:
    """Build a real checkout whose HEAD trails an already-fetched tracking branch.

    Real git rather than a mocked one: the staleness guard's whole job is reading refs
    that only git can produce, and a faked `rev-list` would prove nothing about it.
    """

    # GIT_DIR and friends beat `-C`, so under a git hook (pre-commit runs the suite as
    # one) every command below would target the real repository instead of tmp_path.
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}

    def run(root: Path, *args: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
            env=env,
        )
        return result.stdout.strip()

    def build(root: Path, commits_behind: int = 0) -> Path:
        root.mkdir(parents=True, exist_ok=True)
        run(root, "init", "-b", "main", "-q")
        run(root, "config", "user.email", "test@example.invalid")
        run(root, "config", "user.name", "Test")
        # The upstream needs a registered remote for its fetch refspec to resolve.
        run(root, "remote", "add", "origin", "https://example.invalid/repo.git")
        run(root, "commit", "--allow-empty", "-q", "-m", "base")
        base = run(root, "rev-parse", "HEAD")
        for index in range(commits_behind):
            run(root, "commit", "--allow-empty", "-q", "-m", f"upstream-{index}")
        run(root, "update-ref", "refs/remotes/origin/main", "HEAD")
        run(root, "reset", "--hard", "-q", base)
        run(root, "config", "branch.main.remote", "origin")
        run(root, "config", "branch.main.merge", "refs/heads/main")
        return root

    return build


HDR_SAMPLES = Path(__file__).parent / "fixtures" / "hdr_samples"
_LFS_POINTER_HEADER = b"version https://git-lfs.github.com/spec/v1"


def lfs_fixture(path: Path) -> Path:
    """Return a Git LFS-tracked fixture, or skip the calling test when it is absent.

    A clone without `git lfs pull` (or with GIT_LFS_SKIP_SMUDGE=1) checks out a
    ~130-byte text pointer in place of the media, and a test reading it fails as
    if the product were broken. Skipping names the real cause instead.
    """
    if not path.is_file():
        pytest.skip(f"{path.name} is missing: run `git lfs pull` to fetch the test media")
    with path.open("rb") as handle:
        if handle.read(len(_LFS_POINTER_HEADER)) == _LFS_POINTER_HEADER:
            pytest.skip(f"{path.name} is a Git LFS pointer, not the file: run `git lfs pull`")
    return path


def make_asset(
    asset_id: str = "test-asset-001",
    *,
    is_favorite: bool = False,
    file_created_at: datetime | None = None,
    original_file_name: str | None = None,
    exif_make: str | None = "Apple",
    exif_model: str | None = "iPhone 15 Pro",
    duration: str | int | float | None = "0:00:10.000",
    is_edited: bool = False,
) -> Asset:
    """Create an Asset with sensible defaults for testing."""
    now = file_created_at or datetime.now(tz=UTC)
    exif = ExifInfo(make=exif_make, model=exif_model) if exif_make or exif_model else None
    return Asset(
        id=asset_id,
        type=AssetType.VIDEO,
        fileCreatedAt=now,
        fileModifiedAt=now,
        updatedAt=now,
        isFavorite=is_favorite,
        # Each asset its own camera name: two files sharing a name and an instant are one picture.
        originalFileName=original_file_name or f"VID_{asset_id}.MOV",
        exifInfo=exif,
        duration=duration,
        isEdited=is_edited,
    )


def source_packet(pts: int, ticks: int, clock: int = 600) -> dict[str, float | int | str]:
    """One presentation packet as ProbeCache reports it, on the source's own clock."""
    return {
        "time_base": f"1/{clock}",
        "pts": pts,
        "duration_ticks": ticks,
        "start_seconds": pts / clock,
        "end_seconds": (pts + ticks) / clock,
        "frame_seconds": ticks / clock,
    }


@pytest.fixture()
def asset_payload() -> dict[str, object]:
    """Provide a minimal raw Immich asset response payload."""
    now = datetime.now(tz=UTC)
    return {
        "id": "asset-payload-001",
        "type": "VIDEO",
        "fileCreatedAt": now,
        "fileModifiedAt": now,
        "updatedAt": now,
    }


def make_clip(
    asset_id: str = "test-clip-001",
    *,
    width: int = 1920,
    height: int = 1080,
    duration: float = 5.0,
    bitrate: int = 10_000_000,
    codec: str = "hevc",
    is_favorite: bool = False,
    color_transfer: str | None = None,
    exif_make: str | None = "Apple",
    exif_model: str | None = "iPhone 15 Pro",
    file_created_at: datetime | None = None,
) -> VideoClipInfo:
    """Create a VideoClipInfo with sensible defaults for testing."""
    asset = make_asset(
        asset_id,
        is_favorite=is_favorite,
        exif_make=exif_make,
        exif_model=exif_model,
        file_created_at=file_created_at,
        duration=f"0:00:{duration:06.3f}",
    )
    return VideoClipInfo(
        asset=asset,
        width=width,
        height=height,
        duration_seconds=duration,
        bitrate=bitrate,
        codec=codec,
        color_transfer=color_transfer,
    )


@pytest.fixture()
def mock_immich_client() -> MagicMock:
    """Mock SyncImmichClient with empty defaults."""
    client = MagicMock()
    client.get_videos_for_date_range.return_value = []
    client.get_asset_thumbnail.return_value = b"\x00" * 100
    return client


@pytest.fixture()
def mock_thumbnail_cache(tmp_path: Path) -> MagicMock:
    """Mock ThumbnailCache with empty defaults."""
    cache = MagicMock()
    cache.get.return_value = None
    cache.cache_dir = tmp_path / "thumbnails"
    return cache


@pytest.fixture()
def tmp_output_dir(tmp_path: Path) -> Path:
    """Temporary directory for test output files."""
    output = tmp_path / "output"
    output.mkdir()
    return output


@pytest.fixture()
def sample_config() -> Config:
    """Provide a Config with safe defaults for testing."""
    return Config()


@pytest.fixture(autouse=True)
def _an_install_that_ran_models_fetch(request, monkeypatch):
    """Every run in the suite starts on a host that can finish it.

    The pinned exports are 110 MB and cannot live in the repo, so without this every
    CLI test would stop at the pre-run install checks. A test marked `install_checks`
    meets the real ones.
    """
    if request.node.get_closest_marker("install_checks"):
        return
    # WHY: model files and the output volume are install-time host state, not
    # what the CLI tests are about.
    monkeypatch.setattr("immich_memories.preflight_run.run_blockers", lambda *_args, **_kwargs: [])


@pytest.fixture(autouse=True)
def _a_local_mount_table(request, monkeypatch):
    """Every store the suite opens sits on a local disk, as far as the network guard knows.

    On macOS the guard reads the mount table by running `/sbin/mount`, once per process, so a
    test that forbids subprocesses failed on a Mac and passed on Linux, depending on which test
    opened a store first. A test marked `real_mounts` reads this machine's own table.
    """
    if request.node.get_closest_marker("real_mounts"):
        return
    # WHY: the mount table is host state; the guard's own tests pass their table explicitly.
    monkeypatch.setattr("immich_memories.db.network_guard.system_mounts", lambda: (("/", "apfs"),))


@pytest.fixture(autouse=True)
def _a_disk_with_room(monkeypatch):
    """No test runs on a nearly full disk, whatever this machine has left.

    Below 5 GB free the app adds a warning to every run, so tests that list a run's warnings
    failed on a full Mac. A test about a full disk gives its own numbers.
    """
    read = shutil.disk_usage
    room = 100 * 1024**3

    def with_room(path):
        usage = read(path)
        spare = max(0, room - usage.free)
        return usage._replace(total=usage.total + spare, free=usage.free + spare)

    # WHY: free space is host state, and it changes while the suite runs.
    monkeypatch.setattr(shutil, "disk_usage", with_room)


@pytest.fixture(autouse=True)
def _forget_learned_endpoints():
    """Clear what one test taught the transport about a server, before the next runs.

    The reasoning headroom and the parameter dialect are learned per (server, model)
    and kept for the life of the process, which is right in a run and wrong across
    tests: with pytest-randomly the order changes every time, so one test teaching
    "api.anthropic.com/claude reasons anyway" silently rewrites another's expected
    token budget.
    """
    from immich_memories.analysis.llm import wire as llm_wire

    llm_wire._REASONING_HEADROOM.clear()
    llm_wire.PARAM_ADAPTATIONS.clear()
    yield
    llm_wire._REASONING_HEADROOM.clear()
    llm_wire.PARAM_ADAPTATIONS.clear()


@pytest.fixture(autouse=True)
def _open_the_throttle_gate():
    """Clear the shared provider pause one test shut, before the next one runs.

    A rate limit holds every caller in the process until the window the provider
    named has passed, which is right in a run. Tests fake the clock by replacing
    sleep, so the window never passes on its own and the next test inherits it.
    """
    from immich_memories.analysis.llm import provider_failure

    provider_failure.THROTTLE._until = 0.0
    yield
    provider_failure.THROTTLE._until = 0.0


@pytest.fixture(autouse=True)
def _finished_cuts_keep_their_promises(monkeypatch):
    """Fail any planner test whose finished cut breaks a promise one of its passes made.

    In a run a broken promise is logged and recorded, and the cut ships. In a test it is a
    failure, so a change that lets a later pass undo an earlier one is caught by whichever
    planner fixture shows it.
    """
    from immich_memories.analysis.structure import cut_invariants as editorial_cut_invariants

    report = editorial_cut_invariants.report_violations

    def strict(violations, record, **which_cut):
        report(violations, record, **which_cut)
        assert not violations, "the finished cut breaks its promises:\n" + "\n".join(
            f"  {v.invariant}: {v.subject}: {v.detail} (last pass: {v.last_pass})"
            for v in violations
        )

    monkeypatch.setattr(editorial_cut_invariants, "report_violations", strict)


@pytest.fixture(autouse=True)
def _no_leaked_drain_threads():
    """Fail any test that leaves a stderr drain thread spinning.

    A mocked pipe whose read() never returns b"" (constant return_value, or a
    bare MagicMock — its __iter__ yields nothing and __bool__ is True) traps
    drain_stderr_tail in an infinite loop. The thread outlives the test at
    ~250k read()/s, MagicMock records every call, and the suite bloats by
    gigabytes until the 7 GB macOS CI runner kills pytest (exit 137).
    """
    yield
    leaked = [t for t in threading.enumerate() if "drain_stderr_tail" in t.name and t.is_alive()]
    assert not leaked, (
        f"stderr drain thread(s) outlived this test: {leaked} — a mocked pipe "
        'never reached EOF; use stderr.read.side_effect = [data, b""]'
    )


@pytest.hookimpl(tryfirst=True)
def pytest_pyfunc_call(pyfuncitem: pytest.Function) -> bool | None:
    """Run a `kernel_thread` test on the thread that drives the kernel library.

    The library's runtime belongs to the thread that started it (#2785), and
    `init_kernels` starts it on the kernel thread; these tests call kernels and
    renderers directly.
    """
    if pyfuncitem.get_closest_marker("kernel_thread") is None:
        return None
    from immich_memories.titles.kernel_thread import on_kernel_thread

    arguments = {name: pyfuncitem.funcargs[name] for name in pyfuncitem._fixtureinfo.argnames}
    on_kernel_thread(pyfuncitem.obj, **arguments)
    return True


def pytest_collection_modifyitems(items) -> None:
    """Mark everything under tests/integration/ as integration, by path.

    WHY: `pytestmark` in a conftest does nothing, so a forgotten decorator
    silently runs an integration test in every unit job (#450). Path-based
    marking cannot be forgotten.
    """
    for item in items:
        if "tests/integration" in item.path.as_posix():
            item.add_marker("integration")


@pytest.fixture(autouse=True)
def _hardware_probe_advice_fresh():
    """Probe advice is given once per process; each test starts as if it were the first."""
    from immich_memories.processing import hardware

    hardware._advice_given.clear()


@pytest.fixture(autouse=True)
def _ace_step_host_runs_xl(monkeypatch):
    """Tests see a host and an ACE-Step server that run XL, so generation is not gated away.

    The decision itself is covered in `test_ace_step_music_path.py`, which overrides these.
    """
    # WHY: the gate reads this machine's memory and asks the configured ACE-Step server.
    from immich_memories.audio.generators import ace_step_music_path
    from immich_memories.audio.generators.ace_step_model_choice import HostMemory

    monkeypatch.setattr(ace_step_music_path, "measure_host", lambda: HostMemory(unified_gib=128.0))
    monkeypatch.setattr(ace_step_music_path, "server_model", lambda _url: "acestep-v15-xl-turbo")


@pytest.fixture
def effects_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every config this test makes has effects switched on, whatever the default is."""
    monkeypatch.setenv("IMMICH_MEMORIES_EFFECTS__LEVEL", "auto")
