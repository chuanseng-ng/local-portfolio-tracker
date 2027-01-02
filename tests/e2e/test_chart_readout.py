"""The charts' readout in a browser: pointer, touch and keyboard. The rows are
invented (see test_history)."""

import datetime as dt
from contextlib import closing
from decimal import Decimal
from typing import Any

import pytest
from playwright.sync_api import Browser, Locator, Page, expect
from tests.conftest import today
from tests.e2e.conftest import DESKTOP, NARROW, Site, log_in
from tests.e2e.test_history import add_history

from repository import snapshots
from setup.db import connect

pytestmark = pytest.mark.e2e

# What the policy refuses is said by the page itself, whatever the console does.
_WATCH_POLICY = """
window.refused = [];
document.addEventListener("securitypolicyviolation",
    e => window.refused.push(e.violatedDirective + " " + e.blockedURI));
"""


@pytest.fixture
def history(page: Page, site: Site) -> Site:
    add_history(site)
    log_in(page, site)
    return site


def watch(page: Page) -> list[str]:
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "console",
        lambda m: errors.append(m.text) if m.type in ("error", "warning") else None,
    )
    page.add_init_script(_WATCH_POLICY)
    return errors


def refused(page: Page) -> list[str]:
    found: list[str] = page.evaluate("window.refused")
    return found


def at(plot: Locator, n: int, line: str = "chart-value") -> tuple[float, float]:
    """Where the nth plotted day is on the screen, half way down the plot."""
    plot.scroll_into_view_if_needed()
    points = plot.locator(f"polyline.{line}").get_attribute("points")
    box = plot.bounding_box()
    assert points
    assert box
    x = float(points.split()[n].split(",")[0])
    return box["x"] + x / 1000 * box["width"], box["y"] + box["height"] / 2


def place(element: Locator) -> list[int]:
    """Where it is in the page, and its size, however far the page is scrolled."""
    found: list[int] = element.evaluate(
        "e => [e.offsetLeft, e.offsetTop, e.offsetWidth, e.offsetHeight]"
    )
    return found


def amounts(row: Locator, *classes: str) -> list[str]:
    return [row.locator(f".{c} .amount-value").inner_text() for c in classes]


def table_row(page: Page, nth: int) -> tuple[str, list[str]]:
    """The nth newest row of the day table: its date and its figures."""
    row = page.locator(".day-row").nth(nth)
    date = " ".join(
        row.locator(f".date-{part}").inner_text() for part in ("day", "year")
    )
    return date, amounts(row, "day-value", "day-cost", "day-gain")


def expect_day(readout: Locator, row: tuple[str, list[str]]) -> None:
    day = readout.locator(".chart-readout-day")
    expect(day).to_be_visible()
    expect(day.locator(".readout-date")).to_have_text(row[0])
    assert amounts(day, "readout-value", "readout-cost", "readout-gain") == row[1]


def expect_at_rest(page: Page) -> None:
    readout = page.locator("[data-chart-readout]")
    expect(readout.locator(".chart-readout-hint")).to_be_visible()
    expect(readout.locator(".chart-readout-day")).to_be_hidden()
    # Asked of the attribute too: a line not yet placed has no width to see.
    expect(page.locator(".chart-cursor")).to_have_attribute("hidden", "")
    expect(page.locator(".chart-cursor")).to_be_hidden()


