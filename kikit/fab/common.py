import csv
from dataclasses import dataclass
from enum import Enum
import re
from kikit.project import KiCADProject
import pcbnew
from math import sin, cos, radians
from kikit.common import *
from kikit.defs import MODULE_ATTR_T
from kikit.drc_ui import ReportLevel
from kikit import drc
from kikit import eeschema, eeschema_v6
from kikit.text import kikitTextVars
import sys

# A user can still supply v5 schematics even when we run v6, therefore,
# we have to load the correct schematics and provide the right getters
def extractComponents(filename):
    if filename.endswith(".kicad_sch"):
        return eeschema_v6.extractComponents(filename)
    if filename.endswith(".sch"):
        return eeschema.extractComponents(filename)
    raise RuntimeError(f"Unknown schematic file type specified: {filename}")

def getUnit(component):
    if isinstance(component, eeschema_v6.Symbol):
        return eeschema_v6.getUnit(component)
    return eeschema.getUnit(component)

def getField(component, field):
    if isinstance(component, eeschema_v6.Symbol):
        return eeschema_v6.getField(component, field)
    return eeschema.getField(component, field)

def getReference(component):
    if isinstance(component, eeschema_v6.Symbol):
        return eeschema_v6.getReference(component)
    return eeschema.getReference(component)

def ensurePassingDrc(board):
    failed = drc.runImpl(board,
        useMm=True,
        ignoreExcluded=True,
        strict=False,
        level=ReportLevel.error,
        yieldViolation=lambda x: print(x))
    if failed:
        print("DRC failed. See report above. No files produced")
        sys.exit(1)

def hasNonSMDPins(footprint):
    for pad in footprint.Pads():
        if pad.GetAttribute() != pcbnew.PAD_ATTRIB_SMD:
            return True
    return False

class FormatError(Exception):
    pass

class FootprintOrientationHandling(Enum):
    KiCad = 0
    MirrorBottom = 1

@dataclass
class CorrectionPattern:
    """Single correction pattern to match a component against."""
    pattern: re.Pattern
    x_correction: float
    y_correction: float
    rotation: float
    legacy: bool = False # Comes from a file with the part ID column

    def matches(self, footprint):
        # GetFPIDAsString returns the full footprint name including the
        # library in the form of "Resistor_SMD:R_0402_1005Metric"
        footprintName = footprint.GetFPIDAsString()
        if self.legacy:
            return self.pattern.match(footprintName) is not None
        return any(self.pattern.search(x) for x in
            [footprint.GetReference(), footprint.GetValue(), footprintName])

def layerToSide(layer):
    if layer == pcbnew.F_Cu:
        return "T"
    if layer == pcbnew.B_Cu:
        return "B"
    raise RuntimeError(f"Got component with invalid layer {layer}")

def footprintPosition(footprint, placeOffset, compensation):
    pos = footprint.GetPosition() - placeOffset
    angle = -footprint.GetOrientation().AsRadians()
    x = compensation[0] * cos(angle) - compensation[1] * sin(angle)
    y = compensation[0] * sin(angle) + compensation[1] * cos(angle)
    pos += VECTOR2I(fromMm(x), fromMm(y))
    return pos

def footprintOrientation(footprint, compensation, orientation: FootprintOrientationHandling = FootprintOrientationHandling.KiCad):
    if orientation == FootprintOrientationHandling.KiCad:
        return (footprint.GetOrientation().AsDegrees() + compensation[2]) % 360
    if orientation == FootprintOrientationHandling.MirrorBottom:
        if layerToSide(footprint.GetLayer()) == "B":
            return (180 - footprint.GetOrientation().AsDegrees() + compensation[2]) % 360
        else:
            return (footprint.GetOrientation().AsDegrees() + compensation[2]) % 360

    raise AssertionError("Invalid orientation handling")

