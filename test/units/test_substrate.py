import pytest
from shapely.geometry import Point, box
from kikit.common import fromMm
from kikit.substrate import *

def test_biteBoundary():
    l1 = LineString([ (0, 0), (1, 0), (1, 1), (0, 1)])
    l2 = LineString([ (0, 0), (1, 0), (1, 1), (0, 1), (0, 0)])
    l3 = LinearRing([ (0, 0), (1, 0), (1, 1), (0, 1)])

    t1 = biteBoundary(l1, Point(1, 0.5), Point(0.5, 1), 0.01)
    assert t1 == LineString([(1, 0.5), (1, 1), (0.5, 1)])

    t2 = biteBoundary(l1, Point(0, 0.5), Point(0.5, 0), 0.1)
    assert t2 is None

    t3 = biteBoundary(l2, Point(0, 0.5), Point(0.5, 0), 0.1)
    assert t3 == LineString([(0, 0.5), (0, 0), (0.5, 0)])

    t4 = biteBoundary(l3, Point(0, 0.5), Point(0.5, 0), 0.1)
    assert t4 == LineString([(0, 0.5), (0, 0), (0.5, 0)])

    t5 = biteBoundary(l1, Point(1, 0.25), Point(1, 0.75), 0.1)
    assert t5 == LineString([(1, 0.25), (1, 0.75)])


def test_tabFilletAcrossShortSegments():
    # Tiny notches occur where existing tabs overlap the frame (issue #949).
    hole = [
        (0, -5), (0, -0.751), (0.005, -0.751), (-0.002, -0.744),
        (-0.002, 0.744), (0.005, 0.751), (0, 0.751), (0, 6.949),
        (0.005, 6.949), (-0.002, 6.956), (-0.002, 8.444),
        (0, 8.451), (0, 12.55), (30, 12.55), (30, -5)
    ]
    frame = Substrate([])
    frame.union(Polygon(
        [(fromMm(x), fromMm(y)) for x, y in
         [(-5, -10), (35, -10), (35, 18), (-5, 18)]],
        [[(fromMm(x), fromMm(y)) for x, y in hole]]
    ))

    tab, _ = frame.tab((fromMm(10.5), 0), (-1, 0), fromMm(1.5), fillet=fromMm(1))
    frame.union(tab)
    assert frame.substrates.is_valid
    assert frame.substrates.boundary.distance(Point(0, fromMm(4))) < 1
    assert len(frame.circles) == 2


def test_tabFilletRejectsInsufficientTabLength():
    frame = Substrate([])
    frame.union(Polygon([(-fromMm(10), -fromMm(10)), (0, -fromMm(10)),
                         (0, fromMm(10)), (-fromMm(10), fromMm(10))]))
    with pytest.raises(TabError, match="does not fit"):
        frame.tab((fromMm(0.1), 0), (-1, 0), fromMm(1.5), fillet=fromMm(1))


@pytest.mark.parametrize("angle", [0, 13, 45, 90, 137])
@pytest.mark.parametrize("hole", [False, True])
@pytest.mark.parametrize("radius", [0.25, 1, 3])
@pytest.mark.parametrize("skew", [-15, 0, 15])
def test_tabFilletPrecision(angle, hole, radius, skew):
    from shapely.affinity import rotate
    from shapely.geometry import box

    radians = np.deg2rad(angle)
    rotation = np.array([[np.cos(radians), -np.sin(radians)],
                         [np.sin(radians), np.cos(radians)]])
    geometry = box(-fromMm(10), -fromMm(10), 0, fromMm(10))
    if hole:
        geometry = box(-fromMm(10), -fromMm(10), fromMm(20), fromMm(10)).difference(
            box(0, -fromMm(8), fromMm(18), fromMm(8)))
    frame = Substrate([])
    frame.union(rotate(geometry, angle, origin=(0, 0)))
    direction = [-np.cos(np.deg2rad(skew)), np.sin(np.deg2rad(skew))]
    tab, face = frame.tab(rotation @ [fromMm(5), 0], rotation @ direction,
                          fromMm(1.5), fillet=fromMm(radius))
    frame.union(tab)
    assert frame.substrates.is_valid
    assert isinstance(face, LineString)
    # The straight wall outside the two fillets must not move.
    for y in [7, 7.5]:
        assert frame.substrates.boundary.distance(Point(rotation @ [0, fromMm(y)])) < 1

    shapes = frame.serialize(reconstructArcs=True)
    arcs = [s for s in shapes if s.GetShape() == STROKE_T.S_ARC]
    assert len(arcs) == 2
    for arc in arcs:
        assert abs(arc.GetRadius() - fromMm(radius)) <= 100  # 0.1 um, including KiCad quantization.
        for endpoint in [arc.GetStart(), arc.GetEnd()]:
            matches = [s for s in shapes if s.GetShape() == STROKE_T.S_SEGMENT
                       and tuple(endpoint) in [tuple(s.GetStart()), tuple(s.GetEnd())]]
            assert len(matches) == 1
            line = np.array(matches[0].GetEnd()) - np.array(matches[0].GetStart())
            normal = np.array(endpoint) - np.array(arc.GetCenter())
            # Tangency error measured as a distance, rather than an angle depending on radius.
            assert abs(np.dot(normal, line / np.linalg.norm(line))) <= 100


