"""The level slider's geometry, colours and spring (levelscale.py, no GTK)."""

from starah_session import levelscale as ls


def test_delegate_is_at_the_top_and_positions_round_trip():
    pad, height = 20, 160
    assert ls.y_of(4, pad, height) == pad
    assert ls.y_of(0, pad, height) == height - pad
    for p in (0, 0.5, 1, 2.25, 4):
        assert abs(ls.position_at(ls.y_of(p, pad, height), pad, height) - p) < 1e-9
    # Off the ends of the track: clamped.
    assert ls.position_at(-50, pad, height) == 4
    assert ls.position_at(500, pad, height) == 0


def test_the_knob_settles_on_the_nearest_level():
    assert [ls.nearest(p) for p in (-1, 0.2, 0.5, 1.49, 2.6, 3.9, 9)] == [0, 0, 1, 1, 3, 4, 4]


def test_colours_run_from_cool_to_warm():
    assert len(ls.COLOURS) == ls.TOP_LEVEL + 1
    for n, rgb in enumerate(ls.COLOURS):
        assert ls.colour_at(n) == tuple(c / 255 for c in rgb)
    # Warmer as the level rises: the hue walks from blue, through green and yellow,
    # to red (degrees, with red just below 0).
    import colorsys

    def hue(rgb):
        h = colorsys.rgb_to_hsv(*rgb)[0] * 360
        return h - 360 if h > 300 else h

    hues = [hue(ls.colour_at(n)) for n in range(5)]
    assert hues == sorted(hues, reverse=True) and len(set(hues)) == 5, hues
    # Between two stops: a blend; past the ends: the ends.
    mid = ls.colour_at(3.5)
    assert all(min(a, b) <= m <= max(a, b) for m, a, b in zip(mid, ls.colour_at(3), ls.colour_at(4)))
    assert ls.colour_at(-2) == ls.colour_at(0) and ls.colour_at(7) == ls.colour_at(4)


def test_the_spring_bounces_a_little_and_settles():
    x, v, target = 1.4, 0.0, 2.0
    peak, t = x, 0.0
    while not ls.settled(x, v, target) and t < 2:
        x, v = ls.spring_step(x, v, target, 1 / 60)
        peak = max(peak, x)
        t += 1 / 60
    assert ls.settled(x, v, target)
    assert t < 0.8, t  # quick
    assert 0 < peak - target < 0.15, peak  # a small overshoot: springy, not wobbly
    # A stalled frame doesn't throw it off.
    x, v = ls.spring_step(1.0, 0.0, 2.0, 5.0)
    assert 0.5 < x < 2.5


def test_ease_out():
    assert ls.ease_out(0) == 0 and ls.ease_out(1) == 1 and ls.ease_out(2) == 1
    assert ls.ease_out(0.5) > 0.5
