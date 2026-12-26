import json
from pathlib import Path
import pcbnew
import pytest
from pcbnew import EDA_ANGLE, DEGREES_T
from kikit.annotations import TabAnnotation
from kikit.common import KiAngle, fromMm
from kikit.panelize import (
    Panel, GridPlacerBase, BasicGridPosition, OddEvenRowsPosition, addFrameFillets,
    OddEvenColumnPosition, OddEvenRowsColumnsPosition, prolongCut,
    netClassesDefaultFirst, renameRefs, cropZoneByPolygon, splitZoneByOutlines
)
from kikit.panelize_ui_impl import buildFraming, buildTabs, dummyFramingSubstrate, obtainPreset
from kikit.substrate import Substrate, linestringToKicad
from shapely.affinity import scale, translate
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union
from itertools import product
from math import sqrt
from types import SimpleNamespace


def test_grid_place_base_rotation():
    placer = GridPlacerBase()
    for (i, j) in ((0, 0), (0, 1), (1, 0), (1, 1), (2, 0), (2, 1)):
        rotation = placer.rotation(i, j)
        assert isinstance(rotation, KiAngle)
        assert rotation.AsDegrees() == EDA_ANGLE(0, DEGREES_T).AsDegrees()


def test_basic_grid_position_rotation():
    placer = BasicGridPosition(0, 0)
    for (i, j) in ((0, 0), (0, 1), (1, 0), (1, 1), (2, 0), (2, 1)):
        rotation = placer.rotation(i, j)
        assert isinstance(rotation, KiAngle)
        assert rotation.AsDegrees() == EDA_ANGLE(0, DEGREES_T).AsDegrees()


def test_odd_even_rows_position_rotation():
    placer = OddEvenRowsPosition(0, 0)
    for (i, j, expected_rot) in ((0, 0, EDA_ANGLE(0, DEGREES_T)),
                                 (0, 1, EDA_ANGLE(0, DEGREES_T)),
                                 (1, 0, EDA_ANGLE(180, DEGREES_T)),
                                 (1, 1, EDA_ANGLE(180, DEGREES_T)),
                                 (2, 0, EDA_ANGLE(0, DEGREES_T)),
                                 (2, 1, EDA_ANGLE(0, DEGREES_T))):
        rotation = placer.rotation(i, j)
        assert isinstance(rotation, KiAngle)
        assert rotation.AsDegrees() == expected_rot.AsDegrees()


def test_odd_even_columns_position_rotation():
    placer = OddEvenColumnPosition(0, 0)
    for (i, j, expected_rot) in ((0, 0, EDA_ANGLE(0, DEGREES_T)),
                                 (0, 1, EDA_ANGLE(180, DEGREES_T)),
                                 (1, 0, EDA_ANGLE(0, DEGREES_T)),
                                 (1, 1, EDA_ANGLE(180, DEGREES_T)),
                                 (2, 0, EDA_ANGLE(0, DEGREES_T)),
                                 (2, 1, EDA_ANGLE(180, DEGREES_T))):
        rotation = placer.rotation(i, j)
        assert isinstance(rotation, KiAngle)
        assert rotation.AsDegrees() == expected_rot.AsDegrees()


def test_odd_even_rows_columns_position_rotation():
    placer = OddEvenRowsColumnsPosition(0, 0)
    for (i, j, expected_rot) in ((0, 0, EDA_ANGLE(0, DEGREES_T)),
                                 (0, 1, EDA_ANGLE(180, DEGREES_T)),
                                 (1, 0, EDA_ANGLE(180, DEGREES_T)),
                                 (1, 1, EDA_ANGLE(0, DEGREES_T)),
                                 (2, 0, EDA_ANGLE(0, DEGREES_T)),
                                 (2, 1, EDA_ANGLE(180, DEGREES_T))):
        rotation = placer.rotation(i, j)
        assert isinstance(rotation, KiAngle)
        assert rotation.AsDegrees() == expected_rot.AsDegrees()


def test_prolongCut():
    line = LineString([(0, 0), (1, 1)])
    prolonged = prolongCut(line, 0.5)

    assert prolonged.coords[0] == pytest.approx((sqrt(2)/2 * -0.5, sqrt(2)/2 * -0.5))
    assert prolonged.coords[1] == pytest.approx((1 + sqrt(2)/2 * 0.5, 1 + sqrt(2)/2 * 0.5))


def test_makeVCutsIgnoresEmptyGeometry(tmp_path):
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))

    panel.makeVCuts([LineString([(0, 0), (0, 0)])])

    assert panel.hVCuts == set()
    assert panel.vVCuts == set()


def test_saveLeavesNoProjectLockFile(tmp_path):
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    panel.appendSubstrate(box(0, 0, fromMm(20), fromMm(20)))

    panel.save()

    assert list(tmp_path.glob("*.lck")) == []


def test_saveKeepsActiveProjectLoaded(tmp_path):
    activeProject = tmp_path / "active.kicad_pro"
    activeProject.write_text("{}")
    settingsManager = pcbnew.GetSettingsManager()
    settingsManager.LoadProject(str(activeProject))

    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    panel.appendSubstrate(box(0, 0, fromMm(20), fromMm(20)))
    panel.save()

    project = settingsManager.GetProject(str(activeProject))
    assert project is not None
    settingsManager.UnloadProject(project, False)


def test_saveTwice(tmp_path):
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    panel.appendBoard(Path(__file__).parents[1] / "resources/conn.kicad_pcb",
                      pcbnew.VECTOR2I(fromMm(50), fromMm(50)))

    results = []
    for _ in range(2):
        panel.save()
        board = pcbnew.LoadBoard(panel.filename)
        project = json.loads(Path(panel.getProFilepath()).read_text())
        results.append((len(board.GetDrawings()), len(board.GetFootprints()),
                        len(board.GetTracks()), project["net_settings"],
                        project["board"]["design_settings"]))
    assert results[0] == results[1]


