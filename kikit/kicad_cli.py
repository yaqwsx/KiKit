"""
Locating of the kicad-cli binary that is shipped with KiCAD.
"""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List

KICAD_CLI_NAMES = ("kicad-cli", "kicad-cli.exe")

class KicadCliNotFound(RuntimeError):
    def __init__(self, searched: List[Path]) -> None:
        places = "\n".join(f"  - {x}" for x in ["directories in PATH", *searched])
        super().__init__(
            "Cannot find kicad-cli, which KiKit needs for this operation.\n"
            f"Searched in:\n{places}\n"
            "kicad-cli is a part of KiCAD 9 and 10. Make sure that your KiCAD "
            "installation is complete and add the directory with kicad-cli to "
            "the PATH environment variable or set the KICAD_CLI environment "
            "variable to the path of kicad-cli. The usual locations are:\n"
            "  - macOS: /Applications/KiCad/KiCad.app/Contents/MacOS\n"
            "  - Windows: C:\\Program Files\\KiCad\\<version>\\bin\n"
            "  - Linux: /usr/bin")

def _pcbnewModulePaths() -> List[Path]:
    """
    Paths of the native and the Python part of the pcbnew module.
    """
    paths = []
    for name in ("_pcbnew", "pcbnew"):
        try:
            spec = importlib.util.find_spec(name)
        except ValueError: # The module is loaded, but it has no spec
            continue
        if spec is not None and spec.has_location and spec.origin is not None:
            paths.append(Path(spec.origin))
    return paths

def _binaryDirs(modulePath: Path) -> List[Path]:
    """
    Given a path to a pcbnew module, return the directories that can contain
    the binaries of the same KiCAD installation, the most probable first.
    """
    # On Linux, the module is a symlink to a file next to the binaries
    modulePath = Path(os.path.realpath(modulePath))
    dirs = [modulePath.parent]
    for parent in modulePath.parents:
        # macOS: the module is a regular file inside the application bundle:
        # KiCad.app/Contents/Frameworks/Python.framework/.../site-packages
        if parent.name == "Contents":
            dirs.append(parent / "MacOS")
        # Windows: the module is in KiCad/<version>/bin/Lib/site-packages
        if parent.name.lower() == "bin":
            dirs.append(parent)
    return dirs

def _version(text: str) -> str:
    """
    Extract version number from a KiCAD version, which can have a suffix
    """
    match = re.match(r"\d+(\.\d+)*", text.strip())
    return match.group(0) if match else ""

def _matchesPcbnew(kicadCli: str) -> bool:
    """
    Tell if the binary has the same version as the pcbnew module
    """
    import pcbnew
    try:
        proc = subprocess.run([kicadCli, "version"], capture_output=True,
                              text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    version = _version(proc.stdout)
    return version != "" and version == _version(pcbnew.GetBuildVersion())

def findKicadCli() -> str:
    """
    Return path to the kicad-cli binary: the one from PATH if it has the same
    version as the pcbnew module, otherwise the one from the installation the
    module comes from. A different version might not be able to read the board
    or might check it differently, so it is used only if there is no other. The
    user can choose the binary by the environment variable KICAD_CLI. Raises
    KicadCliNotFound.
    """
    override = os.environ.get("KICAD_CLI")
    if override:
        binary = shutil.which(override)
        if binary is None:
            raise RuntimeError(
                f"KICAD_CLI is set to '{override}', which is not an executable")
        return binary

    # The binary in PATH can be a wrapper that prepares environment for KiCAD,
    # thus do not bypass it unless it is necessary
    inPath = shutil.which("kicad-cli")
    if inPath is not None and _matchesPcbnew(inPath):
        return inPath

    searched: List[Path] = []
    for modulePath in _pcbnewModulePaths():
        for directory in _binaryDirs(modulePath):
            if directory in searched:
                continue
            searched.append(directory)
            for name in KICAD_CLI_NAMES:
                candidate = directory / name
                if candidate.is_file():
                    return str(candidate)

    if inPath is not None:
        sys.stderr.write(
            f"Warning: {inPath} has a different version than the pcbnew module. "
            "Set the KICAD_CLI environment variable to use another one.\n")
        return inPath
    raise KicadCliNotFound(searched)
