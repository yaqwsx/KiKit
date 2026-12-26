import pcbnew
import pytest
from kikit.common import fromMm
from kikit.defs import Layer
from kikit.panel_features.copperFill import (
    HatchedCopperFill, HexCopperFill, SolidCopperFill)
from kikit.panelize import Panel
from shapely.geometry import LineString, box


@pytest.mark.parametrize("fill", [SolidCopperFill, HatchedCopperFill, HexCopperFill])
def test_fillKeepsIslandsSplitByVCutClearance(tmp_path, fill):
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    panel.setCopperLayers(2)
    panel.appendSubstrate(box(0, 0, fromMm(60), fromMm(40)))
    panel.vCutSettings.layer = Layer.Cmts_User
    panel.vCutSettings.clearance = fromMm(1)
    # Off-center, so the pieces of the fill differ in size
    cut = fromMm(20)
    panel.makeVCuts([LineString([(cut, 0), (cut, fromMm(40))])])

    fill(layers=[Layer.F_Cu]).apply(panel)
    panel.save()

    board = pcbnew.LoadBoard(panel.filename)
    left, right = 0, 0
    for zone in board.Zones():
        if zone.GetIsRuleArea():
            continue
        assert zone.GetIslandRemovalMode() == pcbnew.ISLAND_REMOVAL_MODE_NEVER
        filled = zone.GetFilledPolysList(Layer.F_Cu)
        for i in range(filled.OutlineCount()):
            bBox = filled.Outline(i).BBox()
            area = abs(filled.Outline(i).Area())
            if bBox.GetRight() < cut:
                left += area
            elif bBox.GetLeft() > cut:
                right += area
            else:
                pytest.fail("The fill crosses the V-cut clearance")
    assert left > 0
    assert right > left
