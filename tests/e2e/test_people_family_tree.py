"""Settings > People: the family tree, drawn in the browser from the confirmed relationships.

The fixture household is drawn for real: couples side by side, children under their parents,
the sibling group whose parents aren't in the tree under a dashed bracket, and the friends left
out and counted. A person opens their card; a dotted suggestion's tick records it; the SVG and
PNG are made in the browser, and nothing is asked of any server but the app's own.
"""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import Page, expect

from immich_memories.people.companion import load_document
from immich_memories.people.transfer import import_document
from tests.e2e.family_tree_household import household, messy, person_id, two_families

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("roster_restored")]


def _person(page: Page, name: str):
    return page.get_by_test_id("tree-person").filter(has=page.locator("title", has_text=name))


def _centre(page: Page, name: str) -> tuple[float, float]:
    box = _person(page, name).locator("circle").first.bounding_box()
    assert box is not None, name
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def _open_tree(page: Page, launch_app_url: str, launch_workspace, document=None, drawn=9):
    import_document(launch_workspace.store(), document or household(), replace=True)
    page.goto(f"{launch_app_url}/settings/people", wait_until="domcontentloaded", timeout=30_000)
    tree = page.get_by_role("region", name="Family tree")
    tree.get_by_role("button", name="Draw the family tree").click()
    expect(tree.get_by_test_id("tree-person")).to_have_count(drawn, timeout=30_000)
    return tree


def _numbers(path: str) -> list[float]:
    return [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", path)]


Segment = tuple[float, float, float, float]


def _segments(path: str) -> list[Segment]:
    """The straight pieces of a path drawn with M, H and V only, as (x1, y1, x2, y2)."""
    pieces, x, y = [], 0.0, 0.0
    for command, value in re.findall(r"([MHV])([-\d.,]+)", path):
        if command == "M":
            x, y = map(float, value.split(","))
        elif command == "H":
            pieces.append((x, y, float(value), y))
            x = float(value)
        else:
            pieces.append((x, y, x, float(value)))
            y = float(value)
    return pieces


def _cross(a: Segment, b: Segment) -> bool:
    """A level piece and an upright one passing through each other; meeting at an end is a join."""
    for flat, upright in ((a, b), (b, a)):
        if flat[1] == flat[3] and upright[0] == upright[2] and flat[0] != flat[2]:
            left, right = sorted((flat[0], flat[2]))
            low, high = sorted((upright[1], upright[3]))
            if left < upright[0] < right and low < flat[1] < high:
                return True
    return False


def _paths(tree, selector: str) -> list[str]:
    return tree.locator(selector).evaluate_all("ps => ps.map(p => p.getAttribute('d'))")


@pytest.mark.feature("web.people-family-tree")
def test_the_household_is_drawn_as_a_tree_with_couples_children_and_a_sibling_group(
    page: Page, launch_app_url: str, launch_workspace, tmp_path: Path
) -> None:
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url))
    tree = _open_tree(page, launch_app_url, launch_workspace)

    expect(tree.get_by_test_id("tree-couple")).to_have_count(2)
    expect(tree.get_by_test_id("tree-left-out")).to_have_text(
        "2 people with no family link are left out."
    )
    expect(tree.locator("[data-testid='tree-knot'][data-dashed='true']")).to_have_count(1)
    expect(tree.locator("[data-testid='tree-child'][data-dashed='true']")).to_have_count(2)
    expect(tree.locator("[data-owner='true']")).to_have_count(1)
    expect(_person(page, "Robin")).to_have_attribute("data-owner", "true")
    expect(_person(page, "Mo").get_by_test_id("tree-no-birth-year")).to_have_count(1)
    # Every face the fake Immich has is drawn: the image is not hidden by a failed load.
    page.wait_for_function(
        "() => [...document.querySelectorAll('[data-testid=tree-person] image')]"
        ".every(i => i.style.visibility !== 'hidden')"
    )
    # Rows are generations; Kit sits under Robin and Charlie's knot, within a person of it.
    (_, pat_y), (robin_x, robin_y) = _centre(page, "Pat"), _centre(page, "Robin")
    (charlie_x, charlie_y), (kit_x, kit_y) = _centre(page, "Charlie"), _centre(page, "Kit")
    assert pat_y < robin_y == charlie_y < kit_y
    assert abs(kit_x - (robin_x + charlie_x) / 2) < abs(robin_x - charlie_x)
    tree.screenshot(path=str(tmp_path / "family-tree.png"))
    assert (tmp_path / "family-tree.png").stat().st_size > 10_000

    _person(page, "Charlie").click()
    card = page.locator(f"#person-{person_id('Charlie')}")
    expect(card).to_be_focused()
    expect(page.get_by_label("Find a name")).to_have_value("Charlie")

    origin = urlsplit(launch_app_url).netloc
    assert {urlsplit(url).netloc for url in asked if url.startswith("http")} == {origin}

    # On a phone the tree scrolls inside its own box; the page never scrolls sideways.
    page.set_viewport_size({"width": 390, "height": 844})
    expect(tree.get_by_test_id("tree-person").first).to_be_attached()
    assert page.evaluate("() => document.documentElement.scrollWidth") <= 390
    box = tree.bounding_box()
    assert box is not None and box["x"] + box["width"] <= 390


