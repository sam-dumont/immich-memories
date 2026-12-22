"""Portable compact-v3 caption requests, sharing the accepted wire and outcome contract."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import asdict, dataclass, field, replace
from http.client import HTTPResponse
from typing import Any
from urllib.parse import urlsplit

import httpx
from PIL import Image
from sqlalchemy.exc import IntegrityError

from immich_memories.analysis.captions import outcomes as caption_outcomes
from immich_memories.analysis.captions.contract import (
    API_MODEL,
    DESCRIPTION_MODEL,
    DESCRIPTION_SOURCE,
    MAX_OUTPUT_TOKENS,
    PROMPT,
    RESPONSE_SCHEMA,
    DescriptionEnvelope,
)
from immich_memories.analysis.captions.contract import (
    validate_envelope as _validate_envelope,
)
from immich_memories.analysis.captions.identity import (
    LLM_DESCRIPTION_SOURCE,
    llm_caption_identity,
)
from immich_memories.analysis.captions.usage import record_preparation_attempt
from immich_memories.analysis.captions.wire import (
    request_payload as _wire_payload,
)
from immich_memories.analysis.captions.wire import (
    tile_preview,
)
from immich_memories.analysis.captions.worker_wait import CaptionServerBusy, wait_while_busy
from immich_memories.analysis.judgments.strict_json import final_json_object
from immich_memories.analysis.llm import genai_trace
from immich_memories.analysis.llm.async_bridge import run_sync
from immich_memories.analysis.llm.metrics import record_reply, recording_stage
from immich_memories.analysis.llm.providers import resolved_llm_config
from immich_memories.analysis.llm.query import query_llm
from immich_memories.api.access_clients import AccountReadFailed
from immich_memories.config.models.llm import LLMConfig
from immich_memories.db import Store, now_db
from immich_memories.db.tables import description_fields, descriptions
from immich_memories.store.batches import insert_rows
from immich_memories.store.caption_provenance import (
    CaptionOrigin,
    remember_origins,
    served_facts,
)
from immich_memories.store.editorial_preparation import now

REFUSED_CODES = frozenset({401, 403})
# The bundled inference worker serves one GPU phase at a time. While a render or music phase
# holds the GPU it answers 503 with this detail: the server is up and will answer when free.
BUSY_DETAIL = "GPU is busy with another phase"
BUSY_STATUS = 503


def is_worker_busy(status_code: int, body: bytes | str) -> bool:
    """Whether an HTTP answer is the worker's "busy with another GPU phase" 503."""
    text = body.decode("utf-8", "replace") if isinstance(body, bytes) else body
    return status_code == BUSY_STATUS and BUSY_DETAIL in text


_REFUSED_ERRORS = tuple(f"http_{code}" for code in sorted(REFUSED_CODES))
CAPTION_KEY_HINT = (
    "set advanced.editorial.preparation.caption_api_key "
    "(IMMICH_MEMORIES_EDITORIAL__PREPARATION__CAPTION_API_KEY)"
)


def _request_payload(image: bytes, *, api_model: str, guarded: bool = False) -> dict[str, object]:
    return _wire_payload(image, api_model=api_model, guarded=guarded)


# A run of one short unit repeated this often, in an answer cut off at the token cap, is
# the model stuck in a loop ("1000000...", "hahaha..."), not a long description.
_LOOP = re.compile(r"(.{1,8}?)\1{15,}", re.DOTALL)


def looped(finish_reason: str | None, content: str | None) -> bool:
    """Whether an answer ran to the token cap repeating itself."""
    return finish_reason == "length" and bool(content) and bool(_LOOP.search(content or ""))


@dataclass(frozen=True, slots=True)
class CallOutcome:
    envelope: DescriptionEnvelope | None
    error: str | None
    elapsed_seconds: float
    finish_reason: str | None
    completion_tokens: int | None
    prompt_tokens: int | None
    raw_sha256: str | None
    raw_content: str | None = None
    request_sha256: str | None = None
    image_sha256: str | None = None