@pytest.mark.parametrize("radius", [0.01, 1, 200])
def test_arcChordErrorAndCircleSerialization(radius):
    circle = pcbnew.PCB_SHAPE()
    circle.SetShape(STROKE_T.S_CIRCLE)
    circle.SetLayer(Layer.Edge_Cuts)
    circle.SetCenter(pcbnew.VECTOR2I(fromMm(30), fromMm(40)))
    circle.SetRadius(fromMm(radius))
    points = np.array(approximateArc(circle, getEndPoint(circle)))
    assert np.max(np.abs(points.min(axis=0) - (np.array(circle.GetCenter()) - fromMm(radius)))) < 0.001
    assert np.max(np.abs(points.max(axis=0) - (np.array(circle.GetCenter()) + fromMm(radius)))) < 0.001
    middle = (points[:-1] + points[1:]) / 2
    errors = fromMm(radius) - np.linalg.norm(middle - np.array(circle.GetCenter()), axis=1)
    assert max(errors) <= ARC_CHORD_ERROR + 0.001

    substrate = Substrate([circle])
    panel = Substrate([])
    panel.union(substrate)
    panel.translate((fromMm(10), -fromMm(20)))
    shapes = panel.serialize(reconstructArcs=True)
    assert len(shapes) == 1
    assert shapes[0].GetShape() == STROKE_T.S_CIRCLE
    assert tuple(shapes[0].GetCenter()) == (fromMm(40), fromMm(20))
    assert shapes[0].GetRadius() == fromMm(radius)


@pytest.mark.parametrize("angle", [0, 13, 45, 137, 270])
@pytest.mark.parametrize("boardRadius", [3, 10])
@pytest.mark.parametrize("radius", [0.25, 1])
@pytest.mark.parametrize("splitOutline", [False, True])
@pytest.mark.parametrize("skew", [0, 15])
def test_circularBoardTabFilletPrecision(angle, boardRadius, radius, splitOutline, skew):
    center = np.array([fromMm(30), fromMm(40)], dtype=float)
    r = fromMm(boardRadius)
    if splitOutline:
        factory = Substrate([])
        angles = np.linspace(0, 2 * np.pi, 9)
        points = center + r * np.column_stack((np.cos(angles), np.sin(angles)))
        outline = [factory._constructArc(*points[i:i+3]) for i in range(0, 8, 2)]
    else:
        circle = pcbnew.PCB_SHAPE()
        circle.SetShape(STROKE_T.S_CIRCLE)
        circle.SetLayer(Layer.Edge_Cuts)
        circle.SetCenter(toKiCADPoint(center))
        circle.SetRadius(r)
        outline = [circle]
    board = Substrate(outline)
    radians = np.deg2rad(angle)
    rotation = np.array([[np.cos(radians), -np.sin(radians)],
                         [np.sin(radians), np.cos(radians)]])
    direction = rotation @ [-np.cos(np.deg2rad(skew)), np.sin(np.deg2rad(skew))]
    tab, face = board.tab(center + rotation @ [r + fromMm(5), 0], direction,
                          fromMm(1.5), fillet=fromMm(radius))
    board.union(tab)
    assert board.substrates.is_valid
    assert isinstance(face, LineString)
    shapes = board.serialize(reconstructArcs=True)
    assert len(extractRings(shapes)) == 1
    fillets = [s for s in shapes if s.GetShape() == STROKE_T.S_ARC
               and abs(s.GetRadius() - fromMm(radius)) <= 100]
    assert len(fillets) == 2
    for fillet in fillets:
        neighbours = []
        for point in [fillet.GetStart(), fillet.GetEnd()]:
            matches = [s for s in shapes if s is not fillet and
                       tuple(point) in [tuple(s.GetStart()), tuple(s.GetEnd())]]
            assert len(matches) == 1
            neighbour = matches[0]
            neighbours.append(neighbour.GetShape())
            normal = np.array(point) - np.array(fillet.GetCenter())
            if neighbour.GetShape() == STROKE_T.S_SEGMENT:
                tangent = np.array(neighbour.GetEnd()) - np.array(neighbour.GetStart())
                assert abs(np.dot(normal, tangent / np.linalg.norm(tangent))) <= 100
            else:
                assert neighbour.GetShape() == STROKE_T.S_ARC
                assert abs(neighbour.GetRadius() - r) <= 100
                sourceNormal = np.array(point) - np.array(neighbour.GetCenter())
                cross = normal[0] * sourceNormal[1] - normal[1] * sourceNormal[0]
                assert abs(cross) / np.linalg.norm(sourceNormal) <= 100
        assert set(neighbours) == {STROKE_T.S_ARC, STROKE_T.S_SEGMENT}


