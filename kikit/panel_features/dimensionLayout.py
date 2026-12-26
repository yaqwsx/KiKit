"""
Arrange dimensions around a panel.

This module is intentionally independent of pcbnew: it takes measurements
(intervals on the X or Y axis) and decides on which side of the panel, how far
from it and with what text position they should be drawn.
"""
import random
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

TOP, BOTTOM, LEFT, RIGHT = "top", "bottom", "left", "right"
# Sides available for the dimensions along the given axis
SIDES = ((TOP, BOTTOM), (LEFT, RIGHT))

# Weights of the layout defects. The unit is roughly "one tier further from the
# panel".
COST_TEXT_CROSSED = 20
COST_TEXT_IN_CORNER = 40
COST_LINE_CROSSED = 0.5
COST_TIER = 1
COST_TEXT_ASIDE = 1 # For a text next to the dimension even if it fits inside
COST_REACH = 4 # For an extension line spanning over the whole panel
# Space occupied by other drawings pushes the dimensions away from the panel.
# It should never be a reason for spanning over the whole panel
MAX_COST_DISTANCE = 2
COST_SECONDARY_SIDE = 0.3 # Prefer top and left if there is no other reason

MAX_PASSES = 20

# Number of orders of placement to try when there are crossed texts
MAX_ORDERS = 20

# Positions, perpendicular to the measured axis, of the feature the start and
# the end belong to. None stands for the edge of the panel.
Anchor = Tuple[Optional[int], Optional[int]]

@dataclass(eq=False)
class Measurement:
    """
    A distance along an axis (0 for X, 1 for Y) that should be dimensioned.

    There can be more features that yield the same measurement. Each of them
    provides an anchor for the extension lines, the closest one is used.
    """
    kind: str
    axis: int
    start: int
    end: int
    anchors: Sequence[Anchor]
    # Repeated sizes are drawn once with a count, repeated locations are not
    isSize: bool = True
    count: int = 1

    @property
    def length(self) -> int:
        return self.end - self.start

@dataclass(eq=False)
class Placement:
    """
    Position of a dimension. Tiers are numbered from the panel. [start, end] is
    the interval occupied by the dimension, [textStart, textEnd] by its text.
    """
    measurement: Measurement
    side: str
    tier: int
    textInside: bool
    start: float
    end: float
    textStart: float
    textEnd: float
    anchor: Tuple[int, int]
    # Candidate only: move the dimensions from this tier on to make space
    insertsTier: bool = False

    @property
    def textCenter(self) -> float:
        return (self.textStart + self.textEnd) / 2

@dataclass
class LayoutSettings:
    panel: Tuple[int, int, int, int] # minx, miny, maxx, maxy
    textWidth: Callable[[Measurement], float]
    textSize: float
    arrowLength: float
    tierSpacing: float
    # Space along the sides that is already occupied and where are the
    # texts in it that shouldn't be crossed by the extension lines
    margins: Mapping[str, float] = field(default_factory=dict)
    obstacles: Mapping[str, Sequence[Tuple[float, float]]] = field(default_factory=dict)

def mergeMeasurements(measurements: Iterable[Measurement], tolerance: int) -> List[Measurement]:
    """
    Reduce the measurements to those that carry some information: skip the
    empty ones, unify those that measure the same interval (even if they
    originate in different features) and replace repeated sizes of the same kind
    with a count.
    """
    def close(a: float, b: float) -> bool:
        return abs(a - b) <= tolerance

    unique: List[Measurement] = []
    # Kinds of sizes measured by each of the unique measurements
    sizeKinds: Dict[Measurement, set] = {}
    for m in measurements:
        if m.length <= tolerance:
            continue
        isSize = m.isSize
        for u in unique:
            if u.axis == m.axis and close(u.start, m.start) and close(u.end, m.end):
                u.anchors = [*u.anchors, *m.anchors]
                # Location has to be always shown
                u.isSize = u.isSize and m.isSize
                break
        else:
            u = m
            unique.append(u)
        sizeKinds.setdefault(u, set())
        if isSize:
            sizeKinds[u].add(m.kind)

    result: List[Measurement] = []
    for m in unique:
        for r in result:
            if m.isSize and r.isSize and m.kind == r.kind and m.axis == r.axis \
                    and close(m.length, r.length):
                r.count += m.count
                break
        else:
            result.append(m)

    # A size drawn as a location is still one of the repeated sizes
    for m in result:
        if m.isSize:
            m.count += sum(1 for u in unique
                if not u.isSize and u.axis == m.axis and m.kind in sizeKinds[u]
                and close(u.length, m.length))
    return result

