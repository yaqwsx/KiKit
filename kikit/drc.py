from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

import pcbnew
from kikit.pcbnew_utils import EDA_UNITS_MM, EDA_UNITS_INCH, resolveItem

from kikit.drc_ui import ReportLevel
from kikit.kicad_cli import findKicadCli

NULL_UUID = "00000000-0000-0000-0000-000000000000"

UUID_PATTERN = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")

# Types of violations with a single item. KiCAD stores the name of the layer in
# place of the second one. Older versions stored the second item.
SINGLE_ITEM_TYPES = ("copper_sliver", "generic_warning", "generic_error")

def _splitExclusionFields(type: str, fields: List[str]) -> Tuple[List[str], Optional[str]]:
    """
    Given the fields of a serialized exclusion that follow the position, return
    UUIDs of the items (including the null ones) and name of the layer.
    """
    if type in SINGLE_ITEM_TYPES and len(fields) == 2 \
            and not UUID_PATTERN.fullmatch(fields[1]):
        return fields[:1], fields[1]
    if type == "starved_thermal" and len(fields) == 3:
        return fields[:2], fields[2]
    if type == "unconnected_items" and len(fields) == 4:
        # The layer and type of the marker. KiCAD ignores them, it can also
        # read the exclusion without them.
        return fields[2:], None
    return fields, None

@dataclass
class DrcExclusion:
    type: str
    position: pcbnew.VECTOR2I
    objects: List[pcbnew.BOARD_ITEM] = field(default_factory=list)
    # Name of the layer; KiCAD stores it only for some of the types
    layer: Optional[str] = None

@dataclass
class DrcReport:
    """
    Lists of DRC type violations
    """
    drc: List[CliViolation]
    unconnected: List[CliViolation]
    footprint: List[CliViolation]

    def items(self) -> Iterable[Tuple[str, List[CliViolation]]]:
        return {
            "drc": self.drc,
            "unconnected": self.unconnected,
            "footprint": self.footprint
        }.items()

    def pruneExclusions(self, exclusions: List[CliDrcExclusion]) -> None:
        """
        Given a list of exclusions, prune the report.

        The violations that KiCAD itself considers excluded are always pruned.
        However, KiCAD misses an exclusion when it reports the related items in
        a different order or when the violation slightly moves. Therefore, the
        exclusions not used by KiCAD are paired based on the related items.

        Each exclusion applies only to a single violation. Otherwise, it would
        also hide violations between the same items on other places of the
        board. However, KiCAD reports some violations once per layer, but it
        can store only a single exclusion for them. The report does not contain
        the position, so we recognize them by the same description, which
        usually contains the measured value.
        """
        def key(violation: CliViolation) -> Tuple[Any, str]:
            return violation.eqRepr(), violation.description

        unused = Counter(x.eqRepr() for x in exclusions)
        for _, violations in self.items():
            unused.subtract(x.eqRepr() for x in violations if x.excluded)
        # Without related items, we cannot tell the violations apart
        excluded = set(key(x) for _, violations in self.items()
                       for x in violations if x.excluded and x.items)

        def isExcluded(violation: CliViolation) -> bool:
            if violation.excluded or key(violation) in excluded:
                return True
            if unused[violation.eqRepr()] > 0:
                unused[violation.eqRepr()] -= 1
                excluded.add(key(violation))
                return True
            return False

        def prune(violations: List[CliViolation]) -> List[CliViolation]:
            return [x for x in violations if not isExcluded(x)]
        self.drc = prune(self.drc)
        self.unconnected = prune(self.unconnected)
        self.footprint = prune(self.footprint)

