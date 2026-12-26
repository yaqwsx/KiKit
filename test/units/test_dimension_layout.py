import itertools
import random

import pytest

from kikit.panel_features.dimensionLayout import (
    BOTTOM, LEFT, RIGHT, SIDES, TOP, DimensionLayout, LayoutSettings, Measurement,
    mergeMeasurements)

PANEL = (0, 0, 1000, 800)


def measurement(kind, start, end, axis=0, anchors=((None, None),), **kwargs):
    return Measurement(kind, axis, start, end, list(anchors), **kwargs)


def arrange(measurements, textWidth=60, **kwargs):
    layout = DimensionLayout(LayoutSettings(
        panel=PANEL, textWidth=lambda m: textWidth, textSize=15, arrowLength=10,
        tierSpacing=36, **kwargs))
    return layout.arrange(measurements)


def assertNoOverlap(placements):
    for a, b in itertools.combinations(placements, 2):
        if a.side == b.side and a.tier == b.tier:
            assert a.end <= b.start or b.end <= a.start


def crossedTexts(placements):
    return [(a, b) for a, b in itertools.permutations(placements, 2)
            if a.side == b.side and a.tier < b.tier
            and any(a.textStart < x < a.textEnd
                    for x in (b.measurement.start, b.measurement.end))]


def test_mergeSkipsEmpty():
    assert mergeMeasurements([measurement("gap", 10, 10), measurement("gap", 10, 11)], 1) == []


def test_mergeUnifiesSameInterval():
    result = mergeMeasurements([
        measurement("board", 0, 100, anchors=[(1, 1)]),
        measurement("vcut", 0, 101, anchors=[(2, 2)]),
        measurement("board", 0, 100, axis=1)], 1)
    assert [(m.kind, m.axis, m.count) for m in result] == [("board", 0, 1), ("board", 1, 1)]
    assert result[0].anchors == [(1, 1), (2, 2)]


def test_mergeCountsRepeatedSizes():
    result = mergeMeasurements([
        measurement("board", 0, 100), measurement("board", 200, 300),
        measurement("board", 200, 300), measurement("gap", 100, 200),
        measurement("board", 400, 550)], 1)
    assert [(m.kind, m.length, m.count) for m in result] == \
        [("board", 100, 2), ("gap", 100, 1), ("board", 150, 1)]


def test_mergeKeepsLocations():
    result = mergeMeasurements([
        measurement("tooling", 0, 25, isSize=False),
        measurement("tooling", 975, 1000, isSize=False),
        measurement("tooling", 0, 25, isSize=False)], 1)
    assert [(m.start, m.count) for m in result] == [(0, 1), (975, 1)]


def test_locationIsNotReplacedByCount():
    # The same interval is a size of the first rail and a location of a hole
    result = mergeMeasurements([
        measurement("rail", 950, 1000), measurement("tooling", 0, 50, isSize=False),
        measurement("rail", 0, 50)], 1)
    assert sorted((m.start, m.count) for m in result) == [(0, 1), (950, 2)]


def test_unrelatedLocationIsNotCounted():
    # The position of the fiducial is only by coincidence the same as the rail
    result = mergeMeasurements([
        measurement("rail", 950, 1000), measurement("fiducial", 100, 150, isSize=False)], 1)
    assert [(m.kind, m.count) for m in result] == [("rail", 1), ("fiducial", 1)]


def test_insertingTierCostsMovedDimensions():
    items = [measurement("a", 0, 300), measurement("b", 200, 500), measurement("c", 400, 700)]
    layout = DimensionLayout(LayoutSettings(
        panel=PANEL, textWidth=lambda m: 60, textSize=15, arrowLength=10, tierSpacing=36))
    layout.arrange(items[:2])
    for p in layout.placements:
        p.side, p.tier = TOP, layout.placements.index(p)
    first, second = [layout._cost(c) for c in layout._candidates(items[2], False)
                     if c.side == TOP and c.insertsTier and c.textInside]
    # The first one is closer to the panel, but it moves one more dimension
    assert first == second


def test_doesNotReachOverPanel():
    # A hole and a fiducial close to the corner on the top
    placements = arrange([
        measurement("tooling", 975, 1000, anchors=[(25, None)], isSize=False),
        measurement("fiducial", 950, 1000, anchors=[(25, None)], isSize=False),
        measurement("tooling", 0, 25, anchors=[(None, 25)], isSize=False),
        measurement("fiducial", 0, 50, anchors=[(None, 25)], isSize=False)], textWidth=15)
    assert {p.side for p in placements} == {TOP}
    assertNoOverlap(placements)
    assert crossedTexts(placements) == []


def test_chainSharesTier():
    placements = arrange([measurement("vcut", 0, 300), measurement("vcut", 300, 700),
                          measurement("vcut", 700, 1000)])
    assert {(p.side, p.tier) for p in placements} == {(TOP, 0)}
    assert all(p.textInside for p in placements)


def test_panelIsOutermost():
    placements = arrange([measurement("panel", 0, 1000), measurement("board", 100, 900),
                          measurement("tooling", 0, 25), measurement("gap", 450, 550)])
    panel = next(p for p in placements if p.measurement.kind == "panel")
    assert all(p.tier < panel.tier for p in placements
               if p is not panel and p.side == panel.side)


@pytest.mark.parametrize("side", [TOP, BOTTOM])
def test_panelIsOutermostOnCrowdedSide(side):
    # The other side is far away, the panel size could fit under the crossed text
    placements = arrange([measurement("panel", 0, 1000), measurement("a", 100, 160),
                          measurement("b", 840, 900)],
                         obstacles={TOP if side == BOTTOM else BOTTOM: [(-10, 1010)]})
    panel = next(p for p in placements if p.measurement.kind == "panel")
    others = [p for p in placements if p is not panel]
    assert all(p.side == panel.side == side and p.tier < panel.tier for p in others)