@pytest.mark.skipif(not hasattr(pcbnew.BOARD, "AddVariant"), reason="requires KiCad 10")
@pytest.mark.parametrize("inherit_drc", [True, False])
def test_panel_preserves_variants(tmp_path, inherit_drc):
    source = tmp_path / "source.kicad_pcb"
    board = pcbnew.LoadBoard(str(Path(__file__).parents[1] / "resources/conn.kicad_pcb"))
    board.AddVariant("Assembly A")
    board.SetVariantDescription("Assembly A", "Without J3")
    footprint = next(x for x in board.GetFootprints() if x.GetReference() == "J3")
    variant = footprint.AddVariant("Assembly A")
    variant.SetDNP(True)
    variant.SetFieldValue("Value", "Variant value")
    board.Save(str(source))
    with open(source.with_suffix(".kicad_pro"), encoding="utf-8") as f:
        source_project = json.load(f)
    source_project["schematic"]["variants"] = [
        {"name": "Assembly A", "description": "Without J3"}]
    with open(source.with_suffix(".kicad_pro"), "w", encoding="utf-8") as f:
        json.dump(source_project, f)

    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    panel.appendBoard(source, pcbnew.VECTOR2I(fromMm(50), fromMm(50)),
                      inheritDrc=inherit_drc)
    panel.appendBoard(source, pcbnew.VECTOR2I(fromMm(150), fromMm(50)),
                      inheritDrc=inherit_drc)
    panel.save()

    output = pcbnew.LoadBoard(panel.filename)
    assert output.HasVariant("Assembly A")
    assert output.GetVariantDescription("Assembly A") == "Without J3"
    copied = [x for x in output.GetFootprints() if x.GetReference() == "J3"]
    assert len(copied) == 2
    assert all(x.GetDNPForVariant("Assembly A") for x in copied)
    assert all(x.GetFieldValueForVariant("Assembly A", "Value") == "Variant value"
               for x in copied)
    with open(panel.getProFilepath(), encoding="utf-8") as f:
        assert json.load(f)["schematic"]["variants"] == [
            {"name": "Assembly A", "description": "Without J3"}]


@pytest.mark.skipif(not hasattr(pcbnew.BOARD, "AddVariant"), reason="requires KiCad 10")
def test_panel_rejects_conflicting_variants(tmp_path):
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    for description in ("First", "Second"):
        source = tmp_path / f"{description}.kicad_pcb"
        board = pcbnew.LoadBoard(str(Path(__file__).parents[1] / "resources/conn.kicad_pcb"))
        board.AddVariant("Assembly A")
        board.SetVariantDescription("Assembly A", description)
        board.Save(str(source))
    panel.appendBoard(tmp_path / "First.kicad_pcb",
                      pcbnew.VECTOR2I(fromMm(50), fromMm(50)), inheritDrc=False)
    with pytest.raises(RuntimeError, match="Conflicting definitions"):
        panel.appendBoard(tmp_path / "Second.kicad_pcb",
                          pcbnew.VECTOR2I(fromMm(150), fromMm(50)), inheritDrc=False)


@pytest.mark.skipif(not hasattr(pcbnew.BOARD, "AddVariant"), reason="requires KiCad 10")
def test_panel_rejects_project_variant_mismatch(tmp_path):
    source = tmp_path / "source.kicad_pcb"
    board = pcbnew.LoadBoard(str(Path(__file__).parents[1] / "resources/conn.kicad_pcb"))
    board.AddVariant("Assembly A")
    board.Save(str(source))
    project_path = source.with_suffix(".kicad_pro")
    with open(project_path, encoding="utf-8") as f:
        project = json.load(f)
    project["schematic"]["variants"] = [{"name": "Other", "description": ""}]
    with open(project_path, "w", encoding="utf-8") as f:
        json.dump(project, f)

    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    with pytest.raises(RuntimeError, match="differ"):
        panel.appendBoard(source, pcbnew.VECTOR2I(fromMm(50), fromMm(50)))


@pytest.mark.skipif(not hasattr(pcbnew.BOARD, "AddVariant"), reason="requires KiCad 10")
def test_failed_append_does_not_add_variant(tmp_path):
    source = tmp_path / "source.kicad_pcb"
    incompatible = tmp_path / "incompatible.kicad_pcb"
    board = pcbnew.LoadBoard(str(Path(__file__).parents[1] / "resources/conn.kicad_pcb"))
    board.Save(str(source))
    board.AddVariant("Unused")
    board.GetDesignSettings().SetBoardThickness(fromMm(3))
    board.Save(str(incompatible))

    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    panel.appendBoard(source, pcbnew.VECTOR2I(fromMm(50), fromMm(50)), inheritDrc=False)
    with pytest.raises(RuntimeError, match="thickness"):
        panel.appendBoard(incompatible, pcbnew.VECTOR2I(fromMm(150), fromMm(50)),
                          inheritDrc=False)
    assert not panel.board.HasVariant("Unused")


def test_netClassesDefaultFirst():
    netClasses = [
        {"name": "Default"},
        {"name": "HV"},
        {"name": "Board_0-Default"},
        {"name": "Board_0-HV"},
        {"name": "Board_1-Default"},
        {"name": "Board_1-HV"},
    ]

    assert [x["name"] for x in netClassesDefaultFirst(netClasses)] == [
        "Default",
        "Board_0-Default",
        "Board_1-Default",
        "HV",
        "Board_0-HV",
        "Board_1-HV",
    ]


def test_addFrameFilletsDoesNotCrossOtherBoards():
    boardWidth = fromMm(10)
    boardHeight = fromMm(10)
    boardSpacing = fromMm(2)
    holeWidth = fromMm(3.5)
    holeHeight = fromMm(3)
    tabWidth = fromMm(3)
    fillet = fromMm(1)

    boards = []
    holeCenters = []
    for row in range(3):
        miny = row * (boardHeight + boardSpacing)
        maxy = miny + boardHeight
        hole = box(
            (boardWidth - holeWidth) / 2,
            miny + fromMm(3),
            (boardWidth + holeWidth) / 2,
            miny + fromMm(3) + holeHeight
        )
        substrate = Substrate([])
        substrate.union(box(0, miny, boardWidth, maxy).difference(hole))
        substrate.annotations.append(
            TabAnnotation(None, (boardWidth / 2, miny), (0, 1), tabWidth)
        )
        boards.append(substrate)
        holeCenters.append(Point(boardWidth / 2, miny + fromMm(4.5)))

    frame = box(0, -fromMm(4), boardWidth, -fromMm(2))
    debugPanel = SimpleNamespace(debugRawFrame=[], debugReverseTabs=[], boardSubstrate=Substrate([]))
    filletedFrame = addFrameFillets(frame, boards, fillet, debugPanel)
    panelGeometry = unary_union(
        [filletedFrame] + [substrate.substrates for substrate in boards]
    )

    assert len(debugPanel.debugReverseTabs) == 1
    assert all(not panelGeometry.contains(center) for center in holeCenters)


