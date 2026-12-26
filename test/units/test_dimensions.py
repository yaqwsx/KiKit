import itertools
from collections import Counter
from pathlib import Path

import pcbnew
import pytest
from click.testing import CliRunner
from pcbnew import VECTOR2I
from shapely.geometry import box

from kikit.common import fromMm, toMm
from kikit.defs import Layer
from kikit.panel_features.dimensions import PanelDimensions
from kikit.panelize import Origin, Panel
from kikit.panelize_ui import doPanelization, panelize as panelizeCommand
from kikit.panelize_ui_impl import obtainPreset
from kikit.panelize_ui_sections import DIMENSIONS_SECTION, PresetError
from kikit.units import mm

SOURCE = str(Path(__file__).parents[1] / "resources/conn.kicad_pcb") # 26 x 18 mm

FRAME = {"type": "frame", "width": "5mm", "space": "3mm"}
TOOLING = {"type": "4hole", "hoffset": "2.5mm", "voffset": "2.5mm", "size": "1.5mm"}
FIDUCIALS = {"type": "3fid", "hoffset": "2.5mm", "voffset": "10mm",
             "coppersize": "1mm", "opening": "2mm"}
OFF = {name: "false" for name in
       ["panel", "frame", "boards", "gaps", "tooling", "fiducials", "vcuts"]}


def panelize(tmp_path, dimensions, **sections):
    sections = {
        "layout": {"type": "grid", "rows": "2", "cols": "2", "space": "2mm"},
        "tabs": {"type": "fixed", "width": "3mm"},
        "cuts": {"type": "mousebites"},
        "framing": FRAME,
        **sections
    }
    output = str(tmp_path / "panel.kicad_pcb")
    doPanelization(SOURCE, output, obtainPreset([], dimensions=dimensions, **sections))
    return pcbnew.LoadBoard(output)


def dimensionsOf(board):
    items = [d.Cast() for d in board.GetDrawings()]
    return [d for d in items if isinstance(d, pcbnew.PCB_DIM_ORTHOGONAL)]


def isHorizontal(dim):
    return dim.GetOrientation() == pcbnew.PCB_DIM_ORTHOGONAL.DIR_HORIZONTAL


def shown(board):
    """
    Return shown texts of horizontal and vertical dimensions with their count
    """
    dims = dimensionsOf(board)
    def texts(horizontal):
        return Counter(d.GetShownText(False).replace(",", ".") for d in dims
                       if isHorizontal(d) == horizontal)
    return texts(True), texts(False)


def notesOf(board):
    items = [d.Cast() for d in board.GetDrawings()]
    return [t.GetShownText(False) for t in items
            if type(t) is pcbnew.PCB_TEXT and "Dimensions in" in t.GetShownText(False)]


def test_disabledByDefault(tmp_path):
    board = panelize(tmp_path, None)
    assert dimensionsOf(board) == []
    assert notesOf(board) == []


def test_frame(tmp_path):
    board = panelize(tmp_path, {"type": "auto"}, tooling=TOOLING, fiducials=FIDUCIALS)
    horizontal, vertical = shown(board)
    assert horizontal == Counter({"70": 1, "2× 5": 1, "2× 3": 1, "2× 26": 1, "2": 1, "2.5": 2})
    assert vertical == Counter({"54": 1, "2× 5": 1, "2× 3": 1, "2× 18": 1, "2": 1, "2.5": 2, "10": 2})
    assert notesOf(board) == ["Dimensions in mm\nTooling holes: 4× Ø1.5 NPTH\n"
                              "Fiducials: 3× Ø1, mask opening Ø2"]
    assert all(d.GetLayer() == Layer.Dwgs_User for d in dimensionsOf(board))
    # Arrows of the short dimensions are outside
    for d in dimensionsOf(board):
        isShort = d.GetMeasuredValue() <= fromMm(5)
        assert (d.GetArrowDirection() == pcbnew.DIM_ARROW_DIRECTION_INWARD) == isShort
    # Notes start at the left edge of the panel
    note, = [d for d in board.GetDrawings() if "Dimensions in" in getattr(d.Cast(), "GetText", str)()]
    left = board.GetBoardEdgesBoundingBox().GetLeft()
    assert abs(note.GetBoundingBox().GetLeft() - left) < fromMm(1)


