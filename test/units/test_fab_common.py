import pcbnew
import pytest

from kikit.eeschema_v6 import Symbol
from kikit.fab.common import (
    FootprintOrientationHandling, collectPosData, defaultFootprintX,
    defaultFootprintY, noFilter, parseCompensation
)

# 2x10 header with the origin at pad 1 and pins along +Y; the correction moves
# the origin to the pad centroid
PITCH_MM = 2.54
ROWS = 10
CORRECTION_FIELD = "JLCPCB_CORRECTION"
CORRECTION = "1.27;11.43;270"
TOLERANCE_MM = 1e-3

# KiCad 7/8 take a bool aFlipLeftRight instead of FLIP_DIRECTION
FLIPS = {
    "top": None,
    "bottomLeftRight": getattr(pcbnew, "FLIP_DIRECTION_LEFT_RIGHT", True),
    "bottomTopBottom": getattr(pcbnew, "FLIP_DIRECTION_TOP_BOTTOM", False),
}
ORIENTATIONS = [0, 90, 180, 270]
CASES = [(side, orientation) for side in FLIPS for orientation in ORIENTATIONS]
INSTANCE_SPACING_MM = 30


def caseReference(side, orientation):
    return f"J{CASES.index((side, orientation)) + 1}"


def addHeader(board, reference, position, orientation, flip):
    footprint = pcbnew.FOOTPRINT(board)
    footprint.SetReference(reference)
    for row in range(ROWS):
        for column in range(2):
            pad = pcbnew.PAD(footprint)
            pad.SetPosition(pcbnew.VECTOR2I(
                pcbnew.FromMM(column * PITCH_MM), pcbnew.FromMM(row * PITCH_MM)))
            footprint.Add(pad)
    board.Add(footprint)
    footprint.SetPosition(position)
    footprint.SetOrientationDegrees(orientation)
    if flip is not None:
        footprint.Flip(footprint.GetPosition(), flip)


@pytest.fixture(scope="module")
def board():
    board = pcbnew.BOARD()
    for index, (side, orientation) in enumerate(CASES):
        position = pcbnew.VECTOR2I(
            pcbnew.FromMM((index + 1) * INSTANCE_SPACING_MM),
            pcbnew.FromMM(INSTANCE_SPACING_MM))
        addHeader(board, caseReference(side, orientation), position,
                  orientation, FLIPS[side])
    return board


@pytest.fixture(scope="module")
def bom(board):
    return [Symbol(properties={
            "Reference": footprint.GetReference(),
            CORRECTION_FIELD: CORRECTION})
        for footprint in board.GetFootprints()]


@pytest.fixture(scope="module")
def posData(board, bom):
    data = collectPosData(board, [CORRECTION_FIELD], bom=bom,
        posFilter=noFilter,
        orientationHandling=FootprintOrientationHandling.MirrorBottom)
    return {row[0]: row for row in data}


@pytest.fixture(scope="module")
def kicadPosData(board, bom):
    data = collectPosData(board, [CORRECTION_FIELD], bom=bom,
        posFilter=noFilter)
    return {row[0]: row for row in data}


@pytest.mark.parametrize("side, orientation", CASES)
def testKiCadHandlingPassesCorrectionUnconverted(board, kicadPosData, side, orientation):
    reference = caseReference(side, orientation)
    footprint = board.FindFootprintByReference(reference)
    aux = board.GetDesignSettings().GetAuxOrigin()
    parsed = parseCompensation(CORRECTION)

    _, x, y, _, _ = kicadPosData[reference]

    assert x == defaultFootprintX(footprint, aux, parsed)
    assert y == defaultFootprintY(footprint, aux, parsed)


@pytest.mark.parametrize("side, orientation", CASES)
def testMirrorBottomCorrectionLandsOnPadCentroid(board, posData, side, orientation):
    reference = caseReference(side, orientation)
    footprint = board.FindFootprintByReference(reference)
    pads = list(footprint.Pads())
    centroidX = sum(pad.GetPosition().x for pad in pads) / len(pads)
    centroidY = sum(pad.GetPosition().y for pad in pads) / len(pads)
    aux = board.GetDesignSettings().GetAuxOrigin()

    _, x, y, layer, _ = posData[reference]

    assert layer == ("T" if side == "top" else "B")
    assert x == pytest.approx(pcbnew.ToMM(centroidX - aux.x), abs=TOLERANCE_MM)
    assert y == pytest.approx(-pcbnew.ToMM(centroidY - aux.y), abs=TOLERANCE_MM)