class DimensionLayout:
    """
    Place the measurements around the panel. The dimensions are placed greedily
    from the shortest to the longest and then the result is refined by moving
    individual dimensions until there is no improvement. If there are still
    crossed texts, other orders of placement are tried. The panel size is always
    the outermost dimension.
    """
    def __init__(self, settings: LayoutSettings) -> None:
        self.s = settings
        self.placements: List[Placement] = []

    def arrange(self, measurements: Iterable[Measurement]) -> List[Placement]:
        ordered = sorted(measurements, key=lambda m: (m.length, m.axis, m.start))
        features = [m for m in ordered if m.kind != "panel"]
        panel = [m for m in ordered if m.kind == "panel"]

        # The fixed seed makes the layout deterministic
        generator = random.Random(0)
        best, bestCost = [], float("inf")
        for _ in range(MAX_ORDERS):
            self._arrangeInOrder(features, panel)
            cost = sum(self._cost(p) for p in self.placements)
            if cost < bestCost:
                best, bestCost = self.placements, cost
            if not any(self._crossedTexts(p) for p in self.placements):
                break
            generator.shuffle(features)
        self.placements = best
        return self.placements

    def _arrangeInOrder(self, features: Iterable[Measurement],
                        panel: Iterable[Measurement]) -> None:
        self.placements = []
        for m in features:
            self._place(self._findBest(m))

        # Cost of crossings is the same for both sides and the cost of inserting
        # a tier includes the moved dimensions, so every step improves the whole
        # layout
        for _ in range(MAX_PASSES):
            improved = False
            for p in list(self.placements):
                self.placements.remove(p)
                best = self._findBest(p.measurement)
                if self._cost(best) < self._cost(p) - 1e-6:
                    improved = True
                    p = best
                self._place(p)
            if not improved:
                break

        for m in panel:
            self._place(self._findBest(m, outermost=True))

    def _place(self, p: Placement) -> None:
        if p.insertsTier:
            for x in self._onSide(p.side):
                if x.tier >= p.tier:
                    x.tier += 1
            p.insertsTier = False
        self.placements.append(p)
        # There might be an empty tier after a dimension that was moved elsewhere
        onSide = self._onSide(p.side)
        tiers = {tier: i for i, tier in enumerate(sorted({x.tier for x in onSide}))}
        for x in onSide:
            x.tier = tiers[x.tier]

    def _edge(self, side: str) -> int:
        return self.s.panel[{LEFT: 0, TOP: 1, RIGHT: 2, BOTTOM: 3}[side]]

    def _anchor(self, m: Measurement, side: str) -> Tuple[int, int]:
        edge = self._edge(side)
        candidates = [(edge if a is None else a, edge if b is None else b)
                      for a, b in m.anchors]
        return min(candidates, key=lambda c: abs(c[0] - edge) + abs(c[1] - edge))

    def _onSide(self, side: str) -> List[Placement]:
        return [p for p in self.placements if p.side == side]

    def _fitsInside(self, m: Measurement) -> bool:
        return self.s.textWidth(m) + 3 * self.s.arrowLength <= m.length

    def _candidates(self, m: Measurement, outermost: bool) -> Iterable[Placement]:
        arrow = self.s.arrowLength
        width = self.s.textWidth(m)
        # The arrows point to the dimension from the outside and the text is next
        # to them
        tail = 2 * arrow
        pad = self.s.textSize / 2
        right = m.end + tail
        left = m.start - tail
        spans = [
            (False, left, right + width + pad, right, right + width),
            (False, left - width - pad, right, left - width, left)
        ]
        if self._fitsInside(m):
            center = (m.start + m.end) / 2
            spans.insert(0, (True, m.start, m.end, center - width / 2, center + width / 2))
        for side in SIDES[m.axis]:
            tiers = max((p.tier for p in self._onSide(side)), default=-1) + 1
            anchor = self._anchor(m, side)
            options = [(tier, False) for tier in range(tiers)]
            options += [(tier, True) for tier in range(tiers)]
            if outermost:
                options = []
            for tier, insertsTier in options + [(tiers, False)]:
                for inside, start, end, textStart, textEnd in spans:
                    yield Placement(m, side, tier, inside, start, end,
                                    textStart, textEnd, anchor, insertsTier)

    def _findBest(self, m: Measurement, outermost: bool = False) -> Placement:
        best, bestCost = None, float("inf")
        for c in self._candidates(m, outermost):
            cost = self._cost(c)
            if cost < bestCost:
                best, bestCost = c, cost
        assert best is not None # There is always a free tier
        return best

    def _neighbors(self, c: Placement) -> Iterable[Tuple[Placement, Placement]]:
        """
        Pairs (inner, outer) of the placement and each of the dimensions in the
        other tiers. The extension lines of the outer one can cross the inner one.
        """
        for p in self._onSide(c.side):
            if p is c or (p.tier == c.tier and not c.insertsTier):
                continue
            # When we insert a tier, the original one is moved outwards
            yield (c, p) if p.tier >= c.tier else (p, c)

    def _crossedTexts(self, c: Placement) -> int:
        """
        Number of texts crossed by the extension lines due to the placement
        """
        m = c.measurement
        crossed = sum(inner.textStart < x < inner.textEnd
                      for inner, outer in self._neighbors(c)
                      for x in (outer.measurement.start, outer.measurement.end))
        return crossed + sum(start < x < end for x in (m.start, m.end)
                             for start, end in self.s.obstacles.get(c.side, []))

    def _cost(self, c: Placement) -> float:
        """
        Cost of the placement with respect to the other already placed
        dimensions. Infinite if there is an overlap.
        """
        m = c.measurement
        if not c.insertsTier and any(
                p is not c and p.tier == c.tier and c.start < p.end and p.start < c.end
                for p in self._onSide(c.side)):
            return float("inf")
        crossedLines = sum(inner.start < x < inner.end
                           for inner, outer in self._neighbors(c)
                           for x in (outer.measurement.start, outer.measurement.end))
        moved = c.insertsTier * sum(p.tier >= c.tier for p in self._onSide(c.side))

        low, high = self.s.panel[m.axis], self.s.panel[m.axis + 2]
        inCorner = c.textStart < low or c.textEnd > high
        edge = self._edge(c.side)
        reach = max(abs(a - edge) for a in c.anchor)
        depth = max(self.s.panel[3 - m.axis] - self.s.panel[1 - m.axis], 1)
        margins = [self.s.margins.get(s, 0) for s in SIDES[m.axis]]
        distance = (self.s.margins.get(c.side, 0) - min(margins)) / self.s.tierSpacing
        distance = min(distance, MAX_COST_DISTANCE)

        return COST_TEXT_CROSSED * self._crossedTexts(c) \
             + COST_LINE_CROSSED * crossedLines \
             + COST_TEXT_IN_CORNER * inCorner \
             + COST_TEXT_ASIDE * (not c.textInside and self._fitsInside(m)) \
             + COST_TIER * (c.tier + moved + distance) \
             + COST_REACH * reach / depth \
             + COST_SECONDARY_SIDE * (c.side in (BOTTOM, RIGHT))
