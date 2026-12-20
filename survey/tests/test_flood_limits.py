"""Round-3 review: the address key, the wider blocks, who gets charged when, the cap flag."""

from __future__ import annotations

import os
from dataclasses import replace

import pytest
from app.config import Settings
from app.quota import DailyQuota
from app.ratelimit import RateLimiter, block_of, network_of

from tests.conftest import BASE, Env, valid_body

# H1: a wider block, and a bigger day


def test_the_daily_cap_defaults_to_two_thousand():
    assert Settings().daily_cap == 2000
    assert Settings.from_env().daily_cap == 2000


def test_the_ipv6_32_settings_are_generous_by_default():
    settings = Settings()
    assert settings.daily_per_v6_32 == 10 * settings.daily_per_block
    assert settings.limiter_v6_32_scale == 4 * 8.0  # four times the /48 bucket


def count_allowed(limiter, clients):
    return sum(limiter.allow(c) for c in clients)


def test_one_ipv6_32_cannot_rotate_its_65536_48s_past_its_own_bucket():
    limiter = RateLimiter(5, 0.01, clock=lambda: 0.0)
    got = count_allowed(limiter, (f"2001:db8:{i:x}::1" for i in range(2000)))
    assert 0 < got <= 5 * 32  # the /32 bucket, not 2000 fresh /48 buckets
    assert limiter.allow("2001:db9::1")  # another /32 is another client


def test_a_big_isps_32_is_not_starved_by_a_few_neighbours():
    limiter = RateLimiter(5, 0.01, clock=lambda: 0.0)
    got = count_allowed(limiter, (f"2001:db8:{i:x}::1" for i in range(100)))
    assert got == 100  # 100 different /48s of one /32 are all well under 5 x 32


def test_the_daily_quota_binds_across_the_48s_of_one_32():
    quota = DailyQuota(5, lambda: 0.0, per_v6_32=50)
    granted = sum(quota.reserve(f"2001:db8:{i:x}::1") for i in range(500))
    assert granted == 50  # ten /48s' worth, not 500 x 5
    assert quota.reserve("2001:db9::1")  # another /32


def test_the_quota_per_32_defaults_to_ten_times_the_48_quota():
    quota = DailyQuota(2, lambda: 0.0)
    assert sum(quota.reserve(f"2001:db8:{i:x}::1") for i in range(500)) == 20


def test_a_refused_reservation_charges_neither_block():
    quota = DailyQuota(1, lambda: 0.0, per_v6_32=3)
    assert quota.reserve("2001:db8:1::1")
    assert not quota.reserve("2001:db8:1::2")  # the /48 is spent...
    assert quota.reserve("2001:db8:2::1") and quota.reserve(
        "2001:db8:3::1"
    )  # ...the /32 still had 2
    assert not quota.reserve("2001:db8:4::1")  # now the /32 is spent


async def test_the_32_quota_binds_through_the_api():
    env = Env(replace(BASE, daily_per_block=1, daily_per_v6_32=2, submit_burst=50))
    codes = [
        (await env.submit(http=env.client(f"2001:db8:{i:x}::1"))).status_code for i in range(4)
    ]
    assert codes == [200, 200, 429, 429]


# H2: whatever a trusted proxy hands over, an unreadable address is one shared client


@pytest.mark.parametrize("junk", ["junk1", "junk2", "999.1.1.1", "", "unknown", "2001:db8::zz"])
def test_every_unparseable_address_is_the_same_client(junk):
    assert network_of(junk) == network_of("junk0")
    assert block_of(junk) == block_of("junk0")


def test_rotating_junk_addresses_share_one_bucket():
    limiter = RateLimiter(2, 0.01, clock=lambda: 0.0)
    assert [limiter.allow(f"junk{i}") for i in range(6)].count(True) == 2


def test_rotating_junk_addresses_share_one_daily_quota():
    quota = DailyQuota(3, lambda: 0.0)
    assert sum(quota.reserve(f"junk{i}") for i in range(50)) == 3


async def test_a_junk_peer_cannot_make_endless_buckets():
    env = Env(replace(BASE, challenge_burst=3, challenge_per_minute=0.01))
    codes = [(await env.client(f"junk{i}").get("/api/challenge")).status_code for i in range(10)]
    assert codes.count(200) == 3


# M7: strangers' empty posts do not lock a whole network out