@pytest.mark.parametrize("split_outline", [False, True])
def test_circular_board_panel_precision(tmp_path, monkeypatch, split_outline):
    from collections import Counter
    from click.testing import CliRunner
    import numpy as np
    from kikit.ui import cli

    source = tmp_path / "circle.kicad_pcb"
    output = tmp_path / "panel.kicad_pcb"
    board = pcbnew.BOARD()
    if split_outline:
        angles = np.linspace(0, 2 * np.pi, 9)
        points = np.array([fromMm(50), fromMm(50)]) + fromMm(10) * np.column_stack(
            (np.cos(angles), np.sin(angles)))
        factory = Substrate([])
        edges = [factory._constructArc(*points[i:i+3]) for i in range(0, 8, 2)]
    else:
        circle = pcbnew.PCB_SHAPE()
        circle.SetShape(pcbnew.S_CIRCLE)
        circle.SetLayer(pcbnew.Edge_Cuts)
        circle.SetCenter(pcbnew.VECTOR2I(fromMm(50), fromMm(50)))
        circle.SetRadius(fromMm(10))
        edges = [circle]
    for edge in edges:
        edge.SetWidth(fromMm(0.05))
        board.Add(edge)
    board.Save(str(source))
    monkeypatch.setattr("kikit.common.fakeKiCADGui", lambda: None)
    result = CliRunner().invoke(cli, [
        "panelize", "--layout", "grid; rows: 2; cols: 3; space: 2mm",
        "--tabs", "fixed; width: 1.5mm; fillet: 1mm",
        "--framing", "frame; width: 5mm; space: 3mm",
        "--post", "reconstructarcs: true; edgewidth: 0.05mm", str(source), str(output)
    ])
    assert result.exit_code == 0, result.output
    panel = pcbnew.LoadBoard(str(output))
    edges = [e for e in panel.GetDrawings() if e.GetLayer() == pcbnew.Edge_Cuts]
    endpoints = Counter(tuple(p) for e in edges for p in [e.GetStart(), e.GetEnd()])
    assert set(endpoints.values()) == {2}
    arcs = [e for e in edges if e.GetShape() == pcbnew.S_ARC]
    board_arcs = [e for e in arcs if e.GetRadius() > fromMm(5)]
    fillets = [e for e in arcs if e.GetRadius() < fromMm(5)]
    assert len(board_arcs) == 24
    assert len(fillets) >= 48
    # Check the saved/reloaded geometry, including KiCad's arc rounding.
    assert max(abs(e.GetRadius() - fromMm(10)) for e in board_arcs) <= 100
    assert max(abs(e.GetRadius() - fromMm(1)) for e in fillets) <= 100


@pytest.mark.parametrize("angle", [0, 13, 90])
@pytest.mark.parametrize("curved", [False, True])
def test_cachedSourceOutlineMatchesReconstruction(tmp_path, angle, curved):
    import numpy as np
    source = tmp_path / "source.kicad_pcb"
    board = pcbnew.NewBoard(str(source))
    center = np.array([fromMm(20), fromMm(30)])
    if curved:
        shape = pcbnew.PCB_SHAPE(board)
        shape.SetShape(pcbnew.S_CIRCLE)
        shape.SetCenter(pcbnew.VECTOR2I(*map(int, center)))
        shape.SetRadius(fromMm(10))
        shape.SetLayer(pcbnew.Edge_Cuts)
        board.Add(shape)
    else:
        angles = np.linspace(0, 2 * np.pi, 513)
        radii = fromMm(10) + fromMm(2) * np.sin(5 * angles)
        points = np.rint(center + radii[:, None] * np.column_stack((np.cos(angles), np.sin(angles)))).astype(int)
        for a, b in zip(points, points[1:]):
            shape = pcbnew.PCB_SHAPE(board)
            shape.SetShape(pcbnew.S_SEGMENT)
            shape.SetStart(pcbnew.VECTOR2I(*map(int, a)))
            shape.SetEnd(pcbnew.VECTOR2I(*map(int, b)))
            shape.SetLayer(pcbnew.Edge_Cuts)
            board.Add(shape)
    board.Save(str(source))
    cached = Panel(str(tmp_path / "cached.kicad_pcb"))
    reference = Panel(str(tmp_path / "reference.kicad_pcb"))
    sourceArea = pcbnew.BOX2I(pcbnew.VECTOR2I(0, 0), pcbnew.VECTOR2I(fromMm(50), fromMm(50)))
    for x, y in [(50, 50), (100, 100), (150, 75)]:
        reference._sourceSubstrates.clear()
        for panel in [cached, reference]:
            panel.appendBoard(source, pcbnew.VECTOR2I(fromMm(x), fromMm(y)),
                              sourceArea=sourceArea, rotationAngle=EDA_ANGLE(angle, DEGREES_T))
        a, b = cached.substrates[-1], reference.substrates[-1]
        assert a.substrates.equals_exact(b.substrates, 0)
        assert len(a.circles) == len(b.circles)
        for ca, cb in zip(a.circles, b.circles):
            for va, vb in zip(ca, cb):
                assert np.array_equal(va, vb)
        probe = (fromMm(x), fromMm(y))
        assert np.array_equal(a.backToSource(probe), b.backToSource(probe))

    if curved:
        import os
        oldStat = source.stat()
        shape.SetRadius(fromMm(8))
        board.Save(str(source))
        os.utime(source, ns=(oldStat.st_atime_ns, oldStat.st_mtime_ns))
        reference._sourceSubstrates.clear()
        for panel in [cached, reference]:
            panel.appendBoard(source, pcbnew.VECTOR2I(fromMm(200), fromMm(125)),
                              sourceArea=sourceArea, rotationAngle=EDA_ANGLE(angle, DEGREES_T))
        assert cached.substrates[-1].substrates.equals_exact(reference.substrates[-1].substrates, 0)