@dataclass
class CliViolation:
    """A DRC violation parsed from kicad-cli JSON output."""
    type: str
    description: str
    severity: str
    items: List[Dict] = field(default_factory=list)
    excluded: bool = False

    def format(self, units: Any) -> str:
        head = f"[{self.type}]: {self.description}\n    Severity: {self.severity}"
        lines = []
        for item in self.items:
            pos = item.get("pos", {})
            x, y = pos.get("x", 0), pos.get("y", 0)
            if units == EDA_UNITS_MM:
                pos_str = f"{x:.4f} mm, {y:.4f} mm"
            elif units == EDA_UNITS_INCH:
                pos_str = f"{x / 0.0254:.1f} mil, {y / 0.0254:.1f} mil"
            else:
                pos_str = "unknown"
            lines.append(f"    @({pos_str}): {item.get('description', '')}")
        return "\n".join([head] + lines)

    def eqRepr(self):
        uuids = [item["uuid"] for item in self.items if "uuid" in item]
        if len(uuids) == 0:
            return (self.type, self.description)
        if len(uuids) == 1:
            return (self.type, uuids[0])
        return (self.type, frozenset(uuids))

@dataclass
class CliDrcExclusion:
    """A DRC exclusion parsed from the project file without pcbnew."""
    type: str
    uuids: List[str] = field(default_factory=list)

    def eqRepr(self):
        if len(self.uuids) == 0:
            return (self.type, ())
        if len(self.uuids) == 1:
            return (self.type, self.uuids[0])
        return (self.type, frozenset(self.uuids))

def _readExclusionsFromProjectFile(boardFilename: str) -> List[CliDrcExclusion]:
    """Read DRC exclusions from .kicad_pro without needing pcbnew."""
    projectFilename = os.path.splitext(boardFilename)[0] + '.kicad_pro'
    try:
        with open(projectFilename, encoding="utf-8") as f:
            project = json.load(f)
    except FileNotFoundError:
        return [] # Exclusions are stored only in the project
    try:
        exclusions = project["board"]["design_settings"]["drc_exclusions"]
    except KeyError:
        return []
    if len(exclusions) > 0 and isinstance(exclusions[0], list):
        exclusions = [x[0] for x in exclusions]
    result = []
    for e in exclusions:
        items = e.split("|")
        uuids, _ = _splitExclusionFields(items[0], items[3:])
        uuids = [u for u in uuids if u and u != NULL_UUID]
        result.append(CliDrcExclusion(items[0], uuids))
    return result

def _ensureSchematic(boardFile: str) -> None:
    """
    Without the schematic, kicad-cli skips the parity test and succeeds
    """
    base = os.path.splitext(boardFile)[0]
    if not any(os.path.exists(base + ext) for ext in (".kicad_sch", ".sch")):
        raise RuntimeError(
            f"Cannot test schematic parity, '{base}.kicad_sch' does not exist")

def _parityTested(output: str, reportFile: str) -> bool:
    """
    When kicad-cli cannot read the schematic, it skips the parity test and
    succeeds. The only trace in the output is a missing line with the number of
    parity issues. The output is localized, so we can only count the lines with
    a number: violations, unconnected items and parity issues.
    """
    counts = [x for x in output.splitlines()
              if reportFile not in x and re.fullmatch(r"\D*\d+\D*", x)]
    return len(counts) >= 3

