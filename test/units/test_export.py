from kikit.common import fromMm
from kikit.export import (
    exportSettingsJlcpcb, exportSettingsOSHPark, exportSettingsPcbway, gerberImpl)
import pcbnew
import pytest


@pytest.mark.parametrize("settings, subtracted", [
    (exportSettingsJlcpcb, True),
    (exportSettingsPcbway, False),
    (exportSettingsOSHPark, False),
])
def test_subtractMaskFromSilk(tmp_path, settings, subtracted):
    boardFile = str(tmp_path / "board.kicad_pcb")
    board = pcbnew.NewBoard(boardFile)
    for layer, width in [(pcbnew.F_SilkS, 20), (pcbnew.F_Mask, 5)]:
        rect = pcbnew.PCB_SHAPE()
        rect.SetShape(pcbnew.SHAPE_T_RECT)
        rect.SetStart(pcbnew.VECTOR2I(0, 0))
        rect.SetEnd(pcbnew.VECTOR2I(fromMm(width), fromMm(5)))
        rect.SetLayer(layer)
        board.Add(rect)
    board.Save(boardFile)

    gerberImpl(boardFile, str(tmp_path / "gerber"), drilling=False,
               plot_plan=[("SilkTop", pcbnew.F_SilkS, "Silk top")],
               settings=settings)

    gerbers = [x for x in (tmp_path / "gerber").iterdir() if x.suffix != ".gbrjob"]
    assert len(gerbers) == 1
    # Mask openings are drawn into the silkscreen with the clear polarity
    assert ("%LPC*%" in gerbers[0].read_text()) == subtracted
