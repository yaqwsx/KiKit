from pathlib import Path

import pcbnew
import pytest

DOCS_RESOURCES = Path(__file__).parents[2] / "docs" / "resources"


@pytest.mark.parametrize("name", ["conn", "multiboard"])
def test_documentationBoardLoads(name):
    # LoadBoard returns None when KiCAD cannot parse the file
    board = pcbnew.LoadBoard(str(DOCS_RESOURCES / f"{name}.kicad_pcb"))
    assert board is not None
    assert len(board.GetFootprints()) > 0