@pytest.mark.feature("web.people-family-tree")
def test_a_dotted_suggestion_is_confirmed_from_the_tree(
    page: Page, launch_app_url: str, launch_workspace
) -> None:
    tree = _open_tree(page, launch_app_url, launch_workspace)
    expect(tree.get_by_test_id("tree-suggestion")).to_have_count(1)

    def places() -> dict[str, tuple[float, float]]:
        box = tree.locator("svg[role='group']").bounding_box()
        assert box is not None
        return {
            name: (x - box["x"], y - box["y"])
            for name in ("Kit", "Remy", "Charlie", "Robin")
            for x, y in [_centre(page, name)]
        }

    before = places()
    tree.get_by_role("button", name="Confirm that Charlie is parent of Remy").click()

    expect(tree.get_by_test_id("tree-suggestion")).to_have_count(0, timeout=15_000)
    # Confirming turns the dotted leg solid; nobody moves.
    expect(tree.get_by_test_id("tree-child")).to_have_count(7)
    assert places() == before
    charlie = next(
        p for p in load_document(launch_workspace.store())["people"] if p["name"] == "Charlie"
    )
    assert {"parent-of", person_id("Remy")} <= {
        value for link in charlie["confirmed"]["links"] for value in (link["kind"], link["with"])
    }


@pytest.mark.feature("web.people-family-tree")
def test_the_tree_is_saved_as_svg_and_png_made_in_the_browser(
    page: Page, launch_app_url: str, launch_workspace
) -> None:
    tree = _open_tree(page, launch_app_url, launch_workspace)
    page.wait_for_load_state("networkidle")
    asked: list[str] = []
    page.on("request", lambda request: asked.append(f"{request.method} {request.url}"))

    with page.expect_download() as svg_download:
        tree.get_by_role("button", name="Save as SVG").click()
    svg = Path(svg_download.value.path()).read_text()
    with page.expect_download() as png_download:
        tree.get_by_role("button", name="Save as PNG").click()
    png = Path(png_download.value.path()).read_bytes()

    assert svg_download.value.suggested_filename == "family-tree.svg"
    assert svg.startswith("<svg") and "Robin" in svg
    assert "data:image/jpeg;base64," in svg, "the faces travel inside the file"
    assert "oklch" not in svg, "colours any SVG reader can draw"
    # A suggestion stays dotted in the file, so Remy still hangs from his couple; no ticks.
    assert "tree-confirm" not in svg and svg.count('data-testid="tree-suggestion"') == 1
    assert png.startswith(b"\x89PNG") and len(png) > 10_000
    # Making the files asks only for the faces, from the app's own server; nothing is sent.
    origin = urlsplit(launch_app_url).netloc
    assert all(
        line.startswith("GET ") and urlsplit(line[4:]).netloc in {origin, ""} for line in asked
    ), asked


