"""
Panelization in a separate process. The GUI uses it to keep pcbnew responsive
and independent of whatever happens during the panelization.

The two processes communicate via JSON files in a working directory. Standard
output is not suitable for that, as KiCAD and user scripts write there.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import traceback
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional

from kikit.kicad_cli import _binaryDirs, _pcbnewModulePaths

# States of the worker as reported in the result file
UNSUITABLE = "unsuitable" # This Python cannot run the panelization
RUNNING = "running"
FAILED = "failed"
DONE = "done"

# Executed by an interpreter we know nothing about. Use the same modules as the
# current process does, but only if the version matches; it wouldn't be possible
# to even import the standard library otherwise.
BOOTSTRAP = """
import json, sys
with open(sys.argv[1], encoding="utf-8") as f:
    request = json.load(f)
if list(sys.version_info[:2]) != request["python"]:
    sys.exit("Python %d.%d is required, this is %d.%d" %
        (*request["python"], *sys.version_info[:2]))
sys.path[:] = request["path"]
from kikit.panelize_process import runWorker
runWorker(request)
"""

class PanelizationProcessError(RuntimeError):
    pass

def _pythonCandidates() -> Iterator[str]:
    """
    Yield Python interpreters that can belong to the running KiCAD, the most
    probable first.
    """
    # sys.executable of an embedded interpreter can be, e.g., pcbnew.exe
    if sys.executable and os.path.basename(sys.executable).lower().startswith("python"):
        yield sys.executable

    if os.name == "nt":
        names = ["python.exe"]
        dirs = [Path(sys.prefix)]
    else:
        names = [f"python{sys.version_info[0]}.{sys.version_info[1]}", "python3"]
        dirs = [Path(sys.prefix) / "bin"]
    for modulePath in _pcbnewModulePaths():
        dirs += _binaryDirs(modulePath)
    for directory in dirs:
        for name in names:
            yield str(directory / name)
    for name in names:
        inPath = shutil.which(name)
        if inPath is not None:
            yield inPath

def _findPythons() -> List[str]:
    pythons: Dict[str, str] = {}
    for candidate in _pythonCandidates():
        # Do not resolve symlinks, they distinguish virtual environments
        if os.path.isfile(candidate):
            pythons.setdefault(os.path.normcase(os.path.abspath(candidate)), candidate)
    return list(pythons.values())

def _writeJson(path: str, content: Any) -> None:
    # Make the change atomic, the process can crash at any time
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(content, f)
    os.replace(path + ".tmp", path)

def _runPython(python: str, requestFile: str, resultFile: str, logFile: str,
               onWait: Callable[[], None]) -> Dict[str, str]:
    """
    Run the worker in the given interpreter and return its result
    """
    if os.path.exists(resultFile):
        os.remove(resultFile)
    # Do not open a console window on Windows
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with open(logFile, "wb") as log:
        try:
            process = subprocess.Popen([python, "-c", BOOTSTRAP, requestFile],
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                creationflags=flags)
        except OSError as e:
            return {"state": UNSUITABLE, "message": str(e)}
        try:
            while True:
                try:
                    process.wait(timeout=1 / 50)
                    break
                except subprocess.TimeoutExpired:
                    onWait()
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()

    # The worker writes in the default encoding
    with open(logFile, errors="backslashreplace") as f:
        output = f.read().strip()
    if output:
        print(output)

    if not os.path.exists(resultFile):
        reason = output.splitlines()[-1] if output else f"exit code {process.returncode}"
        return {"state": UNSUITABLE, "message": reason}
    with open(resultFile, encoding="utf-8") as f:
        result = json.load(f)
    if result["state"] == RUNNING:
        message = f"The panelization process crashed (exit code {process.returncode})."
        crash = re.search(r"^(Fatal Python error|Windows fatal exception).*", output, re.M | re.S)
        if crash is not None:
            # Show where it happened in Python, the full trace is in the output
            message += "\n\n" + "\n".join(crash.group().splitlines()[:12])
        return {"state": FAILED, "message": message}
    # The panel is complete at this point, so ignore the exit code. KiCAD can
    # crash during the clean up.
    return result

def panelizeInProcess(input: str, output: str, args: Dict[str, Any], workdir: str,
                      onWait: Callable[[], None] = lambda: None,
                      pythons: Optional[List[str]] = None) -> None:
    """
    Panelize the input file in a separate process. Args are preset sections that
    override the default preset. Workdir is a directory for temporary files.
    OnWait is periodically invoked until the process finishes.

    Raises PanelizationProcessError with a message for the user.
    """
    import pcbnew

    # Make sure that the process finds this KiKit no matter how it is installed
    kikitParent = str(Path(__file__).resolve().parents[1])
    requestFile = os.path.join(workdir, "request.json")
    resultFile = os.path.join(workdir, "result.json")
    _writeJson(requestFile, {
        "python": list(sys.version_info[:2]),
        "path": sys.path + [kikitParent],
        "kicad": pcbnew.GetBuildVersion(),
        "result": resultFile,
        "input": input,
        "output": output,
        "args": args
    })

    rejected = []
    for python in _findPythons() if pythons is None else pythons:
        result = _runPython(python, requestFile, resultFile,
                            os.path.join(workdir, "worker.log"), onWait)
        if result["state"] == DONE:
            return
        if result["state"] == FAILED:
            raise PanelizationProcessError(result["message"])
        rejected.append(f"  - {python}: {result['message']}")
    raise PanelizationProcessError(
        "Cannot find a Python interpreter that can run KiKit outside of pcbnew.\n"
        f"Required is Python {sys.version_info[0]}.{sys.version_info[1]} with "
        f"KiCAD {pcbnew.GetBuildVersion()}. Tried:\n" +
        ("\n".join(rejected) or "  - no interpreter found"))

def runWorker(request: Dict[str, Any]) -> None:
    """
    Entry point of the separate process
    """
    def report(state: str, message: str = "") -> None:
        _writeJson(request["result"], {"state": state, "message": message})

    try:
        import pcbnew
        from kikit.common import fakeKiCADGui
        from kikit.panelize_ui import doPanelization
        from kikit.panelize_ui_impl import obtainPreset

        if pcbnew.GetBuildVersion() != request["kicad"]:
            raise RuntimeError(f"it uses KiCAD {pcbnew.GetBuildVersion()}")
    except Exception as e:
        report(UNSUITABLE, str(e))
        return

    report(RUNNING)
    try:
        app = fakeKiCADGui()
        # Leave a trace if KiCAD crashes
        import faulthandler
        faulthandler.enable(sys.stderr)

        preset = obtainPreset([], **request["args"])
        doPanelization(request["input"], request["output"], preset)
    except (Exception, SystemExit) as e: # User scripts can call sys.exit
        traceback.print_exc(file=sys.stderr)
        report(FAILED, str(e) or type(e).__name__)
    else:
        report(DONE)