def parseCompensation(compensation):
    compParts = compensation.split(";")
    if len(compParts) != 3:
        raise FormatError(f"Invalid format of compensation '{compensation}' – there should be 3 parts, got {len(compParts)}")
    try:
        comps = [float(x) for x in compParts]
        return comps
    except Exception:
        raise FormatError(f"Invalid format of compensation '{compensation}' – items are not numbers") from None

def defaultFootprintX(footprint, placeOffset, compensation):
    # Overwrite when footprint requires mirrored X when components are on the bottom side
    return toMm(footprintPosition(footprint, placeOffset, compensation)[0])

def defaultFootprintY(footprint, placeOffset, compensation):
    return -toMm(footprintPosition(footprint, placeOffset, compensation)[1])

def excludeFromPos(footprint):
    return footprint.GetAttributes() & pcbnew.FP_EXCLUDE_FROM_POS_FILES

def readCorrectionPatterns(filename):
    """
    Read footprint correction pattern file.

    The file should be a CSV file with the following fields:
    - Regexp to search for in the reference, value or footprint
    - X correction
    - Y correction
    - Rotation (positive is counterclockwise)

    The header is optional. Files written for KiKit 1.8.1 and older have an extra
    second column (part ID), which was never used. Such files keep their original
    meaning: the pattern is matched against the beginning of the footprint name.
    """
    with open(filename, encoding="utf-8-sig", newline="") as csvfile:
        lines = csvfile.readlines()

    def readRows(delimiter):
        reader = csv.reader(lines, delimiter=delimiter, skipinitialspace=True)
        return [(reader.line_num, row) for row in reader
            if any(field.strip() for field in row)]

    # Do not use csv.Sniffer: it gets confused by regular expressions and it
    # considers the only line of a file to be a header
    rows = max([readRows(d) for d in ",;\t"],
        key=lambda rows: sum(len(row) >= 4 for _, row in rows))
    if len(rows) == 0:
        return []

    legacy = len(rows[0][1]) > 4
    correctionPatterns = []
    for i, (lineNumber, row) in enumerate(rows):
        location = f"{filename}:{lineNumber}"
        if len(row) < 4 or (len(row) > 4) != legacy:
            raise FormatError(f"{location}: Expected {5 if legacy else 4} fields, got {len(row)}: {row}. "
                "Patterns containing the delimiter have to be quoted")
        corrections = row[2:5] if legacy else row[1:4]
        numbers = "".join(corrections)
        if i == 0 and re.search(r"[^\W\d]", numbers) and not re.search(r"\d", numbers):
            continue # Header
        if row[0] == "" and not legacy:
            raise FormatError(f"{location}: The pattern is empty. Use '.*' to match all components")
        try:
            pattern = re.compile(row[0])
        except re.error as e:
            raise FormatError(f"{location}: Invalid pattern '{row[0]}': {e}") from None
        try:
            x, y, rotation = [float(f) for f in corrections]
        except ValueError:
            raise FormatError(f"{location}: Corrections {corrections} are not numbers") from None
        correctionPatterns.append(CorrectionPattern(pattern, x, y, rotation, legacy))
    if legacy:
        print(f"WARNING: {filename} uses the old format with the part ID column. "
            "The column is ignored and patterns match only the beginning of the footprint name. "
            "Remove the column to match also references and values; "
            "patterns then match anywhere in the text unless they start with '^'.")
    return correctionPatterns

def applyCorrectionPattern(correctionPatterns, footprint):
    for corpat in correctionPatterns:
        if corpat.matches(footprint):
            return (corpat.x_correction, corpat.y_correction, corpat.rotation)
    return (0, 0, 0)

def noFilter(footprint):
    return True

