"""A release run must resume an interrupted publication, not advance past it.

The release workflow pushes the version tag before GitHub Release creation; a
failure in between leaves a tag with no release. #1010: the next run must
publish that exact version again. "Tag exists" is not evidence that a release
completed.
"""

import subprocess

import pytest
from scripts import release_analyze
from scripts.release_analyze import (
    Decision,
    decide,
    format_outputs,
    line_of,
    moving_tags,
    published_baseline,
    release_lines,
    sort_version_tags,
)


def _released(*tags: str):
    released = set(tags)
    return lambda tag: tag in released


def test_a_stranded_tag_is_resumed_with_the_same_version():
    """Failure after the tag push, before the GitHub Release: retry that version."""
    decision = decide(
        tags=["v0.101.0", "v0.100.8"],
        release_exists=_released("v0.100.8"),
        merged_branches="fix/…: merge fix",
        commit_bodies="fix(security): something\n",
        force_version=None,
    )
    assert decision == Decision(
        should_release=True,
        next_version="0.101.0",
        release_type="patch",
        resumed=True,
        previous_tag="v0.100.8",
    )


def test_a_stranded_tag_is_resumed_even_with_no_commits_after_the_baseline():
    """No releasable commits since the baseline must not read as nothing to do."""
    decision = decide(
        tags=["v0.101.0", "v0.100.8"],
        release_exists=_released("v0.100.8"),
        merged_branches="",
        commit_bodies="",
    )
    assert decision.should_release is True
    assert decision.next_version == "0.101.0"
    assert decision.resumed is True


def test_a_completed_version_reruns_as_a_no_op():
    decision = decide(
        tags=["v0.101.0"],
        release_exists=_released("v0.101.0"),
        merged_branches="",
        commit_bodies="",
    )
    assert decision.should_release is False


def test_a_fresh_release_still_bumps_from_the_published_baseline():
    decision = decide(
        tags=["v0.100.8"],
        release_exists=_released("v0.100.8"),
        merged_branches="",
        commit_bodies="feat(titles): new renderer\nfix(ui): a bug\n",
    )
    assert decision == Decision(
        should_release=True, next_version="0.101.0", release_type="minor", previous_tag="v0.100.8"
    )


def test_the_first_release_counts_the_whole_history():
    decision = decide(
        tags=[],
        release_exists=_released(),
        merged_branches="",
        commit_bodies="feat: the beginning\n",
    )
    assert decision.should_release is True
    assert decision.next_version == "0.1.0"


def test_force_version_overrides_a_fresh_bump_but_not_a_resume():
    forced = decide(
        tags=["v1.2.3"],
        release_exists=_released("v1.2.3"),
        merged_branches="",
        commit_bodies="fix: a bug\n",
        force_version="major",
    )
    assert forced.next_version == "2.0.0"

    resumed = decide(
        tags=["v1.2.4", "v1.2.3"],
        release_exists=_released("v1.2.3"),
        merged_branches="",
        commit_bodies="",
        force_version="major",
    )
    assert resumed.next_version == "1.2.4", "a stranded version is already chosen"


def test_the_breaking_change_footer_still_forces_a_major():
    decision = decide(
        tags=["v1.2.3"],
        release_exists=_released("v1.2.3"),
        merged_branches="",
        commit_bodies="fix(ui): a bug\n\nBREAKING CHANGE: config keys renamed\n",
    )
    assert decision.next_version == "2.0.0"


def test_outputs_carry_no_version_when_standing_down():
    assert format_outputs(Decision(should_release=False)) == {"should_release": "false"}
    outputs = format_outputs(
        Decision(should_release=True, next_version="0.101.0", release_type="patch")
    )
    assert outputs == {
        "should_release": "true",
        "next_version": "0.101.0",
        "release_type": "patch",
        "prerelease": "false",
        "previous_tag": "",
    }


def test_the_published_baseline_skips_unreleased_tags():
    assert published_baseline(["v0.101.0", "v0.100.8"], _released("v0.100.8")) == "v0.100.8"
    assert published_baseline(["v0.101.0"], _released("v0.101.0")) == "v0.101.0"
    assert published_baseline([], _released()) is None


