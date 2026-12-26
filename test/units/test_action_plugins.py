from pathlib import Path
import shutil

import pcbnew
import pytest

pytest.importorskip("wx")

from kikit.actionPlugins.panelize import (canBeReplaced,
    drawTemporaryNotification, releaseProjects, transplateBoard)

RESOURCES = Path(__file__).parents[1] / "resources"


def loadConn(directory):
    directory.mkdir()
    for ext in ["kicad_pcb", "kicad_pro"]:
        shutil.copy(RESOURCES / f"conn.{ext}", directory)
    return pcbnew.LoadBoard(str(directory / "conn.kicad_pcb"))


def itemCounts(board):
    return [len(x) for x in [board.GetDrawings(), board.GetFootprints(),
                             board.GetTracks(), board.Zones()]]


def test_transplateBoardKeepsProjectOfTarget(tmp_path):
    target = pcbnew.NewBoard(str(tmp_path / "opened.kicad_pcb"))
    project = target.GetProject()
    target.GetDesignSettings().m_NetSettings.GetDefaultNetclass().SetClearance(123456)

    for i in range(2):
        source = loadConn(tmp_path / str(i))
        source.GetDesignSettings().m_MinClearance = 111000 + i
        transplateBoard(source, target)

        assert itemCounts(target) == itemCounts(source)
        assert target.GetProject() == project
        settings = target.GetDesignSettings()
        assert settings.m_MinClearance == 111000 + i
        # The net settings of the source are gone once its project is unloaded
        assert settings.m_NetSettings.GetDefaultNetclass().GetClearance() == 123456


def test_transplateBoardCreatesOwnNets(tmp_path):
    target = pcbnew.NewBoard(str(tmp_path / "opened.kicad_pcb"))

    for i in range(2):
        source = loadConn(tmp_path / str(i))
        transplateBoard(source, target)

        nets = target.GetNetInfo()
        assert sorted(map(str, nets.NetsByName())) == \
            sorted(map(str, source.GetNetInfo().NetsByName()))
        for old, new in [(source.GetPads(), target.GetPads()),
                         (source.GetTracks(), target.GetTracks()),
                         (source.Zones(), target.Zones())]:
            assert [x.GetNetname() for x in old] == [x.GetNetname() for x in new]
            for x in new:
                net = nets.GetNetItem(x.GetNetCode())
                assert net.GetNetname() == x.GetNetname()
                assert x.GetNet().GetBoard().GetFileName() == target.GetFileName()


def test_releaseProjects(tmp_path):
    opened = loadConn(tmp_path / "opened")
    loaded = loadConn(tmp_path / "loaded")
    openedPath, loadedPath = opened.GetFileName(), loaded.GetFileName()
    loaded.ClearProject()

    releaseProjects([openedPath, loadedPath, str(tmp_path / "missing.kicad_pcb")],
                    opened.GetProject())

    manager = pcbnew.GetSettingsManager()
    assert manager.GetProject(str(Path(openedPath).with_suffix(".kicad_pro"))) is not None
    assert manager.GetProject(str(Path(loadedPath).with_suffix(".kicad_pro"))) is None


def test_canBeReplaced(tmp_path):
    opened = pcbnew.NewBoard(str(tmp_path / "opened.kicad_pcb"))
    source = loadConn(tmp_path / "source")
    assert canBeReplaced(opened)
    assert not canBeReplaced(source)

    transplateBoard(source, opened)
    assert not canBeReplaced(opened)
    drawTemporaryNotification(opened, "panel.kicad_pcb")
    assert canBeReplaced(opened)
