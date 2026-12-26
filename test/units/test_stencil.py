from kikit.common import fromMm
from kikit.defs import Layer
from kikit.stencil import createOuterPolygon, jigMountingHoles
from kikit.units import mm
import pcbnew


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