@pytest.mark.parametrize("angle", np.arange(0, 360, 30))
@pytest.mark.parametrize("phase,frequency,amplitude", [(0, 5, 2), (0.23, 7, 1.25)])
def test_sineModulatedBoardFillets(angle, phase, frequency, amplitude):
    from collections import Counter
    theta = np.linspace(0, 2 * np.pi, 4097)[:-1]
    radius = fromMm(10) + fromMm(amplitude) * np.sin(frequency * theta + phase)
    board = Substrate([])
    board.union(Polygon(np.column_stack((radius * np.cos(theta), radius * np.sin(theta)))))
    direction = np.array([np.cos(np.deg2rad(angle)), np.sin(np.deg2rad(angle))])
    origin = direction * fromMm(17)
    core, face = board.tab(origin, -direction, fromMm(1.5))
    original = board.substrates
    tab, _ = board.tab(origin, -direction, fromMm(1.5), fillet=fromMm(1))
    assert len(board.circles) == 2
    allowed = core.buffer(2).union(face.buffer(fromMm(4)))
    assert tab.difference(allowed).is_empty
    board.union(tab)
    assert board.substrates.is_valid
    assert board.substrates.difference(allowed).symmetric_difference(original.difference(allowed)).area <= 10
    shapes = board.serialize(reconstructArcs=True)
    assert len(extractRings(shapes)) == 1
    endpoints = Counter(tuple(p) for s in shapes for p in [s.GetStart(), s.GetEnd()])
    assert set(endpoints.values()) == {2}
    exported = Substrate(shapes).substrates
    assert shapely.hausdorff_distance(
        original.boundary.difference(allowed), exported.boundary.difference(allowed), densify=0.25
    ) <= fromMm(0.001)
    for _, _, start, end, _ in board.circles:
        endpoints = {tuple(np.rint(start)), tuple(np.rint(end))}
        matches = [s for s in shapes if s.GetShape() == STROKE_T.S_ARC and
                   {tuple(s.GetStart()), tuple(s.GetEnd())} == endpoints]
        assert len(matches) == 1
        assert abs(matches[0].GetRadius() - fromMm(1)) <= 100