@pytest.mark.parametrize("framing, horizontal, vertical", [
    ({"type": "railstb", "width": "5mm", "space": "3mm"}, {}, {"2× 5": 1, "2× 3": 1}),
    ({"type": "railslr", "width": "5mm", "space": "3mm"}, {"2× 5": 1, "2× 3": 1}, {}),
    # The slot is narrower than the space, the rest belongs to the frame
    ({"type": "tightframe", "width": "5mm", "space": "3mm", "slotwidth": "2mm"},
     {"2× 6": 1, "2× 2": 1}, {"2× 6": 1, "2× 2": 1}),
    ({**FRAME, "mintotalwidth": "100mm", "mintotalheight": "100mm"},
     {"2× 20": 1, "2× 3": 1}, {"2× 28": 1, "2× 3": 1}),
    ({**FRAME, "fillet": "4mm"}, {"2× 5": 1, "2× 3": 1}, {"2× 5": 1, "2× 3": 1}),
    # Rails wider than the boards don't form a rail on the open side
    ({"type": "railstb", "width": "5mm", "space": "3mm", "mintotalwidth": "80mm"},
     {}, {"2× 5": 1, "2× 3": 1}),
    ({"type": "none"}, {}, {}),
    # The corner reaches the slot
    ({"type": "railstb", "width": "5mm", "space": "3mm", "fillet": "6mm"},
     {}, {"2× 5": 1, "2× 3": 1}),
    ({"type": "railslr", "width": "6mm", "space": "3mm", "chamfer": "5mm"},
     {"2× 6": 1, "2× 3": 1}, {}),
    ({"type": "railslr", "width": "5mm", "space": "3mm", "chamfer": "7.5mm"},
     {"2× 5": 1, "2× 3": 1}, {}),
])
@pytest.mark.parametrize("millradius", ["0mm", "1mm"])
def test_frameTypes(tmp_path, framing, horizontal, vertical, millradius):
    board = panelize(tmp_path, {"type": "auto", **OFF, "frame": "true"}, framing=framing,
                     layout={"type": "grid", "rows": "1", "cols": "1", "space": "2mm"}
                         if "fillet" in framing or "chamfer" in framing else
                         {"type": "grid", "rows": "2", "cols": "2", "space": "2mm"},
                     post={"type": "auto", "millradius": millradius})
    assert shown(board) == (Counter(horizontal), Counter(vertical))


@pytest.mark.parametrize("option, horizontal, vertical", [
    ("panel", {"70": 1}, {"54": 1}),
    ("frame", {"2× 5": 1, "2× 3": 1}, {"2× 5": 1, "2× 3": 1}),
    ("boards", {"2× 26": 1}, {"2× 18": 1}),
    ("gaps", {"2": 1}, {"2": 1}),
    ("tooling", {"2.5": 2}, {"2.5": 2}),
    ("fiducials", {"2.5": 2}, {"10": 2}),
    ("vcuts", {}, {}),
])
def test_optionsAreIndependent(tmp_path, option, horizontal, vertical):
    board = panelize(tmp_path, {"type": "auto", **OFF, option: "true"},
                     tooling=TOOLING, fiducials=FIDUCIALS)
    assert shown(board) == (Counter(horizontal), Counter(vertical))


def test_referenceCorner(tmp_path):
    board = panelize(tmp_path, {"type": "auto", **OFF, "tooling": "true", "reference": "bl"},
                     tooling=TOOLING)
    assert shown(board) == (Counter({"2.5": 1, "67.5": 1}), Counter({"2.5": 1, "51.5": 1}))
    bbox = board.GetBoardEdgesBoundingBox()
    left, bottom = bbox.GetLeft() + fromMm(0.05), bbox.GetBottom() - fromMm(0.05)
    for d in dimensionsOf(board):
        if isHorizontal(d):
            assert abs(d.GetStart()[0] - left) < 10
        else:
            assert abs(d.GetEnd()[1] - bottom) < 10


VCUT_PANEL = {
    "layout": {"type": "grid", "rows": "2", "cols": "3", "space": "0mm"},
    "tabs": {"type": "full"}, "cuts": {"type": "vcuts"},
    "framing": {"type": "railstb", "width": "5mm", "space": "0mm"}
}