def bearer_headers(api_key: str) -> dict[str, str]:
    """The Authorization header a protected caption endpoint needs, or nothing at all.

    An empty key leaves the request exactly as it was, so an unauthenticated
    server on localhost never sees a header it would have to ignore.
    """
    return {"Authorization": f"Bearer {api_key}"} if api_key else {}


def _origin(url: str) -> tuple[str, str | None, int | None]:
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port


class _CredentialsStayOnTheirOrigin(urllib.request.HTTPRedirectHandler):
    """urllib copies every header onto a redirect, Authorization included (#1212)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        follow = super().redirect_request(req, fp, code, msg, headers, newurl)
        if follow is not None and _origin(newurl) != _origin(req.full_url):
            follow.remove_header("Authorization")
        return follow


_OPENER = urllib.request.build_opener(_CredentialsStayOnTheirOrigin)


def open_caption_url(request: urllib.request.Request, *, timeout: float) -> HTTPResponse:
    """urlopen for a caption endpoint: a redirect to another origin loses the bearer token."""
    return _OPENER.open(request, timeout=timeout)


def open_caption_url_patiently(request: urllib.request.Request, *, timeout: float) -> HTTPResponse:
    """open_caption_url that waits out a busy worker (503/429, reset) up to a bound (#2781)."""
    return wait_while_busy(lambda: open_caption_url(request, timeout=timeout))


def _model_inventory(base_url: str, *, timeout: float, api_key: str) -> list[dict]:
    request = urllib.request.Request(f"{base_url}/models", headers=bearer_headers(api_key))  # noqa: S310
    try:
        with open_caption_url_patiently(request, timeout=timeout) as response:
            payload = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        if exc.code not in REFUSED_CODES:
            raise
        # The endpoint is there and answering; it wants a credential. Another URL is not the fix.
        raise PermissionError(
            f"caption endpoint answered HTTP {exc.code}; {CAPTION_KEY_HINT}"
        ) from exc
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise ValueError("public description endpoint returned no model inventory")
    return [row for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)]


def _ask_one(
    base_url: str,
    image: bytes,
    *,
    timeout: float,
    api_key: str,
    stage: str = "caption",
    guarded: bool = False,
) -> CallOutcome:
    with genai_trace.inference(
        provider="openai",
        model=API_MODEL,
        base_url=base_url,
        prompt=PROMPT,
        stage=stage,
        images=1,
        json_output=True,
    ) as call:
        outcome = _ask_caption_worker(
            base_url, image, timeout=timeout, api_key=api_key, stage=stage, guarded=guarded
        )
        call.attempt(
            number=1,
            outcome="error" if outcome.error else "ok",
            status_code=None,
            finish_reason=outcome.finish_reason,
        )
        if outcome.error is not None:
            # The kind of failure, never its text: a URL error names the worker.
            call.failed(outcome.error.split(":", 1)[0].split(";", 1)[0])
        elif outcome.raw_content is not None:
            call.answered(outcome.raw_content)
    return outcome