def test_saveWithoutRefillMatchesRefillPath(tmp_path):
    from collections import Counter
    source = Path(__file__).parents[1] / "resources/conn.kicad_pcb"
    snapshots = []
    for refill in [False, True]:
        panel = Panel(str(tmp_path / f"panel-{refill}.kicad_pcb"))
        for x in [50, 100]:
            panel.appendBoard(source, pcbnew.VECTOR2I(fromMm(x), fromMm(50)))
        panel.save(reconstructArcs=True, refillAllZones=refill)
        result = pcbnew.LoadBoard(panel.filename)
        edges = Counter((s.GetShape(), tuple(s.GetStart()), tuple(s.GetEnd()),
                         tuple(s.GetCenter()),
                         s.GetRadius() if s.GetShape() in [pcbnew.S_ARC, pcbnew.S_CIRCLE] else 0, s.GetWidth())
                        for s in result.GetDrawings() if s.GetLayer() == pcbnew.Edge_Cuts)
        footprints = sorted((f.GetReference(), tuple(f.GetPosition()), f.GetOrientation().AsDegrees())
                            for f in result.GetFootprints())
        nets = sorted(str(n) for n in result.GetNetInfo().NetsByName())
        project = json.loads(Path(panel.getProFilepath()).read_text())
        snapshots.append((edges, footprints, nets, project["net_settings"],
                          project["board"]["design_settings"]))
        assert not any(s.GetLayer() == pcbnew.Edge_Cuts for s in panel.board.GetDrawings())
    assert snapshots[0] == snapshots[1]


def railedPanel(tmp_path):
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    panel.appendBoard(Path(__file__).parents[1] / "resources/conn.kicad_pcb",
                      pcbnew.VECTOR2I(fromMm(100), fromMm(100)))
    return panel


@pytest.mark.parametrize("space", [None, 0, fromMm(3)])
def test_railsTbExtendToMinWidth(tmp_path, space):
    panel = railedPanel(tmp_path)
    minx, _, maxx, _ = panel.boardsBBox()

    panel.makeRailsTb(fromMm(5), vspace=space,
                      minWidth=fromMm(120), minHeight=fromMm(110))

    newMinx, newMiny, newMaxx, newMaxy = panel.panelBBox()
    assert newMaxx - newMinx == pytest.approx(fromMm(120), abs=2)
    assert newMaxy - newMiny == pytest.approx(fromMm(110), abs=2)
    assert minx - newMinx == pytest.approx(newMaxx - maxx, abs=2)
    assert not panel.hasErrors()


@pytest.mark.parametrize("space", [None, 0, fromMm(3)])
def test_railsLrExtendToMinHeight(tmp_path, space):
    panel = railedPanel(tmp_path)
    _, miny, _, maxy = panel.boardsBBox()

    panel.makeRailsLr(fromMm(5), hspace=space,
                      minHeight=fromMm(110), minWidth=fromMm(120))

    newMinx, newMiny, newMaxx, newMaxy = panel.panelBBox()
    assert newMaxx - newMinx == pytest.approx(fromMm(120), abs=2)
    assert newMaxy - newMiny == pytest.approx(fromMm(110), abs=2)
    assert miny - newMiny == pytest.approx(newMaxy - maxy, abs=2)
    assert not panel.hasErrors()


def test_railsReportExceededSize(tmp_path):
    panel = railedPanel(tmp_path)
    panel.makeRailsTb(fromMm(5), maxWidth=fromMm(10))
    assert panel.hasErrors()

    panel = railedPanel(tmp_path)
    panel.makeRailsLr(fromMm(5), maxHeight=fromMm(10))
    assert panel.hasErrors()


def test_railsAcceptPositionalSpace(tmp_path):
    panel = railedPanel(tmp_path)
    _, miny, _, maxy = panel.boardsBBox()
    panel.makeRailsTb(fromMm(5), 0, None, fromMm(3))
    assert panel.panelBBox()[3] - panel.panelBBox()[1] == pytest.approx(
        maxy - miny + fromMm(16), abs=2)

    panel = railedPanel(tmp_path)
    minx, _, maxx, _ = panel.boardsBBox()
    panel.makeRailsLr(fromMm(5), 0, None, fromMm(3))
    assert panel.panelBBox()[2] - panel.panelBBox()[0] == pytest.approx(
        maxx - minx + fromMm(16), abs=2)


def test_bake_ref_keeps_hidden_references_hidden():
    board = pcbnew.BOARD()
    for name, visible in (("R1", True), ("R2", False)):
        footprint = pcbnew.FOOTPRINT(board)
        footprint.SetReference(name)
        footprint.Reference().SetVisible(visible)
        board.Add(footprint)

    renameRefs(board, lambda x: f"B0-{x}", True)

    assert [x.GetText() for x in board.GetDrawings()] == ["R1"]
    assert {x.GetReference(): x.Reference().IsVisible()
            for x in board.GetFootprints()} == {"B0-R1": False, "B0-R2": False}


# U-shaped board; its arms are 10 and 8 mm wide
SPLIT_BOARD = [(0, 0), (10, 0), (10, 15), (22, 15), (22, 0), (30, 0), (30, 20), (0, 20)]

def mm(x, y):
    return pcbnew.VECTOR2I(fromMm(x), fromMm(y))

def buildSplitZoneBoard(path, pads=(), bottomPads=(), islandRemoval=pcbnew.ISLAND_REMOVAL_MODE_ALWAYS,
                        zoneArea=(-2, -2, 32, 5), ruleArea=False, layers=(pcbnew.F_Cu,)):
    """
    Build a board with a filled zone over both arms of the board
    """
    board = pcbnew.NewBoard(str(path))
    for start, end in zip(SPLIT_BOARD, SPLIT_BOARD[1:] + SPLIT_BOARD[:1]):
        edge = pcbnew.PCB_SHAPE(board)
        edge.SetShape(pcbnew.SHAPE_T_SEGMENT)
        edge.SetLayer(pcbnew.Edge_Cuts)
        edge.SetStart(mm(*start))
        edge.SetEnd(mm(*end))
        board.Add(edge)
    net = pcbnew.NETINFO_ITEM(board, "GND")
    board.Add(net)
    for x, y in [*pads, *bottomPads]:
        footprint = pcbnew.FOOTPRINT(board)
        pad = pcbnew.PAD(footprint)
        pad.SetShape(pcbnew.PAD_SHAPE_CIRCLE)
        pad.SetAttribute(pcbnew.PAD_ATTRIB_PTH)
        pad.SetSize(mm(1.6, 1.6))
        pad.SetDrillSize(mm(0.8, 0.8))
        pad.SetLayerSet(pcbnew.PAD.PTHMask())
        if (x, y) in bottomPads:
            pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
            layerSet = pcbnew.LSET()
            layerSet.AddLayer(pcbnew.B_Cu)
            pad.SetLayerSet(layerSet)
        footprint.Add(pad)
        board.Add(footprint)
        footprint.SetPosition(mm(x, y))
        pad.SetNet(net)
    zone = pcbnew.ZONE(board)
    layerSet = pcbnew.LSET()
    for layer in layers:
        layerSet.AddLayer(layer)
    zone.SetLayerSet(layerSet)
    zone.Outline().AddOutline(linestringToKicad(
        box(*[fromMm(x) for x in zoneArea]).exterior))
    zone.SetNet(net)
    zone.SetIslandRemovalMode(islandRemoval)
    zone.SetIsRuleArea(ruleArea)
    board.Add(zone)
    board.BuildConnectivity()
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    board.Save(str(path))
    return board