@pytest.mark.parametrize("reference, horizontal, vertical", [
    ("nearest", {"3× 26": 1}, {"2× 5": 1, "2× 18": 1}),
    ("tl", {"26": 1, "52": 1}, {"5": 1, "23": 1, "41": 1}),
    ("br", {"26": 1, "52": 1}, {"5": 1, "23": 1, "41": 1}),
])
def test_vcuts(tmp_path, reference, horizontal, vertical):
    board = panelize(tmp_path, {"type": "auto", **OFF, "vcuts": "true", "reference": reference},
                     **VCUT_PANEL)
    assert shown(board) == (Counter(horizontal), Counter(vertical))


@pytest.mark.parametrize("space", ["1mm", "2mm", "3mm"])
def test_fullTabsFillSpaceAlongRails(tmp_path, space):
    width = 5 + int(space[0])
    board = panelize(tmp_path, {"type": "auto", **OFF, "frame": "true"},
        **{**VCUT_PANEL, "layout": {"type": "grid", "rows": "2", "cols": "2", "space": "2mm"},
           "framing": {"type": "railstb", "width": "5mm", "space": space}})
    assert shown(board) == (Counter(), Counter({f"2× {width}": 1}))


def test_vcutsMatchingBoardsAreNotDuplicated(tmp_path):
    board = panelize(tmp_path, {"type": "auto"}, **VCUT_PANEL)
    assert shown(board) == (Counter({"78": 1, "3× 26": 1}),
                            Counter({"46": 1, "2× 5": 1, "2× 18": 1}))


@pytest.mark.parametrize("units, expected, note", [
    ("inch", {"2.756", "2× 1.024"}, "Ø0.059"),
    ("mils", {"2755.9", "2× 1023.6"}, "Ø59.1"),
])
def test_units(tmp_path, units, expected, note):
    board = panelize(tmp_path, {"type": "auto", "units": units}, tooling=TOOLING)
    horizontal, _ = shown(board)
    assert expected <= set(horizontal)
    assert notesOf(board)[0].startswith(f"Dimensions in {units}\n")
    assert note in notesOf(board)[0]


def textBoxes(board):
    result = [d.GetEffectiveTextShape().BBox() for d in dimensionsOf(board)]
    return result + [d.GetBoundingBox() for d in board.GetDrawings()
                     if type(d.Cast()) is pcbnew.PCB_TEXT and d.GetShownText(False) in notesOf(board)]


@pytest.mark.parametrize("sections", [
    {}, VCUT_PANEL,
    {"layout": {"type": "grid", "rows": "5", "cols": "5", "space": "2mm"}},
    {"layout": {"type": "grid", "rows": "2", "cols": "2", "space": "2mm", "rotation": "30deg"}},
    {"framing": {"type": "railstb", "width": "5mm", "space": "3mm"}},
])
@pytest.mark.parametrize("reference", ["nearest", "tr"])
def test_textsDoNotCollide(tmp_path, sections, reference):
    board = panelize(tmp_path, {"type": "auto", "reference": reference},
                     **{"tooling": TOOLING, "fiducials": FIDUCIALS, **sections})
    panel = board.GetBoardEdgesBoundingBox()
    boxes = textBoxes(board)
    assert len(boxes) > 5
    for i, a in enumerate(boxes):
        assert not a.Intersects(panel)
        assert not any(a.Intersects(b) for b in boxes[:i])


def test_mixedBoards(tmp_path):
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    for x, y, angle in [(50, 50, 0), (78, 76, 90), (50, 106, 90), (70, 80, 0)]:
        panel.appendBoard(SOURCE, VECTOR2I(x * mm, y * mm), origin=Origin.TopLeft,
                          rotationAngle=pcbnew.EDA_ANGLE(angle, pcbnew.DEGREES_T),
                          tolerance=5 * mm)
    panel.makeFrame(5 * mm, 5 * mm, 3 * mm, 3 * mm)
    panel.apply(PanelDimensions())
    horizontal, vertical = shown(panel.board)
    assert horizontal == Counter({"62": 1, "2× 26": 1, "2× 18": 1, "2× 2": 1, "2× 5": 1, "2× 3": 1})
    assert vertical == Counter({"72": 1, "2× 26": 1, "2× 18": 1, "12": 1, "4": 1, "2× 5": 1, "2× 3": 1})