def test_bezierApproximationAndFillet():
    curve = pcbnew.PCB_SHAPE()
    curve.SetShape(STROKE_T.S_CURVE)
    curve.SetStart(pcbnew.VECTOR2I(0, -fromMm(10)))
    curve.SetEnd(pcbnew.VECTOR2I(0, fromMm(10)))
    c1 = pcbnew.VECTOR2I(-fromMm(4), -fromMm(4))
    c2 = pcbnew.VECTOR2I(fromMm(4), fromMm(4))
    if hasattr(curve, "SetBezierC1"):
        curve.SetBezierC1(c1)
        curve.SetBezierC2(c2)
    else:
        curve.SetBezControl1(c1)
        curve.SetBezControl2(c2)
    points = approximateBezier(curve, curve.GetEnd())
    t = np.linspace(0, 1, 8193)[:, None]
    expected = ((1-t)**3 * np.array(curve.GetStart()) + 3*t*(1-t)**2 * np.array(c1)
                + 3*t**2*(1-t) * np.array(c2) + t**3 * np.array(curve.GetEnd()))
    errors = shapely.distance(shapely.points(expected), LineString(points))
    assert max(errors) <= ARC_CHORD_ERROR
    board = Substrate([])
    board.union(Polygon([*points, (-fromMm(10), fromMm(10)), (-fromMm(10), -fromMm(10))]))
    tab, _ = board.tab((fromMm(8), fromMm(2)), (-1, 0), fromMm(1.5), fillet=fromMm(1))
    board.union(tab)
    assert board.substrates.is_valid
    assert len(board.circles) == 2
    assert len(extractRings(board.serialize(True))) == 1


@pytest.mark.parametrize("start,end,tolerance,expected", [
    ((10, 0), (0, 10), 1, False),  # Endpoints fit; chord interior does not.
    ((8, -6), (8, 6), 2, True),   # Projection exactly on the inner tolerance.
    ((8, -6), (8, 6), np.nextafter(2., 0.), False),
    ((9, 0), (10, 0), 1, True),   # Projection is outside the segment.
    ((10, 0), (9, 0), 1, True),
    ((11, 0), (11, 0), 1, True),  # Zero length, exactly on outer tolerance.
    ((np.nextafter(11., np.inf), 0), (11, 0), 1, False),
    ((9, 0), (9, 0), 1, True),
    ((np.nextafter(9., 0.), 0), (9, 0), 1, False),
    ((12, 0), (12, 0), 1, False),
])
def test_linesFitCircleTolerance(start, end, tolerance, expected):
    fit = CircleFitCandidates(tolerance=tolerance)
    with np.errstate(all="raise"):
        for a, b in [(start, end), (end, start)]:
            assert fit._doLinesFitCircle(
                [(np.array(a), np.array(b))], np.zeros(2), 10) == expected


def test_linesFitCircleTranslatedAndDisconnected():
    # KiCad coordinates can be large integers; segments need not be connected.
    center = np.array([2_000_000_000, -2_000_000_000], dtype=np.int32)
    lines = [(center + np.array(a, dtype=np.int32),
              center + np.array(b, dtype=np.int32)) for a, b in [
                  ((9, 0), (10, 0)), ((0, -10), (0, -9))]]
    fit = CircleFitCandidates(tolerance=1)
    assert fit._doLinesFitCircle(iter(lines), center, 10)
    assert fit._doLinesFitCircle([], center, 10)
    lines.append((center + (10, 0), center + (-10, 0)))
    assert not fit._doLinesFitCircle(iter(lines), center, 10)


@pytest.mark.parametrize("span", [0.01, 0.1, 1, 4])
@pytest.mark.parametrize("radius", [0.25, 10, 1000])
@pytest.mark.parametrize("offset", [0, 1000])
def test_fitCircleShortArcsAtLargeCoordinates(span, radius, offset):
    center = np.array([fromMm(offset), -fromMm(offset)], dtype=float)
    angles = np.linspace(0.23, 0.23 + span, 33)
    points = center + fromMm(radius) * np.column_stack((np.cos(angles), np.sin(angles)))
    fit = CircleFitCandidates()
    fit._xs, fit._ys = list(points[:, 0]), list(points[:, 1])
    fit._xSum, fit._ySum = sum(fit._xs), sum(fit._ys)
    actualCenter, actualRadius = fit._fitCircle()
    assert np.max(np.abs(actualCenter - center)) < 0.1  # Nanometres.
    assert abs(actualRadius - fromMm(radius)) < 0.1


def test_circleFitRejectThenContinue():
    fit = CircleFitCandidates()
    angles = np.linspace(0, 0.1, 25)
    for angle in angles:
        assert fit.addPoint(fromMm(10) * np.array([np.cos(angle), np.sin(angle)]))
    end = fit.end.copy()
    circle = fit.foundCircle
    assert not fit.addPoint((fromMm(11), 0))
    assert len(fit) == len(angles)
    assert np.array_equal(fit.end, end)
    assert fit.foundCircle is circle
    assert fit.addPoint(fromMm(10) * np.array([np.cos(0.105), np.sin(0.105)]))


