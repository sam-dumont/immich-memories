"""Round-5 review: who is charged after a proof, config ranges, spent-on-422, invisible
code points, the proxy list."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from app.config import ConfigError
from app.schema import Submission
from app.serve import build_config, checked_proxies

from tests.conftest import BASE, KEY_FOR_PROCESSES, Env, valid_body
from tests.test_security import garbage_proof

SURVEY_DIR = Path(__file__).resolve().parent.parent

# 1. Junk with a signed challenge must not drain the /24's valid-challenge bucket


async def test_signed_junk_from_a_24_does_not_lock_a_neighbour_out():
    env = Env(
        replace(
            BASE, submit_burst=2, submit_per_minute=0.01, challenge_burst=500, daily_per_block=50
        )
    )
    for i in range(1, 31):  # 30 addresses of one /24, a fresh signed challenge and a fake solution
        data = (await env.client("203.0.113.1").get("/api/challenge")).json()
        body = {**valid_body(), "altcha": garbage_proof(data)}
        res = await env.client(f"192.0.2.{i}").post("/api/responses", json=body)
        assert res.status_code == 400
    assert (await env.submit(http=env.client("192.0.2.200"))).status_code == 200


async def test_real_proofs_still_spend_the_block_bucket():
    env = Env(
        replace(
            BASE, submit_burst=2, submit_per_minute=0.01, challenge_burst=500, daily_per_block=500
        )
    )
    codes = [(await env.submit(http=env.client(f"192.0.2.{i + 1}"))).status_code for i in range(40)]
    assert codes[:16] == [200] * 16  # the /24's valid-challenge burst
    assert 429 in codes


# 2. Config values are range-checked, one line, never the value

BAD_CONFIGS = [
    ("SURVEY_POW_SLOTS", "0"),
    ("SURVEY_POW_SLOTS", "-1"),
    ("SURVEY_POW_SLOTS", "9999"),
    ("SURVEY_LIMIT_CONCURRENCY", "0"),
    ("SURVEY_DAILY_CAP", "-5"),
    ("SURVEY_DAILY_PER_BLOCK", "0"),
    ("SURVEY_DAILY_PER_V6_32", "0"),
    ("SURVEY_TIMEOUT_KEEP_ALIVE", "-1"),
    ("SURVEY_PORT", "-1"),
    ("SURVEY_PORT", "99999"),
    ("SURVEY_PORT", "0"),
]


@pytest.mark.parametrize(("name", "value"), BAD_CONFIGS)
def test_a_value_out_of_range_exits_two_with_one_line(name, value):
    env = {
        **os.environ,
        "SURVEY_DATABASE_URL": "postgresql://u:pw-secret@127.0.0.1:1/none",
        "SURVEY_ALTCHA_HMAC_KEY": KEY_FOR_PROCESSES,
        name: value,
    }
    done = subprocess.run(
        [sys.executable, "-m", "app.serve"],
        cwd=SURVEY_DIR, env=env, capture_output=True, text=True, timeout=30,
    )  # fmt: skip
    assert done.returncode == 2
    lines = done.stderr.strip().splitlines()
    assert len(lines) == 1 and name in lines[0] and "from" in lines[0]
    assert "Traceback" not in done.stderr
    assert "pw-secret" not in done.stderr
    assert f"{name}={value}" not in lines[0]


def test_values_inside_the_range_are_accepted():
    env = {
        "SURVEY_POW_SLOTS": "4",
        "SURVEY_DAILY_CAP": "10",
        "SURVEY_PORT": "65535",
        "SURVEY_LIMIT_CONCURRENCY": "1",
        "SURVEY_TIMEOUT_KEEP_ALIVE": "1",
    }
    assert build_config(env, app=object()).port == 65535


# 3. A valid signature with an invalid body burns the challenge


async def test_a_valid_signature_with_a_bad_body_burns_the_challenge(env):
    proof = await env.solved()
    bad = await env.submit(altcha_payload=proof, interface="robot")
    assert bad.status_code == 422
    again = await env.submit(altcha_payload=proof)
    assert again.status_code == 400  # spent by the first try, so no free schema runs
    assert len(env.store.used) == 1


# 5. Unassigned code points are dropped, so they cannot reset the mark run

STACK = ("\u0301" * 4 + "\u0378") * 5


def test_unassigned_code_points_are_removed_before_the_mark_cap():
    cleaned = Submission.model_validate({**valid_body(), "liked_most": f"a{STACK}"}).liked_most
    assert "\u0378" not in cleaned
    assert cleaned == "a" + "\u0301" * 4


# 6. The proxy allow-list cannot be split around the /0 guard


@pytest.mark.parametrize(
    "raw",
    ["0.0.0.0/1,128.0.0.0/1", "0.0.0.0/7", "::/1", "2000::/16", "10.0.0.0/8,::/0", "0.0.0.0/0"],
)
def test_wide_proxy_networks_are_refused(raw):
    with pytest.raises(ConfigError):
        checked_proxies(raw)


@pytest.mark.parametrize("raw", ["10.0.0.0/8", "10.1.2.3", "fd00::/32", "127.0.0.1,10.96.0.0/12"])
def test_proxy_networks_of_a_sane_size_pass(raw):
    assert checked_proxies(raw) == raw