def test_followsLaterModifications(tmp_path):
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    panel.appendBoard(SOURCE, VECTOR2I(50 * mm, 50 * mm), origin=Origin.TopLeft, tolerance=5 * mm)
    panel.makeFrame(5 * mm, 5 * mm, 3 * mm, 3 * mm)
    panel.addCornerTooling(2, fromMm(2), fromMm(2), fromMm(1.5))
    for f in list(panel.board.GetFootprints()):
        if f.GetReference() == "KiKit_TO_1":
            panel.board.Delete(f)
    panel.addNPTHole(VECTOR2I(60 * mm, fromMm(44.5)), 3 * mm, ref="KiKit_TO_5")
    feature = PanelDimensions(panel=False, frame=False, boards=False)
    panel.apply(feature)
    assert notesOf(panel.board) == \
        ["Dimensions in mm\nTooling holes: 1× Ø1.5 NPTH\nTooling holes: 1× Ø3 NPTH"]
    assert len(feature.items) == len(dimensionsOf(panel.board)) + 1


def test_deprecatedOptionStillWorks(tmp_path):
    board = panelize(tmp_path, None, post={"type": "auto", "dimensions": "true"})
    assert shown(board) == (Counter({"70 mm": 1}), Counter({"54 mm": 1}))


def test_deprecatedOptionEnablesPanel(tmp_path):
    board = panelize(tmp_path, {"type": "auto", **OFF}, post={"type": "auto", "dimensions": "true"})
    assert shown(board) == (Counter({"70": 1}), Counter({"54": 1}))


def test_layer(tmp_path):
    board = panelize(tmp_path, {"type": "auto", "layer": "User.2"})
    assert board.IsLayerEnabled(Layer.User_2)
    assert {d.GetLayer() for d in dimensionsOf(board)} == {int(Layer.User_2)}
    assert len([d for d in board.GetDrawings() if d.GetLayer() == Layer.User_2]) == len(dimensionsOf(board)) + 1


@pytest.mark.parametrize("layer", ["Edge.Cuts", "F.Cu", "F.Mask", "25", "nonsense"])
def test_manufacturingLayersAreRefused(layer):
    with pytest.raises(PresetError):
        DIMENSIONS_SECTION["layer"].validate(layer)


@pytest.mark.parametrize("option, value", [
    ("reference", "c"), ("units", "cm"), ("layer", Layer.F_Cu), ("textSize", fromMm(0.01))])
def test_invalidFeatureArguments(tmp_path, option, value):
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    with pytest.raises(RuntimeError):
        panel.apply(PanelDimensions(**{option: value}))


@pytest.mark.parametrize("posx, posy, warns", [
    ("50%", "50mm", False), ("50%", "5mm", True), ("50%", "150mm", True),
    ("40mm", "50mm", True), ("257mm", "50mm", True)])
def test_pageOverflowWarning(tmp_path, capfd, posx, posy, warns):
    panelize(tmp_path, {"type": "auto"}, page={"type": "A4", "posx": posx, "posy": posy})
    assert ("Dimensions do not fit the page" in capfd.readouterr().err) == warns