def _ask_caption_worker(
    base_url: str, image: bytes, *, timeout: float, api_key: str, stage: str, guarded: bool = False
) -> CallOutcome:
    wire = json.dumps(_request_payload(image, api_model=API_MODEL, guarded=guarded)).encode()
    request = urllib.request.Request(  # noqa: S310
        f"{base_url}/chat/completions",
        data=wire,
        headers={"Content-Type": "application/json"} | bearer_headers(api_key),
    )
    request_sha256 = hashlib.sha256(wire).hexdigest()
    image_sha256 = hashlib.sha256(image).hexdigest()
    raw_content: str | None = None
    started = time.monotonic()
    finish_reason: str | None = None
    raw_sha256: str | None = None
    completion_tokens: int | None = None
    prompt_tokens: int | None = None
    body: object = None
    try:
        with open_caption_url_patiently(request, timeout=timeout) as response:
            body = json.loads(response.read())
        if not isinstance(body, dict):
            raise ValueError("caption response is not an object")
        usage = body.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        completion_tokens = _optional_int(usage.get("completion_tokens"))
        prompt_tokens = _optional_int(usage.get("prompt_tokens"))
        choice = body["choices"][0]
        finish_reason = choice.get("finish_reason")
        content = choice["message"]["content"]
        if not isinstance(content, str):
            raise ValueError("model content is not text")
        raw_content = content
        raw_sha256 = hashlib.sha256(content.encode()).hexdigest()
        if finish_reason != "stop":
            raise ValueError(f"model finish reason is {finish_reason!r}")
        envelope = _validate_envelope(json.loads(content))
        return CallOutcome(
            envelope=envelope,
            error=None,
            elapsed_seconds=time.monotonic() - started,
            finish_reason=finish_reason,
            completion_tokens=completion_tokens,
            prompt_tokens=prompt_tokens,
            raw_sha256=raw_sha256,
            raw_content=raw_content,
            request_sha256=request_sha256,
            image_sha256=image_sha256,
        )
    except urllib.error.HTTPError as exc:
        error = f"http_{exc.code}"
        if exc.code in REFUSED_CODES:
            error = f"{error}; {CAPTION_KEY_HINT}"
    except json.JSONDecodeError:
        error = "unparsed"
    except (KeyError, TypeError, ValueError) as exc:
        error = f"invalid:{exc}"
    except (OSError, TimeoutError, urllib.error.URLError) as exc:
        error = type(exc).__name__
    finally:
        record_preparation_attempt(body, stage=stage, elapsed_seconds=time.monotonic() - started)
    return CallOutcome(
        envelope=None,
        error=error,
        elapsed_seconds=time.monotonic() - started,
        finish_reason=finish_reason,
        completion_tokens=completion_tokens,
        prompt_tokens=prompt_tokens,
        raw_sha256=raw_sha256,
        raw_content=raw_content,
        request_sha256=request_sha256,
        image_sha256=image_sha256,
    )


def _optional_int(value: object) -> int | None:
    return int(value) if isinstance(value, int) and not isinstance(value, bool) else None


def ask_llm_image(
    config: LLMConfig,
    image: bytes,
    *,
    prompt: str,
    response_format: Mapping[str, Any],
    timeout: float,
    stage: str,
) -> str:
    """Use the configured provider's vision transport and bill the image producer's stage."""
    contract = response_format["json_schema"]["schema"]
    prompt = f"{prompt}\nRequired JSON field contract: {json.dumps(contract)}"
    with recording_stage(stage):
        try:
            return run_sync(
                query_llm(
                    prompt,
                    config,
                    temperature=0.0,
                    max_tokens=MAX_OUTPUT_TOKENS,
                    timeout_seconds=int(timeout),
                    thinking=False,
                    images=(image,),
                    image_detail="high",
                    require_complete=True,
                    response_format=response_format,
                )
            )
        except httpx.HTTPStatusError as exc:
            # The shared transport records completed replies after this HTTP check.
            record_reply(stage=stage, usage_known=False)
            if exc.response.status_code not in REFUSED_CODES:
                raise
            raise PermissionError(
                f"configured LLM endpoint answered HTTP {exc.response.status_code}; "
                "set advanced.llm.api_key"
            ) from exc


def _ask_llm(
    config: LLMConfig, image: bytes, *, timeout: float, stage: str = "caption"
) -> CallOutcome:
    started = time.monotonic()
    raw = None
    error = None
    envelope = None
    try:
        raw = ask_llm_image(
            config,
            image,
            prompt=PROMPT,
            timeout=timeout,
            stage=stage,
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "compact_asset_description",
                    "strict": True,
                    "schema": RESPONSE_SCHEMA,
                },
            },
        )
        envelope = _validate_envelope(final_json_object(raw))
    except PermissionError:
        raise
    except AccountReadFailed:
        raise
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    return CallOutcome(
        envelope=envelope,
        error=error,
        elapsed_seconds=time.monotonic() - started,
        finish_reason="stop" if raw is not None else None,
        completion_tokens=None,
        prompt_tokens=None,
        raw_sha256=hashlib.sha256(raw.encode()).hexdigest() if raw is not None else None,
        raw_content=raw,
        image_sha256=hashlib.sha256(image).hexdigest(),
    )