@pytest.mark.parametrize("incomingBoard", [False, True])
@pytest.mark.parametrize("angle", [0, 13, 90, 137])
@pytest.mark.parametrize("radius", [0.25, 1, 3])
def test_boundaryFilletOnLongEdge(incomingBoard, angle, radius):
    from shapely.affinity import rotate, translate
    from shapely.geometry import box

    theta = np.deg2rad(angle)
    rotation = np.array([[np.cos(theta), -np.sin(theta)],
                         [np.sin(theta), np.cos(theta)]])
    vertex = np.array([fromMm(1000), -fromMm(1000)], dtype=float)
    board = Substrate([])
    board.union(translate(rotate(box(-fromMm(100), -fromMm(100), 0, fromMm(100)),
                                 angle, origin=(0, 0)), *vertex))
    board.orient()
    if incomingBoard:
        u, v = rotation @ [0, 1], rotation @ [1, 0]
        lengths = (fromMm(100), fromMm(5))
        start, end, center = (0, -radius), (radius, 0), (radius, -radius)
    else:
        u, v = rotation @ [-1, 0], rotation @ [0, 1]
        lengths = (fromMm(5), fromMm(100))
        start, end, center = (radius, 0), (0, radius), (radius, radius)
    result = board._filletOnBoundary(vertex, u, v, lengths, fromMm(radius))
    for actual, expected in zip(result[:3], [start, end, center]):
        expected = vertex + rotation @ (np.array(expected) * fromMm(1))
        assert np.max(np.abs(actual - expected)) < 1
    assert result[-1] == incomingBoard
    shortLengths = (lengths[0], fromMm(radius / 2)) if incomingBoard else (fromMm(radius / 2), lengths[1])
    with pytest.raises(TabFilletError, match="does not fit"):
        board._filletOnBoundary(vertex, u, v, shortLengths, fromMm(radius))


@pytest.mark.parametrize("points", [
    [(i, 0) for i in range(5)],
    [(i, 2 * i + 1) for i in range(5)],
    [(5, 5)] * 5,
])
def test_circleFitRejectsDegeneratePoints(points):
    fit = CircleFitCandidates()
    with np.errstate(all="raise"):
        for point in points[:4]:
            assert fit.addPoint(point)
        assert not fit.addPoint(points[-1])
    assert len(fit) == 4
    assert fit.foundCircle is None


def test_circleFitSymmetricCircleWithZeroRootDerivative():
    radius = fromMm(1)
    fit = CircleFitCandidates(tolerance=radius)
    with np.errstate(all="raise"):
        for point in [(radius, 0), (0, radius), (-radius, 0), (0, -radius)] * 2:
            assert fit.addPoint(point)
    center, actualRadius = fit.foundCircle
    assert np.array_equal(center, [0, 0])
    assert actualRadius == radius


def test_circleIndexPreservesSerialization():
    panel = Substrate([])
    for x in [200, 0, 100]:
        circle = pcbnew.PCB_SHAPE()
        circle.SetShape(STROKE_T.S_CIRCLE)
        circle.SetCenter(pcbnew.VECTOR2I(fromMm(x), 0))
        circle.SetRadius(fromMm(10))
        board = Substrate([circle])
        tab, _ = board.tab((fromMm(x + 15), 0), (-1, 0), fromMm(1.5), fillet=fromMm(1))
        board.union(tab)
        panel.union(board)
    reference = []
    for polygon in listGeometries(panel.substrates):
        ring = polygon.simplify(GEOMETRY_EPSILON).exterior
        reference.extend(panel._serializeRing(ring, True))
    def signature(shape):
        return (shape.GetShape(), tuple(shape.GetStart()), tuple(shape.GetEnd()),
                tuple(shape.GetCenter()),
                shape.GetRadius() if shape.GetShape() in [pcbnew.S_ARC, pcbnew.S_CIRCLE] else 0)
    assert [signature(s) for s in panel.serialize(True)] == [signature(s) for s in reference]


@pytest.mark.parametrize("bounds", [(20, 0, 30, 10), (10, 0, 20, 10),
                                   (5, 0, 15, 10), (0, 0, 0, 0)])