def panelizeSplitZone(tmp_path, refill, rotation=0, **kwargs):
    """
    Return list of (outline area, filled area) in mm^2 per zone in saved panel
    """
    # The board has to outlive the panel, KiCAD ties it to the project
    source = buildSplitZoneBoard(tmp_path / "board.kicad_pcb", **kwargs)
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    panel.appendBoard(str(tmp_path / "board.kicad_pcb"), mm(50, 50),
                      tolerance=fromMm(5),
                      rotationAngle=EDA_ANGLE(rotation, DEGREES_T))
    panel.save(refillAllZones=refill)
    result = pcbnew.LoadBoard(str(tmp_path / "panel.kicad_pcb"))
    assert all(z.Outline().OutlineCount() == 1 for z in result.Zones())
    return sorted(((z.Outline().Area() / 1e12,
                    sum(z.GetFilledPolysList(l).Area() / 1e12
                        for l in z.GetLayerSet().Seq()))
                   for z in result.Zones()), reverse=True)


@pytest.mark.parametrize("refill", [False, True])
@pytest.mark.parametrize("rotation", [0, 90])
def test_split_zone_survives_save(tmp_path, refill, rotation):
    zones = panelizeSplitZone(tmp_path, refill, rotation, pads=[(5, 2.5), (26, 2.5)])
    assert [a for a, _ in zones] == pytest.approx([50, 40], abs=0.1)
    # Each zone has only its own fill
    assert all(0.6 * area < fill < area for area, fill in zones)


@pytest.mark.parametrize("refill", [False, True])
@pytest.mark.parametrize("pad, area", [((5, 2.5), 50), ((26, 2.5), 40)])
def test_split_zone_keeps_islands_removed(tmp_path, refill, pad, area):
    zones = panelizeSplitZone(tmp_path, refill, pads=[pad])
    assert [a for a, _ in zones] == pytest.approx([area], abs=0.1)
    assert 0.6 * area < zones[0][1] < area


def test_split_zone_removes_islands_per_layer(tmp_path):
    # The right arm is connected only on the bottom
    source = buildSplitZoneBoard(tmp_path / "board.kicad_pcb", pads=[(5, 2.5)],
                                 bottomPads=[(26, 2.5)], layers=(pcbnew.F_Cu, pcbnew.B_Cu))
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    panel.appendBoard(str(tmp_path / "board.kicad_pcb"), mm(50, 50), tolerance=fromMm(5))
    zones = sorted(panel.board.Zones(), key=lambda z: z.Outline().Area(), reverse=True)
    assert [list(z.GetLayerSet().Seq()) for z in zones] == [
        [pcbnew.F_Cu, pcbnew.B_Cu], [pcbnew.B_Cu]]


def test_split_zone_keeps_requested_islands(tmp_path):
    zones = panelizeSplitZone(tmp_path, True, pads=[(5, 2.5)],
                              islandRemoval=pcbnew.ISLAND_REMOVAL_MODE_NEVER)
    assert [a for a, _ in zones] == pytest.approx([50, 40], abs=0.1)
    assert all(fill > 0.6 * area for area, fill in zones)


def test_split_rule_area(tmp_path):
    zones = panelizeSplitZone(tmp_path, True, ruleArea=True)
    assert [a for a, _ in zones] == pytest.approx([50, 40], abs=0.1)


@pytest.mark.parametrize("zoneArea", [
    (12, 2, 20, 8),  # In the notch
    (10, 2, 20, 8),  # In the notch, touching an edge
    (10, 2, 22, 8)]) # In the notch, touching two edges
def test_zone_outside_board_is_dropped(tmp_path, zoneArea):
    assert panelizeSplitZone(tmp_path, True, zoneArea=zoneArea) == []


@pytest.mark.parametrize("x", [5, 26])
def test_split_zone_keeps_drc_exclusions(tmp_path, x):
    source = buildSplitZoneBoard(tmp_path / "board.kicad_pcb", pads=[(5, 2.5), (26, 2.5)])
    zoneId = source.Zones()[0].m_Uuid.AsString()
    exclusion = f"isolated_copper|{fromMm(x)}|{fromMm(1)}|{zoneId}|00000000-0000-0000-0000-000000000000"
    resources = Path(__file__).parent.parent / "resources"
    project = json.loads((resources / "conn.kicad_pro").read_text(encoding="utf-8"))
    project["board"]["design_settings"]["drc_exclusions"] = [exclusion]
    (tmp_path / "board.kicad_pro").write_text(json.dumps(project), encoding="utf-8")
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    panel.appendBoard(str(tmp_path / "board.kicad_pcb"), mm(50, 50), tolerance=fromMm(5))
    (mapped,) = panel.drcExclusions
    (zoneItem,) = mapped.objects
    zones = {z.m_Uuid.AsString(): z for z in panel.board.Zones()}
    assert zones[zoneItem.m_Uuid.AsString()].Outline().Contains(mapped.position)


