"""
Locating of the kicad-cli binary that is shipped with KiCAD.
"""
import importlib.util
import os
import shutil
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
            "the PATH environment variable. The usual locations are:\n"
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

def findKicadCli() -> str:
    """
    Return path to the kicad-cli binary. PATH takes precedence over the
    installation the pcbnew module comes from. Raises KicadCliNotFound.
    """
    inPath = shutil.which("kicad-cli")
    if inPath is not None:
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
    raise KicadCliNotFound(searched)
