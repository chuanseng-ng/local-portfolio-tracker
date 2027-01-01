"""Where the parts of a cost-against-value bar go. All figures are invented."""

from decimal import Decimal

from domain.bars import Bar, Segment, layout


def figures(*pairs: tuple[str, str | None]) -> list[tuple[Decimal, Decimal | None]]:
    return [
        (Decimal(cost), None if value is None else Decimal(value))
        for cost, value in pairs
    ]


def test_a_gain_extends_the_cost_bar_to_the_value() -> None:
    assert layout(figures(("75", "100"))) == [
        Bar(ink="75.00%", cost="75.00%", gain=Segment("75.00%", "25.00%"), loss=None)
    ]


def test_a_loss_hatches_the_part_of_the_cost_above_the_value() -> None:
    assert layout(figures(("100", "60"))) == [
        Bar(ink="60.00%", cost="100.00%", gain=None, loss=Segment("60.00%", "40.00%"))
    ]


def test_bars_share_one_scale() -> None:
    first, second = layout(figures(("100", "200"), ("50", "40")))
    assert first.ink == "50.00%"
    assert first.gain == Segment("50.00%", "50.00%")
    assert second.cost == "25.00%"
    assert second.loss == Segment("20.00%", "5.00%")


def test_an_unpriced_holding_shows_its_cost_only() -> None:
    assert layout(figures(("30", None), ("60", "60"))) == [
        Bar(ink="50.00%", cost="50.00%", gain=None, loss=None),
        Bar(ink="100.00%", cost="100.00%", gain=None, loss=None),
    ]


def test_zero_cost_is_all_gain() -> None:
    assert layout(figures(("0", "8"))) == [
        Bar(ink="0.00%", cost="0.00%", gain=Segment("0.00%", "100.00%"), loss=None)
    ]


def test_a_page_of_nothing_draws_nothing() -> None:
    empty = Bar(ink="0.00%", cost="0.00%", gain=None, loss=None)
    assert layout(figures(("0", "0"), ("0", None))) == [empty, empty]
    assert layout([]) == []


def test_a_difference_too_small_to_draw_is_left_out() -> None:
    (bar, _) = layout(figures(("10", "10.0001"), ("1000000", "1000000")))
    assert bar.gain is None
    assert bar.loss is None


def test_nothing_reaches_past_the_end() -> None:
    # Thirds do not divide evenly: positions are rounded first, then widths.
    pairs = [("1", "3"), ("3", "1"), ("2", "2.000001"), ("0.333333", "2.999999")]
    for bar in layout(figures(*pairs)):
        assert percent(bar.ink) <= 100
        assert percent(bar.cost) <= 100
        for segment in (bar.gain, bar.loss):
            if segment:
                assert percent(segment.x) + percent(segment.width) <= 100


def percent(text: str) -> Decimal:
    assert text.endswith("%")
    return Decimal(text[:-1])