logger = logging.getLogger(__name__)

_WARMUP_PATIENCE = 4


def _refused(control: CallOutcome) -> bool:
    return bool(control.error and control.error.startswith(_REFUSED_ERRORS))


def _ask_control(
    llm_config: LLMConfig | None, base_url: str, image: bytes, timeout: float, api_key: str
) -> CallOutcome:
    if llm_config is not None:
        return _ask_llm(llm_config, image, timeout=timeout, stage="caption_controls")
    return _ask_one(base_url, image, timeout=timeout, api_key=api_key, stage="caption_controls")


def check_provider(
    base_url: str,
    timeout: float,
    check_cancelled: Callable[[], None],
    *,
    api_key: str = "",
    llm_config: LLMConfig | None = None,
) -> CaptionOrigin:
    """Accept the endpoint, and describe the build behind it out of its own answers.

    The alias and the URL are configuration: every shipped recipe advertises the
    same alias on the same port, so neither separates mlxcel from llama.cpp. The
    served `/models` row and the three schema controls are the two things here
    that came out of the weights. Measured against both captioners this project
    ships a recipe for, serving the same 500M model: mlxcel answers
    `owned_by=user` and no `meta`, llama.cpp answers `owned_by=llamacpp`,
    `meta.ftype=Q8_0`, `meta.n_params=409252800`, and the control digests are
    f5a1cdf9df7fe125 against 824e389c39e457a6 — each stable across repeats,
    different between the two. The digest is the load-bearing half: two builds
    that word `setting` the same way are not a harmful mix, and two that word it
    differently cannot hide behind one alias on one port.
    """
    check_cancelled()
    model_id = API_MODEL
    served = {}
    if llm_config is not None:
        resolved = resolved_llm_config(llm_config)
        base_url, model_id = resolved.base_url, resolved.model
    else:
        inventory = _model_inventory(base_url, timeout=timeout, api_key=api_key)
        advertised = next((row for row in inventory if row["id"] == API_MODEL), None)
        if advertised is None:
            raise ValueError(f"caption endpoint must advertise {API_MODEL}")
        served = served_facts(advertised)
    # Preserve the accepted three schema controls before sending library previews.
    answers = []
    for rgb in ((200, 20, 20), (20, 40, 200), (128, 128, 128)):
        check_cancelled()
        buffer = io.BytesIO()
        Image.new("RGB", (400, 400), rgb).save(buffer, "JPEG", quality=90)
        image = tile_preview(buffer.getvalue())
        control = _ask_control(llm_config, base_url, image, timeout, api_key)
        if control.envelope is None and not _refused(control):
            # A server that has only just started can take far longer than the
            # timeout on its first request (measured: ~1 token/s, then 178).
            logger.info(
                "The caption server is warming up; retrying the first check with more time."
            )
            control = _ask_control(llm_config, base_url, image, timeout * _WARMUP_PATIENCE, api_key)
        if control.envelope is None:
            # A refused control says nothing about the schema; it never reached it.
            if _refused(control):
                raise PermissionError(f"caption endpoint {base_url}: {control.error}")
            raise ValueError("caption endpoint failed the compact-v3 schema control")
        answers.append(control.raw_sha256 or "")
    control_digest = hashlib.sha256("|".join(answers).encode()).hexdigest()[:16]
    return CaptionOrigin(
        model_id=model_id,
        endpoint=base_url,
        served=served,
        control_digest=control_digest,
    )