def collectPosData(board, correctionFields, posFilter=lambda x : True,
                   footprintX=defaultFootprintX, footprintY=defaultFootprintY, bom=None,
                   correctionFile=None, orientationHandling: FootprintOrientationHandling = FootprintOrientationHandling.KiCad):
    """
    Extract position data of the footprints.

    If the optional BOM contains fields "<FABNAME>_CORRECTION" in format
    '<X>;<Y>;<ROTATION>' these corrections of component origin and rotation are
    added to the position (in millimeters and degrees). Read the XY corrections
    by hovering cursor over the intended origin in footprint editor and mark the
    coordinates.
    """
    if bom is None:
        bom = {}
    else:
        bom = { getReference(comp): comp for comp in bom }

    correctionPatterns = []
    if correctionFile is not None:
        correctionPatterns = readCorrectionPatterns(correctionFile)

    footprints = []
    placeOffset = board.GetDesignSettings().GetAuxOrigin()
    for footprint in board.GetFootprints():
        if excludeFromPos(footprint):
            continue
        if posFilter(footprint) and footprint.GetReference() in bom:
            footprints.append(footprint)
    def getCompensation(footprint):
        if footprint.GetReference() not in bom:
            return 0, 0, 0
        field = None
        for fieldName in correctionFields:
            field = getField(bom[footprint.GetReference()], fieldName)
            if field is not None:
                break
        if field is None or field == "":
            return applyCorrectionPattern(
                correctionPatterns,
                footprint)
        try:
            return parseCompensation(field)
        except FormatError as e:
            raise FormatError(f"{footprint.GetReference()}: {e}")

    posData = []
    flippedY = []
    for footprint in footprints:
        side = layerToSide(footprint.GetLayer())
        compensation = getCompensation(footprint)
        x, y, rotation = compensation
        # KiCad stores bottom footprints with local Y negated, while MirrorBottom
        # corrections are given as seen from the component side
        if orientationHandling == FootprintOrientationHandling.MirrorBottom \
                and side == "B" and y != 0:
            y = -y
            flippedY.append(footprint.GetReference())
        posData.append((footprint.GetReference(),
            footprintX(footprint, placeOffset, (x, y, rotation)),
            footprintY(footprint, placeOffset, (x, y, rotation)),
            side,
            footprintOrientation(footprint, compensation, orientationHandling)))
    if flippedY:
        print("WARNING: The Y correction of bottom-side components has the opposite sign "
            "than in KiKit 1.8.1 and older. If you tuned it with an older version, flip the "
            f"sign of Y. Affected components: {', '.join(sorted(flippedY, key=naturalComponentKey))}")
    return posData

def posDataToFile(posData, filename):
    with open(filename, "w", newline="", encoding="utf-8") as csvfile:
        writer = csv.writer(csvfile)
        writer.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        for line in sorted(posData, key=lambda x: naturalComponentKey(x[0])):
            line = list(line)
            for i in [1, 2, 4]:
                line[i] = f"{line[i]:.2f}" # Most Fab houses expect only 2 decimal digits
            writer.writerow(line)

def isValidSchPath(filename):
    return os.path.splitext(filename)[1] in [".sch", ".kicad_sch"]

def isValidBoardPath(filename):
    return os.path.splitext(filename)[1] in [".kicad_pcb"]

def ensureValidSch(filename):
    if not isValidSchPath(filename):
        raise RuntimeError(f"The path {filename} is not a valid KiCAD schema file")

def ensureValidBoard(filename):
    if not isValidBoardPath(filename):
        raise RuntimeError(f"The path {filename} is not a valid KiCAD PCB file")

def expandNameTemplate(template: str, filetype: str, board: pcbnew.BOARD) -> str:
    if re.findall(r"\{.*\}", template) == []:
        raise RuntimeError(f"The filename template '{template} must contain at least one variable name")
    textVars = kikitTextVars(board, KiCADProject(board.GetFileName()).textVars)
    try:
        return template.format(filetype, **textVars)
    except KeyError as e:
        raise RuntimeError(f"Unknown variable {e} in --nametemplate: {template}")

def naturalComponentKey(reference: str) -> Tuple[str, int]:
    text, num = splitOnReverse(reference, lambda x: x.isdigit())
    return str(text), int(num)
