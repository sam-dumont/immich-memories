from app.ratelimit import RateLimiter


def test_bucket_refills_over_time():
    now = [0.0]
    limiter = RateLimiter(2, 60.0, clock=lambda: now[0])
    assert [limiter.allow("192.0.2.1") for _ in range(3)] == [True, True, False]
    now[0] += 1.0
    assert limiter.allow("192.0.2.1")


def test_clients_have_separate_buckets_and_idle_ones_are_dropped():
    now = [0.0]
    limiter = RateLimiter(1, 1.0, clock=lambda: now[0])
    assert limiter.allow("198.51.100.1") and limiter.allow("203.0.113.1")
    now[0] += 10_000.0
    limiter.allow("192.0.2.1")
    assert len(limiter._buckets) == 1


def test_ipv6_addresses_in_one_64_share_a_bucket():
    limiter = RateLimiter(1, 0.01, clock=lambda: 0.0)
    assert limiter.allow("2001:db8:0:7::1")
    assert not limiter.allow("2001:db8:0:7:dead:beef:cafe:1")
    assert limiter.allow("2001:db8:0:8::1")  # the next /64 is another client


def test_ipv4_stays_per_address_and_mapped_ipv6_is_the_ipv4():
    limiter = RateLimiter(1, 0.01, clock=lambda: 0.0)
    assert limiter.allow("192.0.2.1")
    assert limiter.allow("192.0.2.2")
    assert not limiter.allow("::ffff:192.0.2.1")
    assert not limiter.allow("192.0.2.1")


def test_a_full_table_evicts_the_least_recently_used_instead_of_refusing():
    now = [0.0]
    limiter = RateLimiter(5, 60.0, clock=lambda: now[0], max_entries=3)
    assert [limiter.allow(f"192.0.2.{i}") for i in range(3)] == [True] * 3
    assert limiter.allow("192.0.2.1")  # touched: now the most recent
    assert limiter.allow("192.0.2.9")  # new client, table full: the oldest (.0) goes
    assert len(limiter._buckets) == 3
    assert limiter.allow("192.0.2.9")


def test_a_flood_of_distinct_prefixes_never_locks_out_a_fresh_client():
    limiter = RateLimiter(5, 60.0, clock=lambda: 0.0, max_entries=100)
    for i in range(1000):
        limiter.allow(f"2001:db8:{i:x}::1")
    assert len(limiter._buckets) == 100
    assert limiter.allow("198.51.100.7")
    assert limiter.allow("2001:db9:ffff:ffff::1")  # another /32 (the flooded one is rate limited)


def count_allowed(limiter, clients):
    return sum(limiter.allow(c) for c in clients)


def test_one_ipv6_48_cannot_rotate_its_65536_64s_past_the_aggregate_bucket():
    limiter = RateLimiter(5, 0.01, clock=lambda: 0.0)
    got = count_allowed(limiter, (f"2001:db8:1:{i:x}::1" for i in range(2000)))
    assert 0 < got <= 5 * 8  # the /48 bucket, not 2000 fresh /64 buckets
    assert limiter.allow("2001:db8:2::1")  # another /48 is another client


def test_one_ipv6_56_has_its_own_smaller_aggregate_bucket():
    limiter = RateLimiter(5, 0.01, clock=lambda: 0.0)
    got = count_allowed(limiter, (f"2001:db8:1:{i:x}::1" for i in range(256)))
    assert 0 < got <= 5 * 4
    assert limiter.allow("2001:db8:1:100::1")  # next /56, same /48: still under the /48 bucket


def test_one_ipv4_24_cannot_rotate_its_addresses_past_the_aggregate_bucket():
    limiter = RateLimiter(5, 0.01, clock=lambda: 0.0)
    got = count_allowed(limiter, (f"192.0.2.{i}" for i in range(256)))
    assert 0 < got <= 5 * 8
    assert limiter.allow("192.0.3.1")
    assert not limiter.allow("::ffff:192.0.2.1")  # a mapped address counts as its IPv4


def test_a_refused_client_does_not_drain_the_aggregate_for_its_neighbours():
    limiter = RateLimiter(2, 0.01, clock=lambda: 0.0)
    assert [limiter.allow("192.0.2.1") for _ in range(10)].count(True) == 2
    assert limiter.allow("192.0.2.2")  # the /24 bucket (16) still has room


def test_aggregate_tables_are_bounded_too():
    limiter = RateLimiter(5, 60.0, clock=lambda: 0.0, max_entries=50, max_block_entries=20)
    for i in range(500):
        limiter.allow(f"2001:db8:{i:x}::1")
        limiter.allow(f"10.{i % 250}.{i // 250}.1")
    assert all(len(t) <= 20 for t in limiter.block_tables())