def _describe(
    asset_id: str,
    *,
    preview_for: Callable[[str], bytes],
    base_url: str,
    timeout: float,
    api_key: str,
    check_cancelled: Callable[[], None],
    llm_config: LLMConfig | None = None,
) -> tuple[str, bytes, tuple[CallOutcome, ...]]:
    check_cancelled()
    preview = preview_for(asset_id)
    image = tile_preview(preview)
    outcomes: list[CallOutcome] = []
    for _attempt in range(2):
        check_cancelled()
        # A first answer that looped is asked again with the guard, before any mark (#3221).
        guarded = bool(outcomes) and looped(outcomes[0].finish_reason, outcomes[0].raw_content)
        outcome = (
            _ask_llm(llm_config, image, timeout=timeout)
            if llm_config is not None
            else _ask_one(base_url, image, timeout=timeout, api_key=api_key, guarded=guarded)
        )
        outcomes.append(outcome)
        if outcome.envelope is not None:
            break
    return asset_id, preview, tuple(outcomes)


# The provider check is a /models request and three sequential control captions. A film
# prepares in many rounds against the same server, so it is paid once per (endpoint, model,
# key) and again only after a request failed.
_PROBED: dict[tuple[str, str, str], CaptionOrigin] = {}
_PROBE_LOCK = threading.Lock()


def _probe_key(base_url: str, api_key: str, llm_config: LLMConfig | None) -> tuple[str, str, str]:
    if llm_config is not None:
        resolved = resolved_llm_config(llm_config)
        base_url, model = resolved.base_url, resolved.model
    else:
        model = API_MODEL
    return base_url, model, hashlib.sha256(api_key.encode()).hexdigest()


def _accepted_origin(
    base_url: str,
    timeout: float,
    check_cancelled: Callable[[], None],
    api_key: str,
    llm_config: LLMConfig | None,
) -> CaptionOrigin:
    key = _probe_key(base_url, api_key, llm_config)
    with _PROBE_LOCK:
        origin = _PROBED.get(key)
    if origin is None:
        origin = check_provider(
            base_url, timeout, check_cancelled, api_key=api_key, llm_config=llm_config
        )
        with _PROBE_LOCK:
            _PROBED[key] = origin
    return origin


def forget_provider_checks() -> None:
    """Make the next caption round check its provider again."""
    with _PROBE_LOCK:
        _PROBED.clear()


def prepare_captions(
    *,
    store: Store,
    asset_ids: Sequence[str],
    preview_for: Callable[[str], bytes],
    base_url: str,
    timeout: float,
    concurrency: int,
    check_cancelled: Callable[[], None],
    progress: Callable[[str, int, int], None],
    api_key: str = "",
    artifact_id: str = "",
    llm_config: LLMConfig | None = None,
) -> dict[str, str]:
    """Bank successes and only verified two-completion failures, with bounded concurrency."""
    if not asset_ids:
        return {}
    description_model = (
        llm_caption_identity(llm_config, artifact_id) if llm_config else DESCRIPTION_MODEL
    )
    origin = _accepted_origin(base_url, timeout, check_cancelled, api_key, llm_config)
    origin = replace(origin, artifact_id=artifact_id)
    failures = {}
    # Bound submitted work too: cancellation must not drain a whole library queue.
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        for start in range(0, len(asset_ids), concurrency):
            check_cancelled()
            futures = [
                pool.submit(
                    copy_context().run,
                    _describe,
                    asset_id,
                    preview_for=preview_for,
                    base_url=base_url,
                    timeout=timeout,
                    api_key=api_key,
                    check_cancelled=check_cancelled,
                    llm_config=llm_config,
                )
                for asset_id in asset_ids[start : start + concurrency]
            ]
            batch = _Settled()
            for asset_id, future in zip(
                asset_ids[start : start + concurrency], futures, strict=True
            ):
                if failure := batch.collect(asset_id, future, llm=llm_config is not None):
                    failures[asset_id] = failure
            source = LLM_DESCRIPTION_SOURCE if llm_config is not None else DESCRIPTION_SOURCE
            failures |= batch.bank(store, origin, model=description_model, source=source)
            progress("captions", min(start + concurrency, len(asset_ids)), len(asset_ids))
    if failures:
        # A failed request may mean the server changed under us; check it again next round.
        forget_provider_checks()
    return failures