def buildFilledZone(outline, fills):
    """
    Build a zone with given fill; fills is a dictionary layer -> list of islands
    """
    board = pcbnew.BOARD()
    net = pcbnew.NETINFO_ITEM(board, "GND")
    board.Add(net)
    zone = pcbnew.ZONE(board)
    zone.SetNet(net)
    layerSet = pcbnew.LSET()
    for layer in fills:
        layerSet.AddLayer(layer)
    zone.SetLayerSet(layerSet)
    zone.Outline().AddOutline(linestringToKicad(outline.exterior))
    for layer, islands in fills.items():
        polys = pcbnew.SHAPE_POLY_SET()
        for island in islands:
            polys.AddOutline(linestringToKicad(island.exterior))
        zone.SetFilledPolysList(layer, polys)
    zone.SetIsFilled(True)
    board.Add(zone)
    return board, zone

def mmBox(*args):
    return box(*[fromMm(x) for x in args])

def fillAreas(zones):
    return [{l: round(z.GetFilledPolysList(l).Area() / 1e12, 1) for l in z.GetLayerSet().Seq()}
            for z in zones]

ARMS = unary_union([mmBox(0, 0, 10, 5), mmBox(22, 0, 30, 5)])

def test_crop_zone_keeps_in_place_behavior():
    # Third-party scripts can ignore the result
    board, zone = buildFilledZone(mmBox(-2, -2, 32, 5), {pcbnew.F_Cu: [mmBox(23, 1, 29, 4)]})
    assert cropZoneByPolygon(zone, ARMS) is None
    assert zone.Outline().OutlineCount() == 2
    assert fillAreas([zone]) == [{pcbnew.F_Cu: 18}]


def test_split_zone_with_hole():
    board, zone = buildFilledZone(mmBox(-2, -2, 32, 5), {pcbnew.F_Cu: []})
    zone.Outline().AddHole(linestringToKicad(mmBox(3, 1, 5, 3).exterior))
    cropZoneByPolygon(zone, ARMS)
    zones = splitZoneByOutlines(zone)
    assert zones[0].m_Uuid.AsString() == zone.m_Uuid.AsString()
    assert sorted((round(z.Outline().Area() / 1e12, 1), z.Outline().HoleCount(0))
                  for z in zones) == [(40, 0), (46, 1)]


def test_split_zone_with_emptied_layer():
    # KiCad 9 can remove all the islands from a layer when the zone is connected
    # on another one
    board, zone = buildFilledZone(mmBox(-2, -2, 32, 5), {
        pcbnew.F_Cu: [], pcbnew.B_Cu: [mmBox(1, 1, 9, 4)]})
    cropZoneByPolygon(zone, ARMS)
    assert fillAreas(splitZoneByOutlines(zone)) == [{pcbnew.F_Cu: 0, pcbnew.B_Cu: 24}]


def test_split_zone_with_outdated_fill():
    # The fill was created before the notch was added
    board, zone = buildFilledZone(mmBox(-2, -2, 32, 5), {pcbnew.F_Cu: [mmBox(1, 1, 29, 4)]})
    cropZoneByPolygon(zone, ARMS)
    areas = fillAreas(splitZoneByOutlines(zone))
    assert sorted(a[pcbnew.F_Cu] for a in areas) == [21, 27]


@pytest.mark.parametrize("connection", ["pad", "via", "track", "shape", "other net", "other layer"])
def test_split_zone_keeps_connected_piece(connection):
    # The item was added after the zone was filled
    board, zone = buildFilledZone(mmBox(-2, -2, 32, 5), {pcbnew.F_Cu: [mmBox(1, 1, 9, 4)]})
    if connection == "pad":
        footprint = pcbnew.FOOTPRINT(board)
        board.Add(footprint)
        item = pcbnew.PAD(footprint)
        item.SetSize(mm(1, 1))
        item.SetLayerSet(pcbnew.PAD.SMDMask())
        footprint.Add(item)
        item.SetPosition(mm(26, 2.5))
    elif connection == "via":
        item = pcbnew.PCB_VIA(board)
        item.SetPosition(mm(26, 2.5))
        board.Add(item)
    elif connection == "shape":
        item = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_SEGMENT)
        item.SetStart(mm(26, 2.5))
        item.SetEnd(mm(26, 18))
        item.SetLayer(pcbnew.F_Cu)
        board.Add(item)
    else:
        item = pcbnew.PCB_TRACK(board)
        item.SetStart(mm(26, 2.5))
        item.SetEnd(mm(26, 18))
        item.SetLayer(pcbnew.B_Cu if connection == "other layer" else pcbnew.F_Cu)
        board.Add(item)
    if connection != "other net":
        item.SetNet(zone.GetNet())
    cropZoneByPolygon(zone, ARMS)
    kept = {"pad": 2, "via": 2, "track": 2, "shape": 2}.get(connection, 1)
    assert len(splitZoneByOutlines(zone, [item])) == kept


def test_split_zone_keeps_pieces_when_islands_are_not_removed():
    board, zone = buildFilledZone(mmBox(-2, -2, 32, 5), {pcbnew.F_Cu: [mmBox(1, 1, 9, 4)]})
    zone.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_NEVER)
    cropZoneByPolygon(zone, ARMS)
    assert len(splitZoneByOutlines(zone)) == 2


def test_split_zone_filled_only_on_other_board():
    board, zone = buildFilledZone(mmBox(-2, -2, 60, 5), {pcbnew.F_Cu: [mmBox(40, 1, 50, 4)]})
    cropZoneByPolygon(zone, ARMS)
    assert splitZoneByOutlines(zone) == []


def test_split_zone_ignores_slivers():
    board, zone = buildFilledZone(mmBox(-2, -2, 32, 5), {pcbnew.F_Cu: []})
    cropZoneByPolygon(zone, unary_union([ARMS, box(fromMm(12), 0, fromMm(12) + 2, fromMm(5))]))
    assert zone.Outline().OutlineCount() == 3
    assert len(splitZoneByOutlines(zone)) == 2


def test_split_zone_ignores_fill_of_other_board():
    board, zone = buildFilledZone(mmBox(-2, -2, 60, 5), {
        pcbnew.F_Cu: [mmBox(1, 1, 9, 4), mmBox(40, 1, 50, 4)]})
    cropZoneByPolygon(zone, ARMS)
    assert fillAreas(splitZoneByOutlines(zone)) == [{pcbnew.F_Cu: 24}]


