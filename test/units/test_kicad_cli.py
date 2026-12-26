import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from kikit import drc, kicad_cli
from kikit.drc_ui import ReportLevel, run
from kikit.kicad_cli import KicadCliNotFound, findKicadCli

RESOURCES = Path(__file__).parent.parent / "resources"
MAC_CONTENTS = "Applications/KiCad/KiCad.app/Contents"
MAC_SITE_PACKAGES = (f"{MAC_CONTENTS}/Frameworks/Python.framework/Versions/3.9"
                     "/lib/python3.9/site-packages")
WIN_BIN = "Program Files/KiCad/10.0/bin"


@pytest.fixture
def install(tmp_path, monkeypatch):
    """
    Build a fake KiCAD installation out of empty files and make it the origin
    of the pcbnew module. PATH does not contain kicad-cli.
    """
    emptyDir = tmp_path / "empty"
    emptyDir.mkdir()
    monkeypatch.setenv("PATH", str(emptyDir))

    def build(modules, files=()):
        paths = [tmp_path / x for x in [*modules, *files]]
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.is_symlink():
                path.touch()
                path.chmod(0o755)
        monkeypatch.setattr(kicad_cli, "_pcbnewModulePaths",
                            lambda: paths[:len(modules)])
        return tmp_path
    return build


def test_pathTakesPrecedence(install, monkeypatch):
    root = install([f"{MAC_SITE_PACKAGES}/_pcbnew.so"],
                   [f"{MAC_CONTENTS}/MacOS/kicad-cli", "custom/kicad-cli"])
    monkeypatch.setenv("PATH", str(root / "custom"))

    assert findKicadCli() == str(root / "custom/kicad-cli")


@pytest.mark.parametrize("module", [
    f"{MAC_SITE_PACKAGES}/_pcbnew.so",
    f"{MAC_SITE_PACKAGES}/pcbnew.py",
    f"{MAC_CONTENTS}/PlugIns/_pcbnew.kiface",
    f"{MAC_CONTENTS}/Frameworks/_pcbnew.kiface",
    # Standalone editor, which is a bundle nested in KiCad.app
    f"{MAC_CONTENTS}/Applications/pcbnew.app/Contents/PlugIns/_pcbnew.kiface",
])
def test_macOs(install, module):
    root = install([module], [f"{MAC_CONTENTS}/MacOS/kicad-cli"])

    assert findKicadCli() == str(root / MAC_CONTENTS / "MacOS/kicad-cli")


@pytest.mark.parametrize("module", [
    f"{WIN_BIN}/Lib/site-packages/_pcbnew.pyd",
    f"{WIN_BIN}/_pcbnew.dll",
])
def test_windows(install, module):
    root = install([module], [f"{WIN_BIN}/kicad-cli.exe"])

    assert findKicadCli() == str(root / WIN_BIN / "kicad-cli.exe")


def test_linuxSymlinkedModule(install, tmp_path):
    module = "opt/kicad/lib/python3/dist-packages/_pcbnew.so"
    (tmp_path / module).parent.mkdir(parents=True)
    (tmp_path / module).symlink_to("../../../bin/_pcbnew.kiface")
    root = install([module],
                   ["opt/kicad/bin/_pcbnew.kiface", "opt/kicad/bin/kicad-cli"])

    assert findKicadCli() == str(root / "opt/kicad/bin/kicad-cli")


def test_secondModuleIsUsedWhenTheFirstDoesNotHelp(install):
    root = install(["elsewhere/_pcbnew.so", f"{MAC_SITE_PACKAGES}/pcbnew.py"],
                   [f"{MAC_CONTENTS}/MacOS/kicad-cli"])

    assert findKicadCli() == str(root / MAC_CONTENTS / "MacOS/kicad-cli")


def test_modulePathsOfRealPcbnew():
    names = [x.stem for x in kicad_cli._pcbnewModulePaths()]

    assert names == ["_pcbnew", "pcbnew"]


def test_missingBinaryIsReported(install):
    root = install([f"{MAC_SITE_PACKAGES}/_pcbnew.so"])

    with pytest.raises(KicadCliNotFound) as e:
        findKicadCli()

    message = str(e.value)
    assert "Cannot find kicad-cli" in message
    assert "directories in PATH" in message
    assert str(root / MAC_CONTENTS / "MacOS") in message
    assert "add the directory with kicad-cli to the PATH" in message


def test_drcFailsWithoutKicadCli(install):
    install(["elsewhere/_pcbnew.so"])
    board = SimpleNamespace(GetFileName=lambda: "board.kicad_pcb")

    with pytest.raises(KicadCliNotFound):
        drc.runImpl(board, useMm=True, ignoreExcluded=True, strict=False,
                    level=ReportLevel.error, yieldViolation=print)


def test_drcCommandReportsMissingKicadCli(install, monkeypatch, capfd):
    root = install(["elsewhere/_pcbnew.so"])
    # Do not let the command replace the standard output of the tests
    monkeypatch.setattr("kikit.common.fakeKiCADGui", lambda: None)
    # KiCAD stores local settings next to the board
    board = shutil.copy(RESOURCES / "conn.kicad_pcb", root)

    with pytest.raises(SystemExit) as e:
        run.main([str(board)], standalone_mode=False)

    assert e.value.code == 1
    assert "An error occurred: Cannot find kicad-cli" in capfd.readouterr().err