@dataclass
class _Settled:
    """One batch's answers, banked together: one write per batch, not per picture."""

    captions: dict[str, DescriptionEnvelope] = field(default_factory=dict)
    unavailable: list[tuple[dict[str, Any], bytes]] = field(default_factory=list)

    def collect(self, asset_id: str, future: Future, *, llm: bool) -> str | None:
        """Settle one finished request; its failure, if any, in words."""
        try:
            _asset_id, preview, outcomes = future.result()
            return self.settle(asset_id, preview, outcomes, llm=llm)
        except AccountReadFailed:
            raise
        except CaptionServerBusy:
            # A worker that stayed busy past the bound ends the round once, not per picture.
            raise
        except Exception as exc:
            return f"{type(exc).__name__}: {exc}"

    def settle(
        self, asset_id: str, preview: bytes, outcomes: Sequence[CallOutcome], *, llm: bool
    ) -> str | None:
        outcome = outcomes[-1]
        if outcome.envelope is not None:
            self.captions[asset_id] = outcome.envelope
            return None
        if not llm and caption_outcomes.bounded_invalid_attempts([asdict(o) for o in outcomes]):
            row = caption_outcomes.make_unavailable(
                asset_id, preview, [asdict(o) for o in outcomes], written_at=now()
            )
            self.unavailable.append((row, preview))
            return None
        return outcome.error or "caption failed without bounded completion evidence"

    def bank(
        self, store: Store, origin: CaptionOrigin, *, model: str, source: str
    ) -> dict[str, str]:
        failures: dict[str, str] = {}
        try:
            _remember_captions(store, self.captions, origin, model=model, source=source)
        except IntegrityError:
            # One picture's conflicting rows must not cost the batch its other captions.
            for asset_id, envelope in self.captions.items():
                try:
                    _remember_captions(
                        store, {asset_id: envelope}, origin, model=model, source=source
                    )
                except IntegrityError as exc:
                    failures[asset_id] = f"{type(exc).__name__}: {exc}"
        for row, preview in self.unavailable:
            try:
                caption_outcomes.remember_unavailable(store, row, preview)
            except AccountReadFailed:
                raise
            except Exception as exc:
                failures[str(row["asset_id"])] = f"{type(exc).__name__}: {exc}"
        return failures


def _remember_captions(
    store: Store,
    captions: Mapping[str, DescriptionEnvelope],
    origin: CaptionOrigin | None = None,
    *,
    model: str = DESCRIPTION_MODEL,
    source: str = DESCRIPTION_SOURCE,
) -> None:
    # Partial/conflicting rows are an integrity failure, never silently overwritten.
    if not captions:
        return
    timestamp = now_db()
    with store.begin() as connection:
        if model == DESCRIPTION_MODEL:
            # Only a stale mark reaches here (`caption_claims`); the caption replaces
            # it in this write, so the picture is never left with neither (#3177).
            caption_outcomes.forget_stale_marks(connection, list(captions))
        insert_rows(
            connection,
            descriptions,
            [
                {
                    "asset_id": asset_id,
                    "model": model,
                    "text": envelope.description,
                    "source": source,
                    "written_at": timestamp,
                }
                for asset_id, envelope in captions.items()
            ],
        )
        insert_rows(
            connection,
            description_fields,
            [
                {
                    "asset_id": asset_id,
                    "model": model,
                    "field": "setting",
                    "value": envelope.setting,
                    "written_at": timestamp,
                }
                for asset_id, envelope in captions.items()
            ],
        )
        if origin is not None:
            remember_origins(connection, list(captions), model, origin)