def test_pageOverflowWithoutStderr(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.stderr", None)
    panelize(tmp_path, {"type": "auto"}, page={"type": "A4", "posy": "5mm"})


def test_cutoutInRail(tmp_path):
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    panel.appendBoard(SOURCE, VECTOR2I(50 * mm, 50 * mm), origin=Origin.TopLeft, tolerance=5 * mm)
    panel.makeFrame(5 * mm, 5 * mm, 3 * mm, 3 * mm)
    panel.boardSubstrate.cut(box(55 * mm, fromMm(43.5), 60 * mm, 45 * mm))
    panel.apply(PanelDimensions(boards=False, panel=False))
    assert shown(panel.board) == (Counter({"2× 5": 1, "2× 3": 1}), Counter({"2× 5": 1, "2× 3": 1}))


def test_gapsToMultipleNeighbors(tmp_path):
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    # The rotated board is followed by a board on the right and by another one
    # that is further
    for x, y, angle in [(50, 76, 90), (70, 50, 0), (73, 70, 0)]:
        panel.appendBoard(SOURCE, VECTOR2I(x * mm, y * mm), origin=Origin.TopLeft,
                          rotationAngle=pcbnew.EDA_ANGLE(angle, pcbnew.DEGREES_T),
                          tolerance=5 * mm)
    panel.makeFrame(5 * mm, 5 * mm, 3 * mm, 3 * mm)
    panel.apply(PanelDimensions(panel=False, frame=False, boards=False))
    assert shown(panel.board) == (Counter({"2": 1, "5": 1}), Counter({"2": 1}))


def test_onlyNeighborsHaveGaps(tmp_path):
    board = panelize(tmp_path, {"type": "auto", **OFF, "gaps": "true"},
                     layout={"type": "grid", "rows": "3", "cols": "3", "space": "2mm"})
    assert shown(board) == (Counter({"2× 2": 1}), Counter({"2× 2": 1}))


@pytest.mark.parametrize("shift", [1, 3, 6])
def test_shiftedColumnsHaveNoFalseGaps(tmp_path, shift):
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    for col, row in itertools.product(range(3), range(2)):
        panel.appendBoard(SOURCE, VECTOR2I((50 + 28 * col) * mm, (50 + 20 * row + shift * (col % 2)) * mm),
                          origin=Origin.TopLeft, tolerance=5 * mm)
    panel.makeFrame(5 * mm, 5 * mm, 3 * mm, 3 * mm)
    panel.apply(PanelDimensions(panel=False, frame=False, boards=False))
    assert shown(panel.board) == (Counter({"2× 2": 1}), Counter({"2× 2": 1}))


def test_overlappingBoundingBoxesHideOtherBoards(tmp_path):
    board = panelize(tmp_path, {"type": "auto", **OFF, "gaps": "true"},
        layout={"type": "grid", "rows": "3", "cols": "3", "space": "-2mm", "rotation": "45deg"})
    assert shown(board) == (Counter(), Counter())


def test_extensionLinesStartAtFeatures(tmp_path):
    board = panelize(tmp_path, {"type": "auto", **OFF, "tooling": "true", "gaps": "true"}, tooling=TOOLING)
    bbox = board.GetBoardEdgesBoundingBox()
    size = bbox.GetWidth() - fromMm(0.1), bbox.GetHeight() - fromMm(0.1)
    origin = bbox.GetLeft() + fromMm(0.05), bbox.GetTop() + fromMm(0.05)
    for d in dimensionsOf(board):
        across = 1 if isHorizontal(d) else 0
        ends = sorted(round(toMm(min(p[across] - origin[across], origin[across] + size[across] - p[across])), 2)
                      for p in (d.GetStart(), d.GetEnd()))
        # Holes are 2.5 mm from the edge, boards are 8 mm
        assert ends == ([0, 2.5] if d.GetValueText().replace(",", ".").startswith("2.5") else [8, 8])


def test_spacesAreMeasuredFromBoards(tmp_path):
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    panel.appendBoard(SOURCE, VECTOR2I(50 * mm, 50 * mm), origin=Origin.TopLeft, tolerance=5 * mm)
    panel.makeFrame(5 * mm, 5 * mm, 3 * mm, 3 * mm)
    # Make the right rail narrower, so both spaces are drawn
    panel.boardSubstrate.cut(box(79 * mm, 47 * mm, 80 * mm, 71 * mm))
    panel.apply(PanelDimensions(panel=False, boards=False))
    spaces = {d.GetValueText(): [(toMm(p[0]), toMm(p[1])) for p in (d.GetStart(), d.GetEnd())]
              for d in dimensionsOf(panel.board)
              if isHorizontal(d) and d.GetValueText() in ("3", "4") and d.GetStart()[0] != 80 * mm}
    # The extension line on the side of the board starts at its corner, the other
    # one at the edge of the panel
    assert spaces == {
        "3": [pytest.approx((47, 42), abs=0.06), pytest.approx((50, 50), abs=0.06)],
        "4": [pytest.approx((76, 50), abs=0.06), pytest.approx((80, 42), abs=0.06)]}


def test_toolingOverBoards(tmp_path):
    board = panelize(tmp_path, {"type": "auto", **OFF, "tooling": "true"}, tooling=TOOLING,
                     **{**VCUT_PANEL, "framing": {"type": "none"}})
    assert shown(board) == (Counter({"2.5": 2}), Counter({"2.5": 2}))


def test_dimensionLinesAreOutsideOfPanel(tmp_path):
    board = panelize(tmp_path, {"type": "auto", "textsize": "2mm"}, tooling=TOOLING)
    bbox = board.GetBoardEdgesBoundingBox()
    for d in dimensionsOf(board):
        assert d.GetTextSize()[0] == fromMm(2)
        if isHorizontal(d):
            line = d.GetStart()[1] + d.GetHeight()
            distance = max(bbox.GetTop() - line, line - bbox.GetBottom())
        else:
            line = d.GetStart()[0] + d.GetHeight()
            distance = max(bbox.GetLeft() - line, line - bbox.GetRight())
        # The lines are on a regular grid derived from the text size
        assert distance > fromMm(4)
        assert abs((toMm(distance) + 0.05) % 4.8 - 0) < 0.01 or \
               abs((toMm(distance) + 0.05) % 4.8 - 4.8) < 0.01


@pytest.mark.parametrize("textsize", ["0.4mm", "1.5mm"])
def test_vcutLabelsAreNotCovered(tmp_path, textsize):
    board = panelize(tmp_path, {"type": "auto", "textsize": textsize}, tooling=TOOLING, fiducials=FIDUCIALS, **VCUT_PANEL)
    labels = [d.GetBoundingBox() for d in board.GetDrawings()
              if type(d.Cast()) is pcbnew.PCB_TEXT and d.GetText() == "V-CUT"]
    assert len(labels) == 5
    assert not any(b.Intersects(label) for b in textBoxes(board) for label in labels)


def test_distantDrawingIsIgnored(tmp_path):
    board = panelize(tmp_path, {"type": "auto"}, text={
        "type": "simple", "text": "Far", "anchor": "mt", "voffset": "-100mm", "layer": "Cmts.User"})
    top = board.GetBoardEdgesBoundingBox().GetTop()
    assert all(top - d.GetTextPos()[1] < fromMm(20) for d in dimensionsOf(board))


def test_userTextIsNotCovered(tmp_path):
    board = panelize(tmp_path, {"type": "auto"}, text={
        "type": "simple", "text": "Title of the panel", "anchor": "mt", "voffset": "-3mm",
        "width": "2mm", "height": "2mm", "layer": "Cmts.User"})
    title, = [d.GetBoundingBox() for d in board.GetDrawings()
              if type(d.Cast()) is pcbnew.PCB_TEXT and d.GetText() == "Title of the panel"]
    assert not any(b.Intersects(title) for b in textBoxes(board))


def test_panelOfPanelsIgnoresOriginalTooling(tmp_path):
    panelize(tmp_path, None, tooling=TOOLING)
    source = tmp_path / "source.kicad_pcb"
    (tmp_path / "panel.kicad_pcb").rename(source)
    output = str(tmp_path / "result.kicad_pcb")
    panel = Panel(output)
    panel.appendBoard(str(source), VECTOR2I(50 * mm, 50 * mm), tolerance=5 * mm,
                      refRenamer=lambda n, orig: orig)
    panel.makeFrame(5 * mm, 5 * mm, 3 * mm, 3 * mm)
    panel.addCornerTooling(4, fromMm(2), fromMm(2), fromMm(1))
    panel.apply(PanelDimensions(panel=False, frame=False, boards=False))
    assert shown(panel.board) == (Counter({"2": 2}), Counter({"2": 2}))
    assert notesOf(panel.board) == ["Dimensions in mm\nTooling holes: 4× Ø1 NPTH"]


def test_cliPassesOptions(tmp_path):
    output = str(tmp_path / "panel.kicad_pcb")
    result = CliRunner().invoke(panelizeCommand, [
        "--tabs", "full", "--cuts", "vcuts",
        "--dimensions", "auto; boards: false; units: inch", SOURCE, output])
    assert result.exit_code == 0, result.output
    assert shown(pcbnew.LoadBoard(output))[0] == Counter({"1.024": 1})
