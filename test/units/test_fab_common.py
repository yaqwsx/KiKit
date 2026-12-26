from math import atan2, degrees
from pathlib import Path

import pcbnew
import pytest

from kikit.eeschema_v6 import Symbol
from kikit.fab.common import (
    FootprintOrientationHandling, FormatError, applyCorrectionPattern,
    collectPosData, defaultFootprintX, defaultFootprintY, noFilter,
    parseCompensation, readCorrectionPatterns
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
ORIENTATIONS = [0, 90, 180, 270, 33.3, -101.7]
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
            pad.SetNumber(str(2 * row + column + 1))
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


@pytest.mark.parametrize("side, orientation", CASES)
def testMirrorBottomRotationIsSeenFromComponentSide(board, posData, side, orientation):
    reference = caseReference(side, orientation)
    footprint = board.FindFootprintByReference(reference)
    # The first two pads are placed along the X axis of the footprint
    direction = footprint.FindPadByNumber("2").GetPosition() \
        - footprint.FindPadByNumber("1").GetPosition()
    x = direction.x if side == "top" else -direction.x
    expected = degrees(atan2(-direction.y, x)) + parseCompensation(CORRECTION)[2]

    rotation = posData[reference][4]

    assert (rotation - expected + 180) % 360 - 180 == pytest.approx(0, abs=1e-2)


@pytest.mark.parametrize("correction, handling, warned", [
    ("1;2;90", FootprintOrientationHandling.MirrorBottom, True),
    ("1;0;90", FootprintOrientationHandling.MirrorBottom, False),
    ("1;2;90", FootprintOrientationHandling.KiCad, False),
])
def testChangedYSignIsReported(board, capsys, correction, handling, warned):
    bom = [Symbol(properties={"Reference": f.GetReference(), CORRECTION_FIELD: correction})
        for f in board.GetFootprints()]
    collectPosData(board, [CORRECTION_FIELD], bom=bom, orientationHandling=handling)

    output = capsys.readouterr().out

    if warned:
        bottom = [caseReference(*case) for case in CASES if case[0] != "top"]
        assert output.strip().endswith(f"Affected components: {', '.join(bottom)}")
    else:
        assert output == ""


def patternFile(tmp_path, content, encoding="utf-8"):
    path = tmp_path / "patterns.csv"
    path.write_text(content, encoding=encoding)
    return str(path)


def component(reference, value, footprintName):
    footprint = pcbnew.FOOTPRINT(pcbnew.BOARD())
    footprint.SetReference(reference)
    footprint.SetValue(value)
    library, name = footprintName.split(":")
    footprint.SetFPID(pcbnew.LIB_ID(library, name))
    return footprint


SOT23 = "Package_TO_SOT_SMD:SOT-23"


@pytest.mark.parametrize("pattern, matches", [
    ("^U10$", True),
    ("^LM321$", True),
    (":SOT-23$", True),
    ("^Package_TO_SOT_SMD:SOT-23$", True),
    ("U1", True),
    ("^U1$", False),
    (":SOT-23-5$", False),
])
def testPatternMatchesReferenceValueAndFootprint(tmp_path, pattern, matches):
    patterns = readCorrectionPatterns(patternFile(tmp_path, f"{pattern},1,2,90\n"))
    expected = (1, 2, 90) if matches else (0, 0, 0)
    assert applyCorrectionPattern(patterns, component("U10", "LM321", SOT23)) == expected


def testFirstMatchingPatternIsUsed(tmp_path):
    patterns = readCorrectionPatterns(patternFile(tmp_path,
        ":SOT-23,0,0,180\n^U10$,0,0,90\n"))
    assert applyCorrectionPattern(patterns, component("U10", "LM321", SOT23)) == (0, 0, 180)


@pytest.mark.parametrize("content", [
    "Pattern,X,Y,Rotation\n^A$,1,2,3\n^B$,4,5,6\n",
    "^A$,1,2,3\n^B$,4,5,6\n",
    "\n^A$,1,2,3\n\n^B$,4,5,6\n,,,\n\n",
    "\"^A$\", 1, 2, 3\n\"^B$\", 4, 5, 6\n",
    "^A$;1;2;3\r\n^B$;4;5;6\r\n",
    "^A$\t1\t2\t3\n^B$\t4\t5\t6\n",
])
@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def testPatternFileVariants(tmp_path, content, encoding):
    patterns = readCorrectionPatterns(patternFile(tmp_path, content, encoding))
    assert [(p.pattern.pattern, p.x_correction, p.y_correction, p.rotation) for p in patterns] \
        == [("^A$", 1, 2, 3), ("^B$", 4, 5, 6)]


@pytest.mark.parametrize("header", ["", "Footprint,Part ID,X,Y,Rotation\n"])
def testLegacyPatternFileKeepsItsMeaning(tmp_path, capsys, header):
    patterns = readCorrectionPatterns(patternFile(tmp_path, header +
        ":SOT-23,,9,9,9\n^U10$,,9,9,9\nLM321,,9,9,9\nPackage_TO_SOT_SMD:SOT-23,ignored,1,2,90\n"))
    assert applyCorrectionPattern(patterns, component("U10", "LM321", SOT23)) == (1, 2, 90)
    assert "part ID" in capsys.readouterr().out


def testLegacyPatternFileCanHaveExtraColumns(tmp_path):
    patterns = readCorrectionPatterns(patternFile(tmp_path,
        "Package_,,1,2,90,comment\nOther,,3,4,5\n"))
    assert applyCorrectionPattern(patterns, component("U10", "LM321", SOT23)) == (1, 2, 90)


@pytest.mark.parametrize("content, message", [
    ("^A$,1,2,3\n^B$,1,2\n", r":2: Expected 4 fields"),
    ("^A$,1,2,3\nR{1,2},1,2,3\n", r":2: Expected 4 fields, got 5"),
    ("^A$,1,2,3\n^B$,1,x,3\n", r":2: Corrections .* are not numbers"),
    ("^A$;0,5;0;0\n", r":1: Corrections .* are not numbers"),
    ("^A$,1,2,3\n(,1,2,3\n", r":2: Invalid pattern"),
    ("^A$,1,2,3\n,1,2,3\n", r":2: The pattern is empty"),
])
def testInvalidPatternFileIsRefused(tmp_path, content, message):
    with pytest.raises(FormatError, match=message):
        readCorrectionPatterns(patternFile(tmp_path, content))


def testDocumentedPatternFile(tmp_path):
    docs = Path(__file__).parents[2] / "docs" / "fabrication" / "jlcpcb.md"
    example = docs.read_text(encoding="utf-8") \
        .split("## Correction Pattern Files")[1].split("```")[1].lstrip()
    patterns = readCorrectionPatterns(patternFile(tmp_path, example))
    assert len(patterns) == 5
    assert applyCorrectionPattern(patterns, component("Q1", "BC847", SOT23)) == (0, 0, 180)
    assert applyCorrectionPattern(patterns, component("Q1", "BC847", SOT23 + "-5")) == (0, 0, 0)