@pytest.mark.parametrize("floating", [False, True])
def test_substrateUnionPrecisionAndContact(bounds, floating):
    from shapely.geometry import box
    first, second = Substrate([]), Substrate([])
    first.union(box(0, 0, 10, 10))
    second.union(box(*bounds))
    first.substrates = shapely.set_precision(first.substrates, 1)
    second.substrates = shapely.set_precision(second.substrates, 1)
    if floating:
        first.substrates = shapely.set_precision(first.substrates, 0)
        second.substrates = shapely.set_precision(second.substrates, 0)
    expected = shapely.union(first.substrates, second.substrates, grid_size=1)
    first.union(second)
    assert first.substrates.is_valid
    assert first.substrates.equals(expected)
    assert shapely.get_precision(first.substrates) == shapely.get_precision(expected)


def outlineSegment(start, end):
    segment = pcbnew.PCB_SHAPE()
    segment.SetShape(pcbnew.SHAPE_T_SEGMENT)
    segment.SetStart(pcbnew.VECTOR2I(*start))
    segment.SetEnd(pcbnew.VECTOR2I(*end))
    return segment


def outlineArc(start, mid, end):
    arc = pcbnew.PCB_SHAPE()
    arc.SetShape(pcbnew.SHAPE_T_ARC)
    arc.SetArcGeometry(pcbnew.VECTOR2I(*start), pcbnew.VECTOR2I(*mid), pcbnew.VECTOR2I(*end))
    return arc


def squareWithGap(gap, reverse=False):
    size = fromMm(10)
    # The offset puts the ends into different cells of the 100 nm grid
    corner = (49, 0)
    last = [(0, size), (corner[0], gap)]
    if reverse:
        last.reverse()
    return [
        outlineSegment(corner, (size, 0)),
        outlineSegment((size, 0), (size, size)),
        outlineSegment((size, size), (0, size)),
        outlineSegment(*last)]


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("gap", [0, 43, 60, 1000, 9000])
def test_outlineSmallGap(gap, reverse):
    size = fromMm(10)
    shapes = squareWithGap(gap, reverse)

    assert [sorted(r) for r in extractRings(shapes)] == [[0, 1, 2, 3]]
    substrate = Substrate(shapes).substrates
    assert substrate.is_valid
    assert substrate.area == pytest.approx(size ** 2, abs=(gap + 200) * size)


@pytest.mark.parametrize("gap", [11000, 50000])
def test_outlineLargeGap(gap):
    with pytest.raises(PositionError, match="Discontinuous outline"):
        extractRings(squareWithGap(gap))


def test_outlineGapAtArc():
    # Rounded corner whose both ends miss the sides by tens of nanometers
    size, r = fromMm(10), fromMm(1)
    mid = round(r * (1 - math.sqrt(0.5)))
    shapes = [
        outlineSegment((r, 0), (size, 0)),
        outlineSegment((size, 0), (size, size)),
        outlineSegment((size, size), (0, size)),
        outlineSegment((0, size), (0, r)),
        outlineArc((-43, r + 60), (mid, mid), (r + 60, -43))]

    assert [sorted(r) for r in extractRings(shapes)] == [[0, 1, 2, 3, 4]]
    substrate = Substrate(shapes).substrates
    assert substrate.is_valid
    assert substrate.area == pytest.approx(size ** 2 - (1 - math.pi / 4) * r ** 2, rel=1e-4)


def test_outlineGapClosestEnd():
    # Two gaps next to each other; each end has to connect to the closest one
    size, d = fromMm(10), 4000
    left = [(0, 0), (-size, 0), (-size, size), (0, size - 1000)]
    right = [(d, 0), (size, 0), (size, size), (d, size - 1000)]
    shapes = []
    for points in (left, right):
        shapes += [outlineSegment(a, b) for a, b in zip(points, points[1:])]
        shapes.append(outlineSegment((points[0][0], 1000), points[-1]))

    rings = extractRings(shapes)

    assert sorted(sorted(r) for r in rings) == [[0, 1, 2, 3], [4, 5, 6, 7]]


def test_outlineStrayShortSegment():
    with pytest.raises(PositionError, match="Discontinuous outline"):
        extractRings([outlineSegment((0, 0), (5000, 0))])