def test_the_pointer_reads_the_days_of_the_table(page: Page, history: Site) -> None:
    errors = watch(page)
    page.set_viewport_size(DESKTOP)
    page.goto(f"{history.url}/history?range=1m")
    plot = page.locator(".history-chart .chart-plot")
    readout = page.locator("[data-chart-readout]")
    expect(readout).to_be_visible()
    expect_at_rest(page)
    resting = place(readout)
    count = page.locator(".day-row").count()
    live = readout.locator("[aria-live]")

    for newest in (0, 1, 9, count - 1):
        row = table_row(page, newest)
        x, y = at(plot, count - 1 - newest)
        page.mouse.move(x + (-1 if newest == 0 else 1), y)
        expect_day(readout, row)
        # The marker is on the day, with a dot on each line.
        line = page.locator(".chart-cursor-line")
        points = plot.locator("polyline.chart-value").get_attribute("points")
        cost = plot.locator("polyline.chart-cost").get_attribute("points")
        assert points
        assert cost
        vx, vy = points.split()[count - 1 - newest].split(",")
        cy = cost.split()[count - 1 - newest].split(",")[1]
        expect(line).to_have_attribute("x1", vx)
        expect(line).to_have_attribute("x2", vx)
        expect(page.locator(".chart-cursor-value")).to_have_attribute(
            "d", f"M{vx},{vy}h0"
        )
        expect(page.locator(".chart-cursor-cost")).to_have_attribute(
            "d", f"M{vx},{cy}h0"
        )
        assert place(readout) == resting, "nothing jumps"
    expect(live).to_have_text("")  # a pointer does not chatter

    page.mouse.move(2, 2)
    expect_at_rest(page)
    assert refused(page) == []
    assert errors == []


def test_gain_and_loss_are_marked_as_elsewhere(page: Page, history: Site) -> None:
    page.goto(f"{history.url}/history?range=all")
    plot = page.locator(".history-chart .chart-plot")
    figure = page.locator(".chart-readout-day .readout-gain .figure-change")
    seen: set[str] = set()
    plot.focus()
    page.keyboard.press("Home")
    for _ in range(page.locator(".chart-days li").count()):
        way = (figure.get_attribute("class") or "").split()[-1]
        if way not in seen:
            seen.add(way)
            mark, sign, colour = {
                "gain": ("▲", "+", "rgb(11, 107, 58)"),
                "loss": ("▼", "−", "rgb(194, 47, 47)"),
            }[way]
            text = figure.inner_text()
            assert mark in text
            assert sign in text
            expect(figure).to_have_css("color", colour)
        if seen == {"gain", "loss"}:
            break
        page.keyboard.press("ArrowRight")
    assert seen == {"gain", "loss"}


def test_the_keyboard_reads_a_day_at_a_time(page: Page, history: Site) -> None:
    errors = watch(page)
    page.goto(f"{history.url}/history?range=1m")
    plot = page.get_by_role("img", name="Value and cost from")
    readout = page.locator("[data-chart-readout]")
    count = page.locator(".day-row").count()
    for _ in range(30):
        page.keyboard.press("Tab")
        if plot.evaluate("e => e === document.activeElement"):
            break
    expect(plot).to_be_focused()
    expect(plot).to_have_css("outline-style", "solid")
    expect_at_rest(page)
    scrolled = page.evaluate("scrollY")

    page.keyboard.press("ArrowLeft")  # from rest: the latest day
    expect_day(readout, table_row(page, 0))
    page.keyboard.press("ArrowLeft")
    expect_day(readout, table_row(page, 1))
    page.keyboard.press("Home")
    expect_day(readout, table_row(page, count - 1))
    page.keyboard.press("ArrowLeft")  # stays on the first
    expect_day(readout, table_row(page, count - 1))
    page.keyboard.press("ArrowRight")
    expect_day(readout, table_row(page, count - 2))
    page.keyboard.press("End")
    expect_day(readout, table_row(page, 0))
    page.keyboard.press("ArrowRight")
    expect_day(readout, table_row(page, 0))
    date, figures = table_row(page, 0)
    live = readout.locator("[aria-live=polite]")
    for part in (date, "Value", figures[0], "Cost", figures[1], figures[2]):
        expect(live).to_contain_text(part)
    assert page.evaluate("scrollY") == scrolled, "the keys do not scroll"

    page.keyboard.press("Escape")
    expect_at_rest(page)
    expect(live).to_have_text("")
    page.keyboard.press("End")
    page.keyboard.press("Tab")
    expect_at_rest(page)
    assert refused(page) == []
    assert errors == []


def test_hidden_amounts_stay_hidden_in_the_readout(page: Page, history: Site) -> None:
    page.goto(f"{history.url}/history?range=1m")
    page.get_by_role("button", name="Hide amounts").click()
    page.locator(".history-chart .chart-plot").focus()
    page.keyboard.press("End")
    readout = page.locator("[data-chart-readout]")
    day = readout.locator(".chart-readout-day")
    expect(day).to_be_visible()
    expect(day.locator(".amount-value:visible")).to_have_count(0)
    assert "S$" not in readout.inner_text()
    assert "S$" not in readout.aria_snapshot()