def _runCliDrc(kicadCli: str, boardFile: str, strict: bool,
               schematicParity: bool = False) -> DrcReport:
    """Run DRC via kicad-cli and return a DrcReport with CliViolation objects."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as tmp:
        tmpName = tmp.name
    try:
        cmd = [kicadCli, "pcb", "drc",
               "--format", "json",
               "--output", tmpName,
               "--units", "mm",
               "--severity-all",
               "--exit-code-violations"]
        if strict:
            cmd.append("--all-track-errors")
        if schematicParity:
            cmd.append("--schematic-parity")
        cmd.append(boardFile)

        proc = subprocess.run(cmd, capture_output=True, text=True)
        # Exit 0 = clean, 5 = violations found (both ok), anything else = error
        if proc.returncode not in (0, 5):
            raise RuntimeError(
                f"kicad-cli DRC failed (exit {proc.returncode}): "
                f"{proc.stderr.strip() or proc.stdout.strip()}")
        if schematicParity and not _parityTested(proc.stdout, tmpName):
            raise RuntimeError(
                f"kicad-cli did not test schematic parity: {proc.stderr.strip()}")

        with open(tmpName, encoding="utf-8") as f:
            data = json.load(f)
    finally:
        try:
            os.unlink(tmpName)
        except OSError:
            pass

    def parseViolations(items: List[Dict]) -> List[CliViolation]:
        return [CliViolation(
            type=v["type"],
            description=v["description"],
            severity=v["severity"],
            items=v.get("items", []),
            excluded=v.get("excluded", False)
        ) for v in items]

    return DrcReport(
        drc=parseViolations(data.get("violations", [])),
        unconnected=parseViolations(data.get("unconnected_items", [])),
        footprint=parseViolations(data.get("schematic_parity", []))
    )

def deserializeExclusion(exclusionText: str, board: pcbnew.BOARD) -> DrcExclusion:
    items = exclusionText.split("|")
    uuids, layer = _splitExclusionFields(items[0], items[3:])
    objects = [resolveItem(board, pcbnew.KIID(x)) for x in uuids]
    objects = [x for x in objects if x is not None]
    return DrcExclusion(items[0],
                        pcbnew.VECTOR2I(int(items[1]), int(items[2])),
                        objects,
                        layer)

def serializeExclusion(exclusion: DrcExclusion) -> str:
    objIds = [x.m_Uuid.AsString() for x in exclusion.objects]
    # KiCad checks courtyard overlaps in UUID order. Duplicating footprints
    # assigns new UUIDs, so preserving the source violation's item order makes
    # the copied exclusion match only when the new UUIDs happen to have the
    # same relative order.
    if exclusion.type == "courtyards_overlap":
        objIds.sort()
    isSingleItem = exclusion.type in SINGLE_ITEM_TYPES and exclusion.layer is not None
    while len(objIds) < (1 if isSingleItem else 2):
        objIds.append(NULL_UUID)
    if exclusion.layer is not None:
        objIds.append(exclusion.layer)
    return "|".join([
        str(exclusion.type),
        str(exclusion.position[0]),
        str(exclusion.position[1])] + objIds
    )

def readBoardDrcExclusions(board: pcbnew.BOARD) -> List[DrcExclusion]:
    projectFilename = os.path.splitext(board.GetFileName())[0]+'.kicad_pro'
    try:
        with open(projectFilename, encoding="utf-8") as f:
            project = json.load(f)
    except FileNotFoundError:
        raise FileNotFoundError(f"Board '{board.GetFileName()}' has no project, cannot read DRC exclusions")
    try:
        exclusions = project["board"]["design_settings"]["drc_exclusions"]
    except KeyError:
        return [] # There are no exclusions
    if len(exclusions) > 0 and isinstance(exclusions[0], list):
        exclusions = [x[0] for x in exclusions]
    return [deserializeExclusion(e, board) for e in exclusions]

def runImpl(board, useMm, ignoreExcluded, strict, level, yieldViolation,
            schematicParity=False):
    import faulthandler
    faulthandler.enable(sys.stderr)

    units = EDA_UNITS_MM if useMm else EDA_UNITS_INCH
    boardFile = board.GetFileName()

    if schematicParity:
        _ensureSchematic(boardFile)
    report = _runCliDrc(findKicadCli(), boardFile, strict, schematicParity)
    if ignoreExcluded:
        report.pruneExclusions(_readExclusionsFromProjectFile(boardFile))

    failed = False
    errorName = {
        "drc": "DRC violations",
        "unconnected": "unconnected pads",
        "footprint": "schematic parity issues"
    }
    for k, v in report.items():
        if len(v) == 0:
            continue
        failedCases = []
        for x in v:
            thisFailed = False
            if level == ReportLevel.warning and x.severity == "warning":
                thisFailed = True
            if x.severity == "error":
                thisFailed = True
            if thisFailed:
                failedCases.append(x)
            failed = failed or thisFailed
        if failedCases:

            msg = f"** Found {len(failedCases)} {errorName[k]}: **\n"
            msg += "\n".join([x.format(units) for x in failedCases])
            yieldViolation(msg)
    return failed