def test_a_release_candidate_opens_a_series_from_the_stable_baseline():
    """The first candidate of a major takes -rc.1 on the forced core version."""
    decision = decide(
        tags=["v0.103.0"],
        release_exists=_released("v0.103.0"),
        merged_branches="",
        commit_bodies="fix: a bug\n",
        force_version="major",
        channel="rc",
    )
    assert decision == Decision(
        should_release=True,
        next_version="1.0.0-rc.1",
        release_type="major",
        previous_tag="v0.103.0",
        prerelease=True,
    )


def test_the_next_candidate_increments_the_open_series():
    """Candidates count up on the same core version, whatever the commits would bump."""
    decision = decide(
        tags=["v1.0.0-rc.1", "v0.103.0"],
        release_exists=_released("v1.0.0-rc.1", "v0.103.0"),
        merged_branches="",
        commit_bodies="feat: something\nfix: a bug\n",
        commits_since_latest="build(docker): repair the image\n",
        channel="rc",
    )
    assert decision.next_version == "1.0.0-rc.2"
    assert decision.release_type == "major"
    assert decision.prerelease is True
    assert decision.previous_tag == "v1.0.0-rc.1"


def test_a_candidate_with_nothing_new_since_the_last_one_stands_down():
    decision = decide(
        tags=["v1.0.0-rc.1", "v0.103.0"],
        release_exists=_released("v1.0.0-rc.1", "v0.103.0"),
        merged_branches="",
        commit_bodies="fix: a bug\n",
        commits_since_latest="",
        channel="rc",
    )
    assert decision.should_release is False


def test_a_stable_release_promotes_the_last_candidate():
    """The final ships what the candidates tested; notes span the whole series."""
    decision = decide(
        tags=["v1.0.0-rc.2", "v1.0.0-rc.1", "v0.103.0"],
        release_exists=_released("v1.0.0-rc.2", "v1.0.0-rc.1", "v0.103.0"),
        merged_branches="",
        commit_bodies="feat: something\n",
        commits_since_latest="docs: tidy the install page\n",
    )
    assert decision == Decision(
        should_release=True,
        next_version="1.0.0",
        release_type="major",
        previous_tag="v0.103.0",
    )


def test_a_stable_release_refuses_code_no_candidate_carried():
    decision = decide(
        tags=["v1.0.0-rc.1", "v0.103.0"],
        release_exists=_released("v1.0.0-rc.1", "v0.103.0"),
        merged_branches="",
        commit_bodies="feat: something\n",
        commits_since_latest="fix(render): late change\n",
    )
    assert decision.should_release is False
    assert "1.0.0-rc.2" in decision.note


def test_a_stranded_candidate_is_resumed_as_a_prerelease():
    decision = decide(
        tags=["v1.0.0-rc.1", "v0.103.0"],
        release_exists=_released("v0.103.0"),
        merged_branches="",
        commit_bodies="",
        channel="rc",
    )
    assert decision.next_version == "1.0.0-rc.1"
    assert decision.resumed is True
    assert decision.prerelease is True


def test_candidates_sort_below_their_final_version():
    """git's own version sort puts v1.0.0-rc.1 above v1.0.0; the baseline must not."""
    tags = sort_version_tags(["v1.0.0-rc.1", "v1.0.0", "v1.0.0-rc.10", "v1.0.0-rc.2", "v0.9.0"])
    assert tags == ["v1.0.0", "v1.0.0-rc.10", "v1.0.0-rc.2", "v1.0.0-rc.1", "v0.9.0"]


