from pathlib import Path
from kikit.project import KiCADProject


def test_board():
    project = KiCADProject(Path(__file__).parents[1] / "resources/conn.kicad_pro")

    assert len(project.board.GetFootprints()) > 0