def test_split_zone_keeps_island_flags():
    board, zone = buildFilledZone(mmBox(-2, -2, 32, 5), {
        pcbnew.F_Cu: [mmBox(1, 1, 9, 4), mmBox(23, 1, 29, 4)]})
    zone.SetIsIsland(pcbnew.F_Cu, 1)
    cropZoneByPolygon(zone, ARMS)
    flags = {fill[pcbnew.F_Cu]: z.IsIsland(pcbnew.F_Cu, 0)
             for z in splitZoneByOutlines(zone) for fill in fillAreas([z])}
    assert flags == {24: False, 18: True}


def buildFullTabsPanel(tmp_path, shape, spacing=0, columns=2, rows=2):
    """
    Build full tabs for a grid of boards of the given shape (in mm). Return the
    panel, the cuts and a function that takes a shape in the coordinates of the
    source board and returns its copy for every board in the panel.
    """
    minx, miny, maxx, maxy = shape.bounds
    offsets = [(c * fromMm(maxx - minx + spacing), r * fromMm(maxy - miny + spacing))
        for c in range(columns) for r in range(rows)]
    def place(geometry):
        geometry = scale(geometry, fromMm(1), fromMm(1), origin=(0, 0))
        return [translate(geometry, *o) for o in offsets]

    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    for geometry in place(shape):
        s = Substrate([])
        s.union(geometry)
        panel.substrates.append(s)
        panel.appendSubstrate(geometry)
    panel.buildPartitionLineFromBB()
    cuts = panel.buildFullTabs(fromMm(1))
    return panel, cuts, place


@pytest.mark.parametrize("spacing", [0, 2, 5])
@pytest.mark.parametrize("feature", [
    box(7, 0, 13, 8),    # Notch in the edge
    box(9.5, 0, 10.5, 8),# Narrow notch in the edge
    box(14, 0, 20, 6),   # Notch in the corner
    box(8, 0, 20, 12),   # L-shaped board
    box(9.25, 6, 10.75, 14), # Internal slot
])
def test_buildFullTabsKeepsBoardFeatures(tmp_path, feature, spacing):
    panel, _, place = buildFullTabsPanel(
        tmp_path, box(0, 0, 20, 20).difference(feature), spacing)

    substrate = panel.boardSubstrate.substrates
    for f in place(feature):
        assert not substrate.intersects(f.buffer(-fromMm(0.01)))


@pytest.mark.parametrize("spacing", [0, 2, 5])
def test_buildFullTabsFillsGapsBetweenRoundedCorners(tmp_path, spacing):
    panel, _, _ = buildFullTabsPanel(tmp_path, box(2, 2, 18, 18).buffer(2), spacing)

    assert isinstance(panel.boardSubstrate.substrates, Polygon)
    assert len(panel.boardSubstrate.substrates.interiors) == 0


@pytest.mark.parametrize("feature, cutout", [
    (box(7, 0, 13, 8), [box(7, -1, 13, 8)]),
    (box(14, 14, 20, 20), [box(14, 14, 21, 21)]),
])
def test_buildFullTabsExtendsPocketsIntoTabs(tmp_path, feature, cutout):
    # Rounded corners have to be filled even in the presence of pockets
    shape = box(2, 2, 18, 18).buffer(2).difference(feature)
    panel, _, place = buildFullTabsPanel(tmp_path, shape, spacing=5, columns=3, rows=3)

    # Check the board in the middle (offsets are column-wise)
    around = place(box(-2.4, -2.4, 22.4, 22.4))[4]
    expected = around.difference(unary_union([place(c)[4] for c in cutout]))
    actual = panel.boardSubstrate.substrates.intersection(around)
    assert not panel.hasErrors()
    assert actual.symmetric_difference(expected).area < fromMm(0.1) ** 2


@pytest.mark.parametrize("step", [1e-6, 1e-3, 0.02])
def test_buildFullTabsIgnoresTinyStepsInOutline(tmp_path, step):
    # The top side right to the pocket is slightly off the bounding box
    pocket = box(7, 0, 13, 8)
    shape = box(2, 2, 18, 18).buffer(2).difference(unary_union([pocket, box(13, 0, 20, step)]))
    panel, _, place = buildFullTabsPanel(tmp_path, shape, spacing=5, columns=3, rows=3)

    around = place(box(-2.4, -2.4, 22.4, 22.4))[4]
    expected = around.difference(place(box(7, -1, 13, 8))[4])
    actual = panel.boardSubstrate.substrates.intersection(around)
    assert not panel.hasErrors()
    assert actual.symmetric_difference(expected).area < fromMm(0.1) ** 2


def test_buildFullTabsExtendsPocketsIntoBackbone(tmp_path):
    # There is no space between the boards and the backbone (#593)
    pocket = box(0, 5, 3, 15)
    boards = [box(0, 0, 20, 20).difference(pocket), box(26, 0, 46, 20).difference(translate(pocket, 26))]
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    for board in boards:
        s = Substrate([])
        s.union(scale(board, fromMm(1), fromMm(1), origin=(0, 0)))
        panel.substrates.append(s)
        panel.appendSubstrate(s.substrates)
    panel.buildPartitionLineFromBB()
    panel.renderBackbone(fromMm(6), 0, True, True)
    panel.buildFullTabs(fromMm(1))

    expected = unary_union([*boards, box(20, 0, 26, 20)]).difference(box(25, 5, 26, 15))
    expected = scale(expected, fromMm(1), fromMm(1), origin=(0, 0))
    actual = panel.boardSubstrate.substrates
    assert actual.symmetric_difference(expected).area < fromMm(0.1) ** 2


@pytest.mark.parametrize("space", [0, 0.4, 3])
@pytest.mark.parametrize("framing", ["frame", "railstb", "railslr"])
def test_buildFullTabsExtendsPocketsIntoFraming(tmp_path, framing, space):
    pockets = [box(0, 5, 3, 15), box(5, 17, 15, 20)] # Left and bottom side
    board = box(0, 0, 20, 20).difference(unary_union(pockets))
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    s = Substrate([])
    s.union(scale(board, fromMm(1), fromMm(1), origin=(0, 0)))
    panel.substrates.append(s)
    panel.appendSubstrate(s.substrates)
    preset = obtainPreset([], framing={"type": framing, "space": f"{space}mm",
        "width": "5mm"}, tabs={"type": "full", "cutout": "1mm"})
    panel.buildPartitionLineFromBB(dummyFramingSubstrate(panel.substrates, preset))
    buildTabs(preset, panel, panel.substrates, [])
    buildFraming(preset, panel)

    horizontal, vertical = framing != "railstb", framing != "railslr"
    w = 5 + space
    expected = box(-w * horizontal, -w * vertical, 20 + w * horizontal, 20 + w * vertical)
    cutouts = list(pockets)
    if horizontal:
        cutouts.append(box(-1, 5, 0, 15))
    if vertical:
        cutouts.append(box(5, 20, 15, 21))
    expected = expected.difference(unary_union(cutouts))
    expected = scale(expected, fromMm(1), fromMm(1), origin=(0, 0))
    actual = panel.boardSubstrate.substrates
    assert actual.is_valid
    assert actual.symmetric_difference(expected).area < fromMm(0.1) ** 2