async def test_empty_posts_from_a_shared_24_do_not_lock_everyone_in_it_out():
    env = Env(replace(BASE, submit_burst=2, submit_per_minute=0.01))
    for i in range(1, 60):  # 59 different neighbours, one junk post each (/24 bucket is 16)
        await env.client(f"192.0.2.{i}").post("/api/responses", json={})
    for i in range(60, 120):  # and ones with a good body but no proof
        junk = {**valid_body(), "altcha": ""}
        await env.client(f"192.0.2.{i}").post("/api/responses", json=junk)
    victim = env.client("192.0.2.200")
    assert (await env.submit(http=victim)).status_code == 200


async def test_empty_posts_from_a_shared_ipv6_48_do_not_lock_it_out():
    env = Env(replace(BASE, submit_burst=2, submit_per_minute=0.01))
    for i in range(80):  # one junk post from each of 80 /56s, so the /48 bucket takes them all
        await env.client(f"2001:db8:7:{i * 256:x}::1").post("/api/responses", json={})
    assert (await env.submit(http=env.client("2001:db8:7:ff01::1"))).status_code == 200


async def test_one_address_still_cannot_flood_empty_posts():
    env = Env(replace(BASE, submit_burst=2, submit_per_minute=0.01))
    one = env.client("192.0.2.9")
    codes = [(await one.post("/api/responses", json={})).status_code for _ in range(6)]
    assert codes.count(429) == 4  # the per-client bucket still comes first


# L4: once the database says today is full, nothing more is spent on the day


class Spy:
    def __init__(self, store) -> None:
        self.store, self.first_uses, self.inserts = store, 0, 0

    def __getattr__(self, name):
        return getattr(self.store, name)

    async def first_use(self, *args):
        self.first_uses += 1
        return await self.store.first_use(*args)

    async def insert(self, *args):
        self.inserts += 1
        return await self.store.insert(*args)


async def test_a_full_day_short_circuits_before_the_challenge_is_spent():
    from tests.conftest import MemoryStore

    spy = Spy(MemoryStore())
    env = Env(replace(BASE, daily_cap=1, daily_per_block=50), spy)
    assert (await env.submit()).status_code == 200
    assert (await env.submit()).status_code == 429  # the database said full: the flag is set
    first_uses, inserts = spy.first_uses, spy.inserts
    for _ in range(5):
        assert (await env.submit()).status_code == 429
    assert (spy.first_uses, spy.inserts) == (first_uses, inserts)  # no spent row, no insert


async def test_the_full_day_flag_resets_at_utc_midnight():
    env = Env(replace(BASE, daily_cap=1, daily_per_block=50))
    assert (await env.submit()).status_code == 200
    assert (await env.submit()).status_code == 429
    env.store.rows.clear()  # a new day: the database has room again
    env.clock.now += 86_400
    assert (await env.submit()).status_code == 200


async def test_a_spent_block_quota_does_not_declare_the_whole_day_full():
    env = Env(replace(BASE, daily_cap=100, daily_per_block=1))
    assert (await env.submit()).status_code == 200
    assert (await env.submit()).status_code == 429  # this /24's quota, not the day's cap
    assert (await env.submit(http=env.client("203.0.113.9"))).status_code == 200


async def test_a_bad_proof_on_a_full_day_is_also_refused_early():
    env = Env(replace(BASE, daily_cap=1, daily_per_block=50))
    assert (await env.submit()).status_code == 200
    assert (await env.submit()).status_code == 429
    assert (await env.submit()).status_code == 429


# M1: the proof costs the server about a tenth of what it costs the client


OLD_COST, OLD_PREFIX_CHARS = 50_000, 2


def test_the_server_derivation_is_at_least_ten_times_cheaper_than_before():
    assert Settings().altcha_cost * 10 <= OLD_COST


def test_the_client_work_stays_about_the_same():
    settings = Settings()
    before = OLD_COST * 16**OLD_PREFIX_CHARS
    after = settings.altcha_cost * 16 ** len(settings.altcha_key_prefix)
    assert before / 1.5 <= after <= before * 1.5


async def test_the_challenge_carries_the_configured_cost_and_prefix(env):
    parameters = (await env.http.get("/api/challenge")).json()["parameters"]
    assert parameters["keyPrefix"] == BASE.altcha_key_prefix
    assert parameters["cost"] == BASE.altcha_cost


def test_pow_slots_default_to_the_cpu_count_capped_at_two(monkeypatch):
    for cpus, expected in ((1, 1), (2, 2), (16, 2), (None, 1)):
        monkeypatch.setattr(os, "cpu_count", lambda c=cpus: c)
        assert Settings().pow_slots == expected


def test_pow_slots_can_be_set_from_the_environment(monkeypatch):
    monkeypatch.setenv("SURVEY_POW_SLOTS", "1")
    assert Settings.from_env().pow_slots == 1