def test_app_only_dispatch_names_a_commit_without_requesting_a_release(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    result = subprocess.run(
        [sys.executable, str(Path("scripts/release_analyze.py").resolve()), "--app-only"],
        cwd=tmp_path,
        env={**os.environ, "GITHUB_SHA": "a" * 40},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["should_release=false", "next_version=0+g" + "a" * 40]


def test_the_retired_dev_channel_is_refused(monkeypatch, capsys):
    """The nightly build replaced the pre-tag rehearsal; nothing publishes 0.0.0-dev.N now."""
    import sys

    import pytest
    from scripts.release_analyze import main

    monkeypatch.setenv("GITHUB_RUN_ID", "12345")
    monkeypatch.setattr(sys, "argv", ["release_analyze.py", "--channel", "dev"])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    assert capsys.readouterr().out == ""


def test_old_rehearsal_tags_never_count_as_releases():
    assert sort_version_tags(["v0.0.0-dev.12345", "v1.0.0-rc.1", "v0.103.0"]) == [
        "v1.0.0-rc.1",
        "v0.103.0",
    ]


# While 7.2 gets patches from release/7.2.x, main works on 7.3. Each has its own tags to continue.
_OF_7_2 = ["v7.1.2", *(f"v7.2.0-rc.{n}" for n in range(1, 7))]


def _run(tags: list[str], *, branch: str = "main", new: str = "fix: a bug\n", **choice) -> Decision:
    line = branch.removeprefix("release/").removesuffix(".x") if branch != "main" else None
    return decide(
        tags=tags,
        release_exists=_released(*tags),
        merged_branches="",
        commit_bodies=new,
        commits_since_latest=new,
        line=line,
        branch_lines=frozenset({"7.1", "7.2"}),
        **choice,
    )


@pytest.mark.parametrize("bump", ["auto", "patch", "minor"])
def test_main_never_makes_a_candidate_of_a_line_that_has_its_own_branch(bump):
    decision = _run(_OF_7_2, channel="rc", force_version=bump, new="feat: a wall\n")

    assert decision.should_release is False
    assert "release/7." in decision.note


def test_main_opens_the_next_line_once_the_branch_published_its_final():
    decision = _run([*_OF_7_2, "v7.2.0"], channel="rc", force_version="minor")

    assert decision.next_version == "7.3.0-rc.1"
    assert decision.previous_tag == "v7.2.0"


def test_main_does_not_publish_a_patch_of_a_line_that_has_its_own_branch():
    decision = _run([*_OF_7_2, "v7.2.0"], force_version="patch")

    assert decision.should_release is False
    assert "release/7.2.x" in decision.note


def test_the_branch_continues_its_candidates_and_promotes_the_last():
    following = _run(_OF_7_2, branch="release/7.2.x", channel="rc")
    final = _run(_OF_7_2, branch="release/7.2.x", new="docs: a page\n")

    assert following.next_version == "7.2.0-rc.7"
    assert (final.next_version, final.previous_tag) == ("7.2.0", "v7.1.2")


def test_a_patch_comes_out_of_the_branch_while_the_next_minor_has_a_candidate_open():
    tags = [*_OF_7_2, "v7.2.0", "v7.3.0-rc.1"]

    decision = _run(tags, branch="release/7.2.x", force_version="patch")

    assert (decision.next_version, decision.previous_tag) == ("7.2.1", "v7.2.0")
    assert decision.prerelease is False


def test_a_patch_in_between_leaves_mains_candidates_where_they_were():
    tags = [*_OF_7_2, "v7.2.0", "v7.3.0-rc.1", "v7.2.1"]

    assert _run(tags, channel="rc").next_version == "7.3.0-rc.2"
    final = _run(tags, new="docs: a page\n")
    assert (final.next_version, final.previous_tag) == ("7.3.0", "v7.2.1")


@pytest.mark.parametrize("bump", ["minor", "major"])
@pytest.mark.parametrize("channel", ["rc", "stable"])
def test_a_branch_makes_no_version_of_another_line(bump, channel):
    tags = [*_OF_7_2, "v7.2.0"]

    decision = _run(tags, branch="release/7.2.x", channel=channel, force_version=bump)

    assert decision.should_release is False
    assert "force_version=patch" in decision.note


def test_an_interrupted_release_is_resumed_only_where_it_started():
    tags = [*_OF_7_2, "v7.2.0", "v7.3.0-rc.1", "v7.2.1"]

    def run(line: str | None) -> Decision:
        return decide(
            tags=tags,
            release_exists=_released(*tags[:-1]),
            merged_branches="",
            commit_bodies="fix: a bug\n",
            channel="stable" if line else "rc",
            line=line,
            branch_lines=frozenset({"7.2"}),
        )

    assert (run("7.2").next_version, run("7.2").resumed) == ("7.2.1", True)
    assert (run(None).next_version, run(None).resumed) == ("7.3.0-rc.2", False)


@pytest.fixture
def clone(tmp_path, monkeypatch):
    """A clone whose origin has main and a release/7.2.x with a commit of its own."""
    for name in ("GITHUB_REF_NAME", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)

    def git(*args: str) -> None:
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run(
            ["git", *identity, "-c", "core.hooksPath=/dev/null", *args],
            cwd=tmp_path,
            check=True,
            capture_output=True,
        )

    git("init", "-q", "-b", "main")
    git("commit", "-qm", "feat: the start", "--allow-empty")
    git("checkout", "-qb", "release/7.2.x")
    git("commit", "-qm", "fix: for the patch", "--allow-empty")
    git("checkout", "-q", "main")
    git("commit", "-qm", "feat: the next minor", "--allow-empty")
    for branch in ("main", "release/7.2.x"):
        git("update-ref", f"refs/remotes/origin/{branch}", branch)
    return git


def test_a_checkout_knows_the_line_it_works_on(clone, tmp_path, monkeypatch):
    assert release_lines(tmp_path) == frozenset({"7.2"})
    assert line_of(tmp_path) is None

    clone("checkout", "-qb", "fix/for-the-patch", "release/7.2.x")
    clone("commit", "-qm", "fix: more", "--allow-empty")
    assert line_of(tmp_path) == "7.2"

    monkeypatch.setenv("GITHUB_REF_NAME", "main")
    assert line_of(tmp_path) is None
    monkeypatch.setenv("GITHUB_REF_NAME", "release/7.2.x")
    assert line_of(tmp_path) == "7.2"


@pytest.mark.parametrize(
    ("version", "published", "latest", "beta"),
    [
        ("1.2.1", ["v1.2.0", "v1.3.0-rc.1"], True, False),
        ("1.3.0-rc.1", ["v1.2.0"], False, True),
        ("1.3.0-rc.2", ["v1.2.1", "v1.3.0-rc.1"], False, True),
        ("1.3.0-rc.10", ["v1.3.0-rc.9"], False, True),
        ("1.3.0", ["v1.2.1", "v1.3.0-rc.2"], True, True),
        ("1.2.2", ["v1.2.1", "v1.3.0-rc.2", "v1.3.0"], False, False),
        ("1.2.2-rc.1", ["v1.2.1", "v1.3.0-rc.2"], False, False),
        ("1.3.1", ["v1.3.0", "v1.4.0-rc.1"], True, False),
        # No candidate since the last final: whoever follows beta gets the final.
        ("1.2.1", ["v1.2.0", "v1.2.0-rc.9"], True, True),
        # A resumed release finds its own tag already there.
        ("1.2.1", ["v1.2.0", "v1.2.1"], True, True),
    ],
)
def test_the_rolling_tags_never_go_back(version, published, latest, beta):
    tags = [*published, "nightly", "models-v2", "v0.9.0-rehearsal.1"]

    assert moving_tags(version, tags) == {"moves_latest": latest, "moves_beta": beta}


def test_a_patch_from_its_branch_sees_the_later_lines(monkeypatch, tmp_path):
    """The branch's own tags stop at its line; what `latest` holds doesn't."""
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setattr("sys.argv", ["release_analyze.py", "--force-version", "patch"])
    # WHY: the checkout's tags and GitHub's releases are the script's two boundaries.
    monkeypatch.setattr(
        release_analyze,
        "_git",
        lambda *args: "v1.2.1\nv1.3.0-rc.1\nv1.3.0\n" if args[0] == "tag" else "fix: a thing\n",
    )
    monkeypatch.setattr(release_analyze, "_release_exists", lambda *_: True)
    monkeypatch.setattr(release_analyze, "line_of", lambda: "1.2")
    monkeypatch.setattr(release_analyze, "release_lines", lambda: frozenset({"1.2"}))

    assert release_analyze.main() == 0

    lines = output.read_text().splitlines()
    assert "next_version=1.2.2" in lines
    assert "moves_latest=false" in lines
    assert "moves_beta=false" in lines