def test_closestAnchorIsUsed():
    placement, = arrange([measurement("board", 100, 400, anchors=[(700, 700), (50, 50), (300, 300)])])
    assert placement.anchor == (50, 50)


def test_shortDimensionHasTextAside():
    placement, = arrange([measurement("tooling", 0, 25)])
    assert not placement.textInside
    # The corner belongs also to the dimensions on the perpendicular side
    assert placement.textStart >= 25


def test_shortDimensionAtFarCorner():
    placement, = arrange([measurement("tooling", 975, 1000)])
    assert placement.textEnd <= 975


def test_sideFollowsAnchor():
    top, = arrange([measurement("board", 100, 400, anchors=[(50, 50)])])
    assert (top.side, top.anchor) == (TOP, (50, 50))
    bottom, = arrange([measurement("board", 100, 400, anchors=[(750, 750)])])
    assert (bottom.side, bottom.anchor) == (BOTTOM, (750, 750))
    right, = arrange([measurement("board", 100, 400, axis=1, anchors=[(950, 950)])])
    assert right.side == RIGHT


def test_avoidsOccupiedSpace():
    placement, = arrange([measurement("vcut", 100, 400)], margins={TOP: 200, BOTTOM: 30})
    assert placement.side == BOTTOM
    placement, = arrange([measurement("vcut", 100, 400)], obstacles={TOP: [(390, 410)]})
    assert placement.side == BOTTOM


@pytest.fixture
def vcutPanelWithLabels():
    """
    A narrow panel with V-cut labels on top. The only layout without crossings
    needs a dimension under those that are already placed.
    """
    items = [
        measurement("panel", 0, 220), measurement("board", 70, 150),
        measurement("rail", 0, 70, count=2), measurement("tooling", 0, 25, isSize=False),
        measurement("tooling", 195, 220, isSize=False),
        measurement("fiducial", 0, 50, isSize=False),
        measurement("fiducial", 170, 220, isSize=False)]
    widths = {"rail": 54, "tooling": 34}
    layout = DimensionLayout(LayoutSettings(
        panel=(0, 0, 220, 400), textWidth=lambda m: widths.get(m.kind, 13), textSize=15,
        arrowLength=10.5, tierSpacing=36, margins={TOP: 160, BOTTOM: 30},
        obstacles={TOP: [(60, 80), (140, 160)]}))
    return layout, items


def crossedObstacles(layout, placements):
    return [p for p in placements for start, end in layout.s.obstacles.get(p.side, [])
            if any(start < x < end for x in (p.measurement.start, p.measurement.end))]


def test_insertsTierToAvoidCrossing(vcutPanelWithLabels):
    layout, items = vcutPanelWithLabels
    placements = layout.arrange(items)
    assertNoOverlap(placements)
    assert crossedTexts(placements) == []
    assert crossedObstacles(layout, placements) == []


@pytest.mark.parametrize("disabled, value", [("MAX_PASSES", 0), ("MAX_ORDERS", 1)])
def test_refinementAndOrdersReduceCrossings(monkeypatch, disabled, value):
    module = "kikit.panel_features.dimensionLayout."
    # Test each of the techniques on its own
    other, otherValue = {"MAX_PASSES": ("MAX_ORDERS", 1), "MAX_ORDERS": ("MAX_PASSES", 0)}[disabled]
    monkeypatch.setattr(module + other, otherValue)

    def crossings():
        total = 0
        for seed in range(30):
            r = random.Random(seed)
            total += len(crossedTexts(arrange([
                measurement(f"kind{i}", *sorted(r.sample(range(1000), 2))) for i in range(25)],
                textWidth=150)))
        return total
    refined = crossings()
    monkeypatch.setattr(module + disabled, value)
    assert refined < crossings()


def test_occupiedSpaceDoesNotCauseLongLines():
    placement, = arrange([measurement("fiducial", 0, 900, anchors=[(None, 40)])],
                         margins={TOP: 1000, BOTTOM: 0})
    assert placement.side == TOP


@pytest.mark.parametrize("seed", range(20))
def test_randomLayoutIsValid(seed):
    r = random.Random(seed)
    measurements = []
    for i in range(30):
        axis = r.randint(0, 1)
        start, end = sorted(r.sample(range(PANEL[axis + 2]), 2))
        measurements.append(measurement(f"kind{i}", start, end, axis=axis))
    measurements += [measurement("panel", 0, PANEL[a + 2], axis=a) for a in (0, 1)]
    placements = arrange(measurements)
    assert sorted(map(id, (p.measurement for p in placements))) == sorted(map(id, measurements))
    assert all(p.side in SIDES[p.measurement.axis] for p in placements)
    assertNoOverlap(placements)
    for side in (TOP, BOTTOM, LEFT, RIGHT):
        tiers = {p.tier for p in placements if p.side == side}
        assert tiers == set(range(len(tiers)))


def test_layoutIsDeterministic():
    def run():
        return [(p.measurement.kind, p.side, p.tier, p.textCenter) for p in arrange([
            measurement("board", 80, 480), measurement("gap", 480, 500),
            measurement("rail", 0, 50), measurement("space", 50, 80),
            measurement("tooling", 0, 25), measurement("tooling", 975, 1000)])]
    assert run() == run()


def test_typicalFrameHasNoCrossedText():
    placements = arrange([
        measurement("panel", 0, 1000), measurement("board", 120, 480),
        measurement("gap", 480, 500), measurement("rail", 0, 80), measurement("space", 80, 120),
        measurement("tooling", 0, 40), measurement("tooling", 960, 1000)], textWidth=60)
    assertNoOverlap(placements)
    assert crossedTexts(placements) == []
