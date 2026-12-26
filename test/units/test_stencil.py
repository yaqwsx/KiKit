from kikit.common import fromMm
from kikit.defs import Layer
from kikit.stencil import addFrame, createOuterPolygon, jigMountingHoles
from kikit.units import mm
import numpy as np
import pcbnew
import pytest


def test_jigMountingHolesNonSquare():
    holes = jigMountingHoles((fromMm(100), fromMm(60)))

    assert {(x[0] / mm, x[1] / mm) for x in holes} == {
        (52.5, 0), (-52.5, 0), (0, 32.5), (0, -32.5)}


def test_registerArmsFollowJigSize():
    board = pcbnew.BOARD()
    outline = pcbnew.PCB_SHAPE()
    outline.SetShape(pcbnew.SHAPE_T_RECT)
    outline.SetStart(pcbnew.VECTOR2I(0, 0))
    outline.SetEnd(pcbnew.VECTOR2I(fromMm(40), fromMm(20)))
    outline.SetLayer(Layer.Edge_Cuts)
    board.Add(outline)

    polygon, _ = createOuterPolygon(board, (fromMm(100), fromMm(60)), fromMm(3))
    minx, miny, maxx, maxy = polygon.bounds

    assert maxx - minx > fromMm(100)
    assert fromMm(60) < maxy - miny < fromMm(100)


@pytest.fixture(params=["native", "int32"])
def numpyInteger(request, monkeypatch):
    """
    NumPy < 2 uses 32-bit integers by default on Windows. The products of
    coordinates in nanometers do not fit in them, see #642.
    """
    if request.param == "int32":
        cross = np.cross
        monkeypatch.setattr(np, "cross", lambda a, b: cross(
            np.asarray(a, dtype=np.int32), np.asarray(b, dtype=np.int32)))


@pytest.mark.parametrize("layer", [Layer.F_Paste, Layer.B_Paste])
def test_frameArcsContinueLines(numpyInteger, layer):
    board = pcbnew.BOARD()
    left, top, right, bottom = 0, 0, fromMm(60), fromMm(40)
    rect = pcbnew.BOX2I(pcbnew.VECTOR2I(left, top), pcbnew.VECTOR2I(right, bottom))
    addFrame(board, rect, fromMm(2), fromMm(10), fromMm(0.5))

    shapes = [x for x in board.GetDrawings() if x.GetLayer() == layer]
    lines = [x for x in shapes if x.GetShape() == pcbnew.SHAPE_T_SEGMENT]
    arcs = [x for x in shapes if x.GetShape() == pcbnew.SHAPE_T_ARC]

    # Maps an end of a line to the direction in which the line leaves it
    outgoing = {}
    for line in lines:
        s, e = line.GetStart(), line.GetEnd()
        outgoing[(e[0], e[1])] = (np.sign(e[0] - s[0]), np.sign(e[1] - s[1]))
        outgoing[(s[0], s[1])] = (np.sign(s[0] - e[0]), np.sign(s[1] - e[1]))

    corners, bites = 0, 0
    for arc in arcs:
        mid = arc.GetArcMid()
        assert left < mid[0] < right and top < mid[1] < bottom

        ends = [(x[0], x[1]) for x in (arc.GetStart(), arc.GetEnd())]
        joints = [x for x in ends if x in outgoing]
        for joint in joints:
            # The arc has to smoothly continue the line, not to turn back
            dx, dy = outgoing[joint]
            mx, my = mid[0] - joint[0], mid[1] - joint[1]
            assert mx * dx + my * dy > abs(mx * dy - my * dx)

        if arc.GetRadius() == fromMm(1):
            assert len(joints) == 2
            corners += 1
        else:
            assert len(joints) == 1
            bites += 1

    assert corners == 4
    assert bites == 2 * (len(lines) - 4)