def test_buildFullTabsKeepsUserMaterialInPockets(tmp_path):
    board = box(0, 0, 20, 20).difference(box(0, 5, 3, 15))
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    for offset in (0, 30):
        s = Substrate([])
        s.union(scale(translate(board, offset), fromMm(1), fromMm(1), origin=(0, 0)))
        panel.substrates.append(s)
        panel.appendSubstrate(s.substrates)
    panel.buildPartitionLineFromBB()
    panel.renderBackbone(fromMm(4), 0, False, False)
    bridge = scale(box(28, 9, 33.5, 11), fromMm(1), fromMm(1), origin=(0, 0))
    panel.appendSubstrate(bridge)
    panel.buildFullTabs(fromMm(1))

    assert bridge.difference(panel.boardSubstrate.substrates).area < fromMm(0.01) ** 2


@pytest.mark.parametrize("tabs", ["full", "fixed"])
@pytest.mark.parametrize("framing", ["frame", "tightframe", "railstb", "railslr"])
def test_framingWithZeroWidth(tmp_path, framing, tabs):
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    s = Substrate([])
    s.union(box(0, 0, fromMm(20), fromMm(20)))
    panel.substrates.append(s)
    panel.appendSubstrate(s.substrates)
    preset = obtainPreset([], framing={"type": framing, "space": "3mm", "width": "0mm"},
        tabs={"type": tabs})
    dummy = dummyFramingSubstrate(panel.substrates, preset)
    panel.buildPartitionLineFromBB(dummy)
    buildTabs(preset, panel, panel.substrates, dummy)
    buildFraming(preset, panel)
    assert panel.boardSubstrate.substrates.is_valid


@pytest.mark.parametrize("disabled", ["h", "v"])
def test_fixedTabsIgnoreWidthOfDisabledDirection(tmp_path, disabled):
    def cuts(name, width):
        panel = Panel(str(tmp_path / f"{name}.kicad_pcb"))
        for x, y in product([0, 23], repeat=2):
            s = Substrate([])
            s.union(box(*[fromMm(v) for v in (x, y, x + 20, y + 20)]))
            panel.substrates.append(s)
            panel.appendSubstrate(s.substrates)
        preset = obtainPreset([], tabs={"type": "fixed",
            f"{disabled}count": "0", f"{disabled}width": width})
        panel.buildPartitionLineFromBB()
        return [c.wkt for c in buildTabs(preset, panel, panel.substrates, [])]

    expected = cuts("reference", "1mm")
    assert len(expected) == 4
    assert cuts("zero", "0mm") == expected


def test_buildFullTabsCutsWholeTiltedSide(tmp_path):
    shape = Polygon([(0, 0.4), (100, 0), (100, 20), (0, 20)])
    panel, cuts, _ = buildFullTabsPanel(tmp_path, shape, spacing=3, columns=1, rows=2)

    assert not panel.hasErrors()
    assert len(cuts) == 2
    assert all(cut.length > fromMm(99.9) for cut in cuts)


def test_buildFullTabsReportsCurvedSide(tmp_path):
    # The right side is an arc; the left one is flat
    shape = box(0, 0, 10, 20).union(Point(10, 10).buffer(10))
    hole = box(5, 8, 7, 12)
    panel, cuts, place = buildFullTabsPanel(tmp_path, shape.difference(hole), rows=1)

    assert panel.hasErrors()
    for h in place(hole):
        assert panel.boardSubstrate.substrates.intersection(h).area == 0
    # The cut has to be between the boards, not on the outer side of the panel
    assert all(abs(x - fromMm(20)) < fromMm(0.01) for cut in cuts for x, _ in cut.coords)


@pytest.mark.parametrize("post", ["millradius: 0.5mm", "millradius: 1mm", "millradiusouter: 1mm"])
@pytest.mark.parametrize("arcs", ["false", "true"])
@pytest.mark.parametrize("tabs, cuts, framing, maxShapes", [
    ("full", "vcuts", "railstb; width: 5mm", (5, 5)), # Shapely 2.0 can split a side into two segments
    ("fixed; width: 3mm", "mousebites", "frame; width: 5mm; space: 3mm", (5000, 200)),
])
def test_millFilletsProduceValidOutline(tmp_path, monkeypatch, post, arcs, tabs, cuts, framing, maxShapes):
    from click.testing import CliRunner
    from collections import Counter
    from math import dist
    from kikit.ui import cli

    source = Path(__file__).parents[1] / "resources" / "conn.kicad_pcb"
    output = tmp_path / "panel.kicad_pcb"
    monkeypatch.setattr("kikit.common.fakeKiCADGui", lambda: None)
    result = CliRunner().invoke(cli, [
        "panelize", "--layout", "grid; rows: 2; cols: 2; space: 2mm",
        "--tabs", tabs, "--cuts", cuts, "--framing", framing,
        "--post", f"{post}; reconstructarcs: {arcs}", str(source), str(output)
    ])
    assert result.exit_code == 0, result.output
    panel = pcbnew.LoadBoard(str(output))
    edges = [e for e in panel.GetDrawings() if e.GetLayer() == pcbnew.Edge_Cuts]
    assert len(edges) <= maxShapes[arcs == "true"]
    endpoints = Counter(tuple(p) for e in edges for p in [e.GetStart(), e.GetEnd()])
    assert set(endpoints.values()) == {2}
    # KiCAD DRC reports shorter segments as an invalid outline
    assert min(dist(e.GetStart(), e.GetEnd()) for e in edges) >= fromMm(0.001)