@pytest.mark.parametrize("gaps", [(0, 0), (60, 0), (60, 200), (-3000, 1000), (9000, 9000)])
def test_outlineGapTwoArcs(gaps):
    r = fromMm(10)
    shapes = [
        outlineArc((r, 0), (0, r), (-r, 0)),
        outlineArc((-r, gaps[0]), (0, -r), (r, gaps[1]))]

    substrate = Substrate(shapes).substrates
    assert substrate.is_valid
    assert substrate.area == pytest.approx(math.pi * r ** 2, rel=2e-3)


@pytest.mark.parametrize("angle", range(0, 360, 30))
@pytest.mark.parametrize("gap", [30, 60, 5000])
def test_outlineGapOvershoot(gap, angle):
    def outline(offset):
        start, right, top = (0, 0), (fromMm(10), 0), (fromMm(5), fromMm(9))
        end = round(top[0] + offset[0]), round(top[1] + offset[1])
        return Substrate([
            outlineSegment(start, right),
            outlineArc(right, (fromMm(9), fromMm(6)), end),
            outlineArc(top, (fromMm(1), fromMm(6)), start)]).substrates
    angle = math.radians(angle)

    substrate = outline((gap * math.cos(angle), gap * math.sin(angle)))
    assert substrate.is_valid
    assert substrate.area == pytest.approx(outline((0, 0)).area, rel=2e-3)


@pytest.mark.parametrize("stray", [
    [((0, 0), (5000000, 0)), ((0, 5000), (5000000, 5000))],
    [((0, 0), (5000000, 0)), ((0, 0), (5000000, 0))],
    [((0, 0), (2000000, 0)), ((0, 5000), (1000000, 5000)), ((1000000, 5000), (2000000, 5000))]])
def test_outlineDoubledLine(stray):
    with pytest.raises(PositionError):
        Substrate([outlineSegment(a, b) for a, b in stray])


@pytest.mark.parametrize("length, count", [(0, 4), (30, 4), (195, 5), (900, 5), (2000, 5)])
def test_extractRingsShortSegment(length, count):
    # One side of the square is split, so it starts with a segment of given length
    size = fromMm(10)
    points = [(0, 0), (size, 0), (size, size), (length, size), (0, size)]
    shapes = []
    for start, end in zip(points, points[1:] + points[:1]):
        segment = pcbnew.PCB_SHAPE()
        segment.SetShape(pcbnew.SHAPE_T_SEGMENT)
        segment.SetStart(pcbnew.VECTOR2I(*start))
        segment.SetEnd(pcbnew.VECTOR2I(*end))
        shapes.append(segment)

    rings = extractRings(shapes)

    assert len(rings) == 1
    assert len(rings[0]) == count
    # Points are matched on a 100 nm grid, so a vertex can move by that much
    assert Substrate(shapes).substrates.area == pytest.approx(size ** 2, abs=100 * size)


def test_partitionLinesTouchOuterEdges():
    # Only the inner edges can be shrunk; otherwise, there is a narrow gap
    # between the tabs and the frame
    boards = []
    for y in (0, 10, 20):
        s = Substrate([])
        s.union(box(0, fromMm(y), fromMm(10), fromMm(y + 10)))
        boards.append(s)

    boxes = SubstratePartitionLines(boards)._preprocessBoxes(
        {i: s.bounds() for i, s in enumerate(boards)})

    assert boxes[0][1] == 0
    assert boxes[0][3] < fromMm(10)
    assert boxes[2][3] == fromMm(30)


def outlineEdgeLengths(geometry):
    return np.concatenate([
        np.linalg.norm(np.diff(np.array(ring.coords), axis=0), axis=1)
        for polygon in listGeometries(geometry)
        for ring in [polygon.exterior, *polygon.interiors]])


@pytest.mark.parametrize("radius", [0.05, 0.5, 1, 3])
def test_millFilletsKeepOutlineWithoutInnerCorners(radius):
    from shapely.geometry import box
    angles = np.linspace(0, 2 * np.pi, 1001)[:-1]
    circle = fromMm(5) * np.column_stack((np.cos(angles), np.sin(angles)))
    for geometry in [
        box(0, 0, fromMm(20), fromMm(10)),
        Polygon(circle),
        # The hole is larger than the mill, so it can be milled as is
        box(-fromMm(10), -fromMm(10), fromMm(10), fromMm(10)).difference(Polygon(circle)),
    ]:
        substrate = Substrate([])
        substrate.union(geometry)
        substrate.orient()
        original = substrate.substrates
        substrate.millFillets(fromMm(radius))
        substrate.orient()
        assert substrate.substrates.equals(original)


