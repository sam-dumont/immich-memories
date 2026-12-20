"""What the page, the README and the example manifest say must match what the code does."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from app.config import Settings

SURVEY = Path(__file__).resolve().parent.parent
PAGE = (SURVEY / "static" / "index.html").read_text()
README = (SURVEY / "README.md").read_text()
EXAMPLE = (SURVEY / "deploy" / "app.example.yaml").read_text()
DOCKERFILE = (SURVEY / "deploy" / "Dockerfile").read_text()


def flat(text: str) -> str:
    return " ".join(text.split())


# M3, M4: the privacy text says what is kept, for how long, and where


# What the page keeps in memory is said in the same facts everywhere it is said.
MEMORY_FACTS = (
    "salted hash of your address (IPv4) or /64 (IPv6)",
    "and of its wider network blocks, for 10 to 15 minutes after your last request",
    "salted hash of your network block",
    "count of submissions until midnight UTC",
    "could recover addresses from these hashes",
)


def test_the_page_says_what_is_kept_about_the_address_and_for_how_long():
    page = flat(PAGE)
    for fact in MEMORY_FACTS:
        assert fact in page, fact
    assert "not your address" not in page
    assert "never stores or logs it" in page


def test_the_thank_you_screen_repeats_the_memory_facts():
    thanks = flat(PAGE.split('id="step-thanks"')[1].split("</section>")[0])
    assert "10 to 15 minutes" in thanks and "midnight UTC" in thanks and "count" in thanks


def test_the_page_names_the_spent_challenge_record_and_its_lifetime():
    page = flat(PAGE)
    assert "anti-bot check was used" in page
    assert "90 minutes" in page
    assert "isn't linked to your answers" in page


def test_the_page_says_the_reverse_proxy_may_log_errors():
    assert "reverse proxy" in flat(PAGE) and "may log errors" in flat(PAGE)


def test_the_thank_you_screen_no_longer_claims_nothing_else_was_kept():
    assert "Nothing else was kept" not in PAGE
    thanks = flat(PAGE.split('id="step-thanks"')[1].split("</section>")[0])
    assert "anti-bot record" in thanks and "90 minutes" in thanks


def test_the_readme_privacy_section_agrees():
    privacy = flat(README.split("## Privacy")[1].split("## Security")[0])
    for fact in MEMORY_FACTS:
        assert fact in privacy, fact
    assert "reverse proxy" in privacy and "errors" in privacy
    assert "never written anywhere" not in privacy
    assert "(not the address)" not in privacy and "in the same words" not in privacy


def test_the_readme_does_not_claim_the_salt_hides_addresses_from_a_memory_dump():
    privacy = flat(README.split("## Privacy")[1].split("## Security")[0])
    assert "cannot be matched to addresses" not in privacy
    assert "same process" in privacy or "same memory" in privacy  # says why it is no protection


def test_the_readme_says_when_nothing_can_be_created_in_public():
    assert "PostgreSQL 15" in README and "CREATE" in README


# H1 and friends: the numbers in the README are the defaults


def test_the_readme_quotes_the_real_defaults():
    settings = Settings()
    assert f"all clients together (default {settings.daily_cap})" in README
    assert (
        "SURVEY_DAILY_CAP" in README
        and "(default 200)" not in README.split("SURVEY_DAILY_CAP")[1][:200]
    )
    assert "SURVEY_DAILY_PER_V6_32" in README and "SURVEY_POW_SLOTS" in README


def test_the_example_manifest_uses_the_real_defaults():
    assert (
        'value: "2000"' in EXAMPLE
        and 'value: "200"\n            - name: SURVEY_DAILY_PER' not in EXAMPLE
    )


# H2: the advice may not make the client address spoofable


def test_the_docs_do_not_pair_local_traffic_policy_with_use_forwarded_headers():
    for text in (README, EXAMPLE):
        for paragraph in re.split(r"\n\s*\n", text):
            if "externalTrafficPolicy: Local" in paragraph and "use-forwarded-headers" in paragraph:
                lowered = flat(paragraph).lower()
                assert "do not" in lowered or "never" in lowered or "leave" in lowered, paragraph


def test_the_docs_say_when_forwarded_headers_are_safe():
    for text in (README, EXAMPLE):
        flattened = flat(text)
        assert "proxy-real-ip-cidr" in flattened
        assert "trustedIPs" in flattened


# M1, M2


def test_the_liveness_probe_is_a_tcp_check_and_the_service_is_cluster_only():
    assert re.search(r"livenessProbe:\s*\n\s*tcpSocket:", EXAMPLE)
    assert "type: ClusterIP" in EXAMPLE


def test_uvicorn_is_documented_as_never_directly_exposed():
    assert "never expose" in flat(README).lower()
    assert "never expose" in flat(DOCKERFILE).lower()


# The proxy error log (M4)


@pytest.mark.parametrize("needle", ["crit", "traefik", "ingress-nginx", "error-log-level"])
def test_the_example_shows_how_to_keep_the_proxy_error_log_free_of_addresses(needle):
    assert needle in EXAMPLE.lower()


# The metrics port: every reason is explained, and the example keeps the port off the public path


def test_the_readme_explains_every_metric_reason_and_scope():
    from app.metrics import Reason, Scope

    metrics = flat(README.split("## Metrics")[1].split("\n## ")[0])
    for name in (*Reason, *Scope):
        assert f"`{name.value}`" in metrics, name
    for series in ("survey_refusals_total", "survey_answers_stored_total"):
        assert series in metrics
    assert "survey_challenges_issued_total" in metrics
    assert (
        "never be routed publicly" in metrics.lower() or "never routed publicly" in metrics.lower()
    )
    assert f"(default {Settings.from_env().metrics_port})" in flat(README)


def test_the_example_keeps_the_metrics_port_off_the_public_service_and_the_ingress():
    assert "name: metrics" in EXAMPLE and "containerPort: 9100" in EXAMPLE
    service = EXAMPLE.split("kind: Service\n")[1].split("\n---")[0]
    assert "9100" not in service and "metrics" not in service
    ingress = EXAMPLE.split("kind: Ingress\n")[1]
    assert "9100" not in ingress and "metrics" not in ingress.split("spec:")[1]
    policy = EXAMPLE.split("name: survey-metrics")[1].split("\n---")[0]
    assert "port: 9100" in policy and "monitoring" in policy


def test_the_privacy_section_says_refusals_are_counted_without_addresses():
    privacy = flat(README.split("## Privacy")[1].split("## Security")[0])
    assert "counts refusals by reason" in privacy and "no addresses" in privacy