def drag(page: Page, start: tuple[float, float], end: tuple[float, float]) -> None:
    session = page.context.new_cdp_session(page)

    def send(kind: str, points: list[dict[str, float]]) -> None:
        session.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})

    send("touchStart", [{"x": start[0], "y": start[1]}])
    for step in range(1, 11):
        x = start[0] + (end[0] - start[0]) * step / 10
        y = start[1] + (end[1] - start[1]) * step / 10
        send("touchMove", [{"x": x, "y": y}])
    send("touchEnd", [])
    session.detach()


@pytest.fixture
def phone(browser: Browser, browser_context_args: dict[str, Any], site: Site) -> Any:
    add_history(site)
    options: dict[str, Any] = {"viewport": NARROW, "has_touch": True}
    context = browser.new_context(**{**browser_context_args, **options})
    page = context.new_page()
    log_in(page, site)
    yield page
    context.close()


def test_a_finger_drags_across_the_chart_at_360(phone: Page, site: Site) -> None:
    errors = watch(phone)
    phone.goto(f"{site.url}/history?range=1m")
    plot = phone.locator(".history-chart .chart-plot")
    readout = phone.locator("[data-chart-readout]")
    resting = place(readout)
    count = phone.locator(".day-row").count()
    expect(plot).to_have_css("touch-action", "pan-y")

    drag(phone, at(plot, 2), at(plot, count - 4))
    # The finger is off, and the day it left is still there to be read.
    expect_day(readout, table_row(phone, 3))
    assert place(readout) == resting
    assert phone.evaluate("document.documentElement.scrollWidth") <= 360
    # A touch elsewhere puts it away.
    phone.get_by_role("heading", name="History", level=1).tap()
    expect_at_rest(phone)

    # Up and down the page still scrolls, starting on the chart.
    x, y = at(plot, count // 2)
    before = phone.evaluate("scrollY")
    drag(phone, (x, y), (x, y - 200))
    for _ in range(40):  # the scroll is not over when the gesture is
        if phone.evaluate("scrollY") > before + 50:
            break
        phone.wait_for_timeout(50)
    assert phone.evaluate("scrollY") > before + 50
    expect_at_rest(phone)
    assert refused(phone) == []
    assert errors == []


def test_the_summary_chart_reads_the_same_days(page: Page, history: Site) -> None:
    errors = watch(page)
    page.set_viewport_size(DESKTOP)
    page.goto(f"{history.url}/history?range=1m")
    latest, before = table_row(page, 0), table_row(page, 1)

    page.goto(history.url + "/")
    plot = page.locator(".summary-chart .chart-plot")
    readout = page.locator("[data-chart-readout]")
    link = page.locator("a.summary-chart")
    expect_at_rest(page)
    resting = place(readout)
    total = page.locator(".chart-days li").count()

    x, y = at(plot, total - 1)
    page.mouse.move(x - 1, y)
    expect_day(readout, latest)
    first_date = page.locator(".chart-days li .readout-date").first.text_content()
    assert first_date
    x, y = at(plot, 0)
    page.mouse.move(x + 1, y)
    expect(readout.locator(".chart-readout-day .readout-date")).to_have_text(first_date)
    assert place(readout) == resting
    page.mouse.move(2, 2)
    expect_at_rest(page)

    link.focus()
    page.keyboard.press("End")
    expect_day(readout, latest)
    page.keyboard.press("ArrowLeft")
    shown = readout.locator(".chart-readout-day .readout-date").inner_text()
    assert shown != latest[0]
    assert shown == before[0]  # every day of the year is there to be read
    assert total >= 365
    page.keyboard.press("Home")
    expect(readout.locator(".chart-readout-day .readout-date")).to_have_text(first_date)
    page.keyboard.press("Escape")
    expect_at_rest(page)
    assert refused(page) == []
    assert errors == []

    # It is still a link: a click and Enter go to history.
    x, y = at(plot, 5)
    page.mouse.click(x, y)
    page.wait_for_url(f"{history.url}/history")


def test_dragging_the_summary_chart_does_not_follow_the_link(
    phone: Page, site: Site
) -> None:
    errors = watch(phone)
    phone.goto(site.url + "/")
    plot = phone.locator(".summary-chart .chart-plot")
    total = phone.locator(".chart-days li").count()
    drag(phone, at(plot, 3), at(plot, total - 1))
    expect(phone.locator(".chart-readout-day")).to_be_visible()
    latest = phone.locator(".chart-days li .readout-date").last.text_content()
    assert latest
    expect(phone.locator(".chart-readout-day .readout-date")).to_have_text(latest)
    phone.wait_for_load_state("networkidle")
    assert phone.url == site.url + "/"
    assert phone.evaluate("document.documentElement.scrollWidth") <= 360
    assert refused(phone) == []
    assert errors == []


def test_a_mouse_dragged_over_the_summary_chart_does_not_drag_the_link(
    page: Page, history: Site
) -> None:
    page.goto(history.url + "/")
    plot = page.locator(".summary-chart .chart-plot")
    start = at(plot, 3)
    page.mouse.move(*start)
    page.mouse.down()
    page.mouse.move(*at(plot, page.locator(".chart-days li").count() - 1), steps=5)
    latest = page.locator(".chart-days li .readout-date").last.text_content()
    assert latest
    expect(page.locator(".chart-readout-day .readout-date")).to_have_text(latest)


def test_a_click_on_the_link_after_a_mouse_drag_off_it_is_followed(
    page: Page, history: Site
) -> None:
    page.set_viewport_size(DESKTOP)
    page.goto(history.url + "/")
    plot = page.locator(".summary-chart .chart-plot")
    page.mouse.move(*at(plot, 3))
    page.mouse.down()
    page.mouse.move(*at(plot, 100), steps=5)
    page.mouse.move(2, 2, steps=5)
    page.mouse.up()
    assert page.url == history.url + "/"
    page.locator(".summary-chart-caption").click()
    page.wait_for_url(f"{history.url}/history", timeout=5000)


def test_a_tap_on_the_link_after_a_finger_drag_is_followed(
    phone: Page, site: Site
) -> None:
    phone.goto(site.url + "/")
    plot = phone.locator(".summary-chart .chart-plot")
    start = at(plot, 3)
    # Level, or the browser takes the rise for a fling that the tap would stop.
    drag(phone, start, (start[0] + 150, start[1]))
    expect(phone.locator(".chart-readout-day")).to_be_visible()
    assert phone.url == site.url + "/"
    # A tap straight on the heels of a gesture is taken as part of it.
    phone.wait_for_timeout(500)
    phone.locator(".summary-chart-caption").tap()
    phone.wait_for_url(f"{site.url}/history", timeout=5000)


def add_uneven_days(site: Site) -> None:
    """A latest day of thousands and an earlier one of millions, both invented."""
    # Gifted units cost next to nothing, so the gain on cost is very long too.
    rows = [(30, "1234567.89", "1000"), (15, "9100", "8000"), (0, "9000", "8000")]
    with closing(connect(site.database)) as conn:
        conn.execute("DELETE FROM snapshots")
        for ago, value, cost in rows:
            snapshots.save(
                conn,
                today() - dt.timedelta(days=ago),
                cost=Decimal(cost),
                value=Decimal(value),
                cash=Decimal(0),
                unrealised=Decimal(value) - Decimal(cost),
                realised=Decimal(0),
                dividends_collected=Decimal(0),
                expected_annual_dividends=Decimal(0),
            )
        conn.commit()


@pytest.mark.parametrize("width", [360, 576, 760, 768, 780, 800, 992, 1280])
def test_a_longer_day_moves_nothing(page: Page, site: Site, width: int) -> None:
    add_uneven_days(site)
    log_in(page, site)
    page.set_viewport_size({"width": width, "height": 900})
    for path, chart in (("/history?range=all", ".history-chart"), ("/", "a")):
        page.goto(site.url + path)
        plot = page.locator(".chart-plot")
        plot.scroll_into_view_if_needed()
        resting = plot.bounding_box()
        page.mouse.move(*at(plot, 0))
        expect(page.locator(".chart-readout-day .readout-value")).to_have_text(
            "S$ 1,234,567.89"
        )
        assert plot.bounding_box() == resting, f"{chart} at {width}"


def test_the_day_is_said_once(page: Page, history: Site) -> None:
    page.goto(f"{history.url}/history?range=1m")
    readout = page.locator("[data-chart-readout]")
    value = table_row(page, 0)[1][0]
    plot = page.locator(".history-chart .chart-plot")
    plot.focus()
    page.keyboard.press("End")
    expect(readout.locator("[aria-live]")).to_contain_text(value)
    assert readout.aria_snapshot().count(value) == 1
    # Read by the pointer it is not announced, and is still there once.
    page.mouse.move(*at(plot, 0))
    first = readout.locator(".chart-readout-day .readout-value .amount-value")
    assert readout.aria_snapshot().count(first.inner_text()) == 1


def test_the_marker_does_not_move_of_itself(page: Page, history: Site) -> None:
    page.emulate_media(reduced_motion="reduce")
    page.goto(f"{history.url}/history?range=1m")
    page.locator(".history-chart .chart-plot").focus()
    page.keyboard.press("End")
    moving: list[str] = page.evaluate(
        """() => Array.from(
             document.querySelectorAll(".chart-cursor, .chart-cursor *"),
             (e) => {
               const s = getComputedStyle(e);
               const still = s.animationName === "none"
                 && s.transitionDuration.split(", ").every((t) => t === "0s");
               return still ? "" : e.getAttribute("class");
             }).filter(Boolean)"""
    )
    assert moving == []
    # Shown, so what was asked about is what is on the screen.
    assert page.locator(".chart-cursor").get_attribute("hidden") is None


def test_a_very_long_range_says_that_it_is_sampled(page: Page, history: Site) -> None:
    page.goto(f"{history.url}/history?range=all")
    note = page.get_by_text("This range is long, so the chart shows")
    expect(note).to_be_visible()
    assert page.locator(".chart-days li").count() <= 800
    page.goto(f"{history.url}/history?range=1y")
    expect(note).to_have_count(0)


def test_without_scripts_the_charts_are_as_they_were(
    browser: Browser, browser_context_args: dict[str, Any], site: Site
) -> None:
    add_history(site)
    options: dict[str, Any] = {"java_script_enabled": False}
    context = browser.new_context(**{**browser_context_args, **options})
    page = context.new_page()
    log_in(page, site)
    for path, chart in (("/", ".summary-chart"), ("/history", ".history-chart")):
        page.goto(site.url + path)
        expect(page.locator(f"{chart} .chart-plot")).to_be_visible()
        expect(page.locator("[data-chart-readout]")).to_be_hidden()
        assert page.locator("[data-chart-readout]").bounding_box() is None
        expect(page.locator(".chart-cursor")).to_have_count(0)
        expect(page.locator(".chart-plot[tabindex]")).to_have_count(0)
    context.close()


def test_a_day_with_no_row_gives_the_nearest_and_its_own_date(
    page: Page, site: Site
) -> None:
    last = today()
    kept = [last - dt.timedelta(days=n) for n in (10, 9, 0)]
    with closing(connect(site.database)) as conn:
        conn.execute("DELETE FROM snapshots")
        for n, day in enumerate(kept):
            value = Decimal(1000 + n)
            snapshots.save(
                conn,
                day,
                cost=Decimal(900),
                value=value,
                cash=Decimal(0),
                unrealised=value - 900,
                realised=Decimal(0),
                dividends_collected=Decimal(0),
                expected_annual_dividends=Decimal(0),
            )
        conn.commit()
    log_in(page, site)
    page.goto(f"{site.url}/history?range=1m")
    plot = page.locator(".history-chart .chart-plot")
    plot.scroll_into_view_if_needed()
    box = plot.bounding_box()
    assert box
    shown = page.locator(".chart-readout-day .readout-value")
    for across, written in ((0.4, "S$ 1,001.00"), (0.7, "S$ 1,002.00")):
        page.mouse.move(box["x"] + across * box["width"], box["y"] + box["height"] / 2)
        expect(shown).to_have_text(written)
