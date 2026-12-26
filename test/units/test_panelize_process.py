from pathlib import Path
import os
import shutil
import sys
import time

import pcbnew
import pytest

from kikit.panelize_process import (PanelizationProcessError, _findPythons,
    panelizeInProcess)

RESOURCES = Path(__file__).parents[1] / "resources"
LAYOUT = {"layout": {"rows": "1", "cols": "2"}}

@pytest.fixture
def files(tmp_path):
    for ext in ["kicad_pcb", "kicad_pro"]:
        shutil.copy(RESOURCES / f"conn.{ext}", tmp_path)
    workdir = tmp_path / "work"
    workdir.mkdir()
    return [str(tmp_path / "conn.kicad_pcb"), str(tmp_path / "panel.kicad_pcb")], str(workdir)

def runScript(files, tmp_path, script, **kwargs):
    """
    Panelize with a user script
    """
    paths, workdir = files
    scriptFile = tmp_path / "script.py"
    scriptFile.write_text(f"import os, sys, time\ndef kikitPostprocess(panel, args):\n    {script}\n")
    panelizeInProcess(*paths, {**LAYOUT, "post": {"script": str(scriptFile)}},
                      workdir, **kwargs)

def fakePython(path, content):
    path.write_text(f"#!/bin/sh\n{content}\n")
    path.chmod(0o755)
    return str(path)

def test_panelizes(files):
    (source, panel), workdir = files
    waits = []
    panelizeInProcess(source, panel, LAYOUT, workdir, onWait=lambda: waits.append(1))
    assert len(pcbnew.LoadBoard(panel).GetFootprints()) == \
        2 * len(pcbnew.LoadBoard(source).GetFootprints())
    assert len(waits) > 0

def test_reportsErrors(files, tmp_path):
    with pytest.raises(PanelizationProcessError, match="^Žluťoučký$"):
        runScript(files, tmp_path, "raise RuntimeError('\\u017dlu\\u0165ou\\u010dk\\xfd')")
    with pytest.raises(PanelizationProcessError, match="^stop$"):
        runScript(files, tmp_path, "sys.exit('stop')")

def test_reportsInvalidPreset(files):
    paths, workdir = files
    with pytest.raises(PanelizationProcessError, match="section layout"):
        panelizeInProcess(*paths, {"layout": {"rows": "many"}}, workdir)

def test_reportsCrash(files, tmp_path):
    with pytest.raises(PanelizationProcessError, match="crashed") as e:
        runScript(files, tmp_path, "os.abort()")
    assert "script.py" in str(e.value)

def test_killsProcessWhenInterrupted(files, tmp_path):
    started, finished = tmp_path / "started", tmp_path / "finished"
    def interrupt():
        if started.exists():
            raise KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        runScript(files, tmp_path, f"open({str(started)!r}, 'w'); time.sleep(1); open({str(finished)!r}, 'w')",
                  onWait=interrupt)
    time.sleep(1.5)
    assert not finished.exists()

@pytest.mark.skipif(os.name == "nt", reason="Uses shell scripts as interpreters")
def test_skipsUnsuitablePythons(files, tmp_path):
    paths, workdir = files
    broken = fakePython(tmp_path / "broken", "echo no luck >&2; exit 3")
    missing = str(tmp_path / "missing")

    with pytest.raises(PanelizationProcessError, match="Cannot find a Python") as e:
        panelizeInProcess(*paths, LAYOUT, workdir, pythons=[broken, missing])
    assert "no luck" in str(e.value)
    assert not Path(paths[1]).exists()

    panelizeInProcess(*paths, LAYOUT, workdir, pythons=[broken, missing, sys.executable])
    assert Path(paths[1]).exists()

def test_requiresTheSameVersions(files, monkeypatch):
    paths, workdir = files
    with monkeypatch.context() as m:
        m.setattr(pcbnew, "GetBuildVersion", lambda: "0.0.0")
        with pytest.raises(PanelizationProcessError, match="it uses KiCAD"):
            panelizeInProcess(*paths, LAYOUT, workdir)
    with monkeypatch.context() as m:
        m.setattr(sys, "version_info", (3, 1, 0))
        with pytest.raises(PanelizationProcessError, match="Python 3.1 is required"):
            panelizeInProcess(*paths, LAYOUT, workdir, pythons=[sys.executable])

def test_findPythonsIgnoresKicadBinary(monkeypatch, tmp_path):
    editor = tmp_path / "pcbnew.exe"
    editor.write_text("")
    monkeypatch.setattr(sys, "executable", str(editor))
    assert str(editor) not in _findPythons()