@pytest.mark.feature("web.people-family-tree")
def test_two_families_joined_by_a_couple_hang_their_children_from_separate_lines(
    page: Page, launch_app_url: str, launch_workspace, tmp_path: Path
) -> None:
    page.set_viewport_size({"width": 2000, "height": 1100})
    tree = _open_tree(page, launch_app_url, launch_workspace, two_families(), drawn=21)

    # A family line is `M knot V bar M left,bar H right`; a child's is `M x,bar V face`.
    bars = [
        (y, left, right)
        for _, _, y, left, _, right in map(
            _numbers,
            tree.get_by_test_id("tree-family").evaluate_all(
                "ps => ps.map(p => p.getAttribute('d'))"
            ),
        )
    ]
    for index, (y, left, right) in enumerate(bars):
        for other_y, other_left, other_right in bars[index + 1 :]:
            assert y != other_y or right < other_left or other_right < left, bars
    drops = tree.get_by_test_id("tree-child").evaluate_all("ps => ps.map(p => p.getAttribute('d'))")
    for x, top, _ in map(_numbers, drops):
        meets = [bar for bar in bars if bar[0] == top and bar[1] <= x <= bar[2]]
        assert len(meets) == 1, (x, top, meets)
    # A knot for every couple and partnered single parent; a lone parent's line leaves from under
    # the name, with no knot.
    expect(tree.locator("[data-testid='tree-knot']")).to_have_count(len(bars) - 2)
    # The saved PNG is the same drawing, whole: the lines stay apart there too.
    with page.expect_download() as png:
        tree.get_by_role("button", name="Save as PNG").click()
    png.value.save_as(tmp_path / "two-families.png")
    assert (tmp_path / "two-families.png").read_bytes().startswith(b"\x89PNG")


@pytest.mark.feature("web.people-family-tree")
def test_the_household_reads_as_a_clean_tree_its_suggestion_on_the_line_it_would_become(
    page: Page, launch_app_url: str, launch_workspace
) -> None:
    tree = _open_tree(page, launch_app_url, launch_workspace)

    solid = [
        piece
        for d in _paths(tree, "path[data-testid^='tree-']:not([data-testid='tree-suggestion'])")
        for piece in _segments(d)
    ]
    assert not [(a, b) for a in solid for b in solid if _cross(a, b)], "no tree line crosses"
    # Nico hangs straight under Sasha; nobody hangs from a stub.
    singles = [
        _numbers(d) for d in _paths(tree, "[data-testid='tree-family']") if d.count("H") == 1
    ]
    assert any(n[0] == n[3] == n[5] for n in singles)
    expect(tree.get_by_test_id("tree-stub")).to_have_count(0)
    # Charlie and Mo's unknown parent: the dashed knot sits on their dashed bracket.
    dashed = tree.locator("[data-testid='tree-knot'][data-dashed='true']")
    bracket = _numbers(_paths(tree, "[data-testid='tree-family'][data-dashed='true']")[0])
    assert float(dashed.get_attribute("cy") or 0) == bracket[2]

    # Remy stands with Kit under the Charlie and Robin knot; only his own leg is dotted, the
    # tick on it, and nothing runs sideways between the children.
    (remy_x, _), (charlie_x, _), (robin_x, _) = (
        _centre(page, name) for name in ("Remy", "Charlie", "Robin")
    )
    box = tree.locator("svg[role='group']").bounding_box()
    assert box is not None
    left = float((tree.locator("svg[role='group']").get_attribute("viewBox") or "0").split()[0])
    knot_x = (charlie_x + robin_x) / 2 - box["x"] + left
    couple_line = next(
        _numbers(d)
        for d in _paths(tree, "[data-testid='tree-family']")
        if abs(_numbers(d)[0] - knot_x) < 1
    )
    (suggestion,) = _paths(tree, "[data-testid='tree-suggestion']")
    (leg,) = _segments(suggestion)
    assert leg[0] == leg[2] and abs(leg[0] - (remy_x - box["x"] + left)) < 1, suggestion
    assert leg[1] == couple_line[2] and couple_line[3] <= leg[0] <= couple_line[5], couple_line
    assert not [(leg, piece) for piece in solid if _cross(leg, piece)]
    tick = tree.get_by_test_id("tree-confirm").locator("circle")
    x, y = float(tick.get_attribute("cx") or 0), float(tick.get_attribute("cy") or 0)
    assert x == leg[0] and leg[1] < y < leg[3]

    # The drawing sits in the middle of its panel.
    svg = tree.locator("svg[role='group']")
    margins = svg.evaluate(
        """svg => {
          const box = svg.getBBox();
          const [left, , width] = svg.getAttribute('viewBox').split(' ').map(Number);
          return [box.x - left, left + width - (box.x + box.width)];
        }"""
    )
    assert abs(margins[0] - margins[1]) < 2, margins