@pytest.mark.parametrize("radius", [0.05, 0.5, 1, 2])
@pytest.mark.parametrize("angle", [0, 13, 45])
def test_millFilletsInInnerCorner(radius, angle):
    from shapely.affinity import rotate
    from shapely.geometry import box
    size = fromMm(10)
    substrate = Substrate([])
    substrate.union(rotate(Polygon(
        [(0, 0), (-size, 0), (-size, -size), (size, -size), (size, size), (0, size)]),
        angle, origin=(0, 0)))
    substrate.orient()
    original = substrate.substrates
    substrate.millFillets(fromMm(radius))

    # Only the corner changes
    corner = Point(0, 0).buffer(fromMm(1.5 * radius))
    changed = shapely.symmetric_difference(substrate.substrates, original, grid_size=1)
    assert changed.difference(corner).buffer(-GEOMETRY_EPSILON / 2).is_empty
    added = substrate.substrates.area - original.area
    assert added == pytest.approx((1 - np.pi / 4) * fromMm(radius) ** 2, rel=0.05)

    lines = substrate.serialize(reconstructArcs=False)
    assert len(extractRings(lines)) == 1
    assert all(math.dist(s.GetStart(), s.GetEnd()) >= fromMm(0.001) for s in lines)
    if radius < 0.25:
        return # Such small arcs are not reconstructed
    shapes = substrate.serialize(reconstructArcs=True)
    arcs = [s for s in shapes if s.GetShape() == STROKE_T.S_ARC]
    assert len(shapes) == 7
    assert len(arcs) == 1
    # The simulated mill is 1 um smaller in order not to close narrow slots
    assert abs(arcs[0].GetRadius() - fromMm(radius)) <= fromMm(0.0015)


@pytest.mark.parametrize("width, closed", [(0.8, True), (1.9, True), (2, False), (3, False)])
def test_millFilletsInSlot(width, closed):
    from shapely.geometry import box
    substrate = Substrate([])
    substrate.union(box(0, 0, fromMm(20), fromMm(20)).difference(
        box(fromMm(10 - width / 2), fromMm(8), fromMm(10 + width / 2), fromMm(20))))
    substrate.millFillets(fromMm(1))
    substrate.orient()
    assert substrate.substrates.is_valid
    assert substrate.substrates.contains(Point(fromMm(10), fromMm(15))) == closed
    assert min(outlineEdgeLengths(substrate.substrates)) >= fromMm(0.001)


@pytest.mark.parametrize("radius", [0.5, 1])
@pytest.mark.parametrize("angle", np.arange(0, 360, 45))
def test_millFilletsOnCurvedBoard(radius, angle):
    theta = np.linspace(0, 2 * np.pi, 2049)[:-1]
    modulated = fromMm(10) + fromMm(2) * np.sin(5 * theta)
    substrate = Substrate([])
    substrate.union(Polygon(np.column_stack((modulated * np.cos(theta), modulated * np.sin(theta)))))
    direction = np.array([np.cos(np.deg2rad(angle)), np.sin(np.deg2rad(angle))])
    tab, _ = substrate.tab(direction * fromMm(17), -direction, fromMm(3))
    substrate.union(tab)
    substrate.orient()
    original = substrate.substrates
    substrate.millFillets(fromMm(radius))
    substrate.orient()
    result = substrate.substrates
    assert result.is_valid
    assert min(outlineEdgeLengths(result)) >= fromMm(0.001)
    assert len(outlineEdgeLengths(result)) < len(outlineEdgeLengths(original)) + 150
    # The outline moves only in the corners at the tab
    changed = shapely.symmetric_difference(result, original, grid_size=1)
    assert changed.difference(tab.buffer(fromMm(2 * radius))).buffer(-GEOMETRY_EPSILON / 2).is_empty
    assert len(extractRings(substrate.serialize(reconstructArcs=True))) == 1