@pytest.mark.feature("web.people-family-tree")
@pytest.mark.parametrize("width", [1440, 390], ids=["desktop", "phone"])
def test_a_tree_wider_than_its_panel_is_never_cut_off(
    page: Page, launch_app_url: str, launch_workspace, width: int
) -> None:
    page.set_viewport_size({"width": width, "height": 900})
    document, drawn = messy()
    tree = _open_tree(page, launch_app_url, launch_workspace, document, drawn=drawn)
    page.wait_for_load_state("networkidle")
    svg = tree.locator("svg[role='group']")

    # Every face, name, line, knot and tick lies inside the drawing's own frame.
    outside = svg.evaluate(
        """svg => {
          const frame = svg.getBoundingClientRect();
          return [...svg.querySelectorAll('circle, path, text, image')]
            .filter((el) => !el.closest('defs'))
            .flatMap((el) => {
              const b = el.getBoundingClientRect();
              const inside = b.left >= frame.left - 1 && b.top >= frame.top - 1
                && b.right <= frame.right + 1 && b.bottom <= frame.bottom + 1;
              return inside ? [] : [el.outerHTML.slice(0, 80)];
            });
        }"""
    )
    assert outside == []
    # The frame is shrunk to the panel, not below a size names stay readable at; past that the
    # panel scrolls sideways, with a scrollbar that shows, from the owner's circle.
    sizes = svg.evaluate(
        """svg => {
          const box = svg.parentElement;
          const [, , w] = svg.getAttribute('viewBox').split(' ').map(Number);
          return {
            scale: svg.getBoundingClientRect().width / w,
            room: box.clientWidth,
            scrolls: box.scrollWidth > box.clientWidth,
            content: box.scrollWidth,
            drawn: svg.getBoundingClientRect().width,
            // Headless browsers hide scrollbars; what counts is that the panel styles one,
            // which a desktop browser then shows even where it hides them until you scroll.
            bar: [...document.styleSheets].flatMap((sheet) => [...sheet.cssRules])
              .some((rule) => (rule.selectorText || '').split(',').some((one) =>
                one.includes('::-webkit-scrollbar-thumb')
                && box.matches(one.replace('::-webkit-scrollbar-thumb', '').trim()))),
          };
        }"""
    )
    assert sizes["scale"] >= 0.7 - 1e-3, sizes
    assert sizes["content"] >= sizes["drawn"] - 1, "the whole drawing is in the scrollable area"
    if sizes["scrolls"]:
        assert sizes["bar"], "a scrollbar the reader can see"
        owner = tree.locator("[data-owner='true'] circle").first.bounding_box()
        panel = svg.locator("xpath=..").bounding_box()
        assert owner and panel
        assert (
            panel["x"] <= owner["x"] and owner["x"] + owner["width"] <= panel["x"] + panel["width"]
        )
    else:
        assert sizes["drawn"] <= sizes["room"] + 1
    assert page.evaluate("() => document.documentElement.scrollWidth") <= width

    # The saved file is the whole tree at full size, whatever the panel shows.
    with page.expect_download() as download:
        tree.get_by_role("button", name="Save as SVG").click()
    saved = Path(download.value.path()).read_text()
    frame = svg.get_attribute("viewBox") or ""
    _, _, frame_width, frame_height = frame.split(" ")
    assert f'viewBox="{frame}"' in saved
    assert f'width="{frame_width}"' in saved and f'height="{frame_height}"' in saved
