import json
from pathlib import Path
from types import SimpleNamespace

import pcbnew
import pytest

from kikit import drc
from kikit.drc import (CliDrcExclusion, CliViolation, DrcExclusion, DrcReport,
    serializeExclusion)
from kikit.drc_ui import ReportLevel
from kikit.panelize import Panel

RESOURCES = Path(__file__).parent.parent / "resources"


def item_with_uuid(uuid_value):
    return SimpleNamespace(
        m_Uuid=SimpleNamespace(AsString=lambda: uuid_value)
    )


def test_serializeExclusionSortsCourtyardOverlapItemsByUuid():
    exclusion = DrcExclusion(
        "courtyards_overlap",
        (10, 20),
        [item_with_uuid("bbbbbbbb"), item_with_uuid("aaaaaaaa")]
    )

    assert serializeExclusion(exclusion) == (
        "courtyards_overlap|10|20|aaaaaaaa|bbbbbbbb"
    )


def test_serializeExclusionPreservesItemOrderForOtherViolations():
    exclusion = DrcExclusion(
        "clearance",
        (10, 20),
        [item_with_uuid("bbbbbbbb"), item_with_uuid("aaaaaaaa")]
    )

    assert serializeExclusion(exclusion) == (
        "clearance|10|20|bbbbbbbb|aaaaaaaa"
    )


def run_with_report(monkeypatch, level, **severities):
    """
    Run DRC on a faked kicad-cli report. Severities are given per category.
    Returns the result and the list of printed messages.
    """
    report = DrcReport(**{
        category: [CliViolation(f"{category}_{s}", "", s)
                   for s in severities.get(category, [])]
        for category in ("drc", "unconnected", "footprint")
    })
    monkeypatch.setattr(drc, "findKicadCli", lambda: "kicad-cli")
    monkeypatch.setattr(drc, "_runCliDrc", lambda *args: report)
    messages = []
    failed = drc.runImpl(
        SimpleNamespace(GetFileName=lambda: "board.kicad_pcb"),
        useMm=True, ignoreExcluded=False, strict=False, level=level,
        yieldViolation=messages.append)
    return failed, messages


CATEGORIES = ["drc", "unconnected", "footprint"]


@pytest.mark.parametrize("level", list(ReportLevel))
@pytest.mark.parametrize("category", CATEGORIES)
def test_runImplFailsOnErrorInAnyCategory(monkeypatch, category, level):
    # The other categories contain only warnings; they must not hide the error
    severities = {c: ["warning"] for c in CATEGORIES}
    severities[category] = ["error", "warning"]

    failed, messages = run_with_report(monkeypatch, level, **severities)

    assert failed
    assert any(f"[{category}_error]" in m for m in messages)


def test_runImplWarningsFailOnlyOnWarningLevel(monkeypatch):
    severities = {c: ["warning"] for c in CATEGORIES}

    failed, messages = run_with_report(
        monkeypatch, ReportLevel.error, **severities)
    assert not failed
    assert messages == []

    failed, messages = run_with_report(
        monkeypatch, ReportLevel.warning, **severities)
    assert failed
    assert len(messages) == 3


@pytest.mark.parametrize("level", list(ReportLevel))
def test_runImplPassesOnEmptyReport(monkeypatch, level):
    assert run_with_report(monkeypatch, level) == (False, [])


SLIVERS = [(100, 100), (100, 120)]


def sliver_exclusion(position, layer="F.Cu"):
    # KiCAD stores the layer instead of the second item for copper slivers
    x, y = (pcbnew.FromMM(c) for c in position)
    return f"copper_sliver|{x}|{y}|{drc.NULL_UUID}|{layer}"


def board_with_slivers(path, exclusions, layer=pcbnew.F_Cu):
    """
    Build a board with a copper sliver at each of the SLIVERS positions. Copper
    slivers are errors and kicad-cli reports them without any related items.
    """
    board = pcbnew.BOARD()
    board.SetFileName(str(path / "board.kicad_pcb"))

    outline = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_RECT)
    outline.SetStart(pcbnew.VECTOR2I_MM(90, 90))
    outline.SetEnd(pcbnew.VECTOR2I_MM(130, 130))
    outline.SetLayer(pcbnew.Edge_Cuts)
    board.Add(outline)

    for x, y in SLIVERS:
        polygon = pcbnew.SHAPE_POLY_SET()
        polygon.NewOutline()
        for dx, dy in [(0, 0), (10, -0.5), (10, -5), (15, -5),
                       (15, 5), (10, 5), (10, 0.5)]:
            polygon.Append(pcbnew.VECTOR2I_MM(x + dx, y + dy))
        zone = pcbnew.ZONE(board)
        zone.SetLayer(layer)
        zone.AddPolygon(polygon.Outline(0))
        zone.SetFilledPolysList(layer, polygon)
        zone.SetIsFilled(True)
        board.Add(zone)
    board.Save(board.GetFileName())

    project = json.loads(
        (RESOURCES / "conn.kicad_pro").read_text(encoding="utf-8"))
    settings = project["board"]["design_settings"]
    settings["rule_severities"]["copper_sliver"] = "error"
    settings["drc_exclusions"] = exclusions
    (path / "board.kicad_pro").write_text(
        json.dumps(project), encoding="utf-8")
    return board


@pytest.mark.parametrize("excluded, ignoreExcluded, reported", [
    ([], True, 2),
    (SLIVERS[:1], True, 1),
    (SLIVERS, True, 0),
    (SLIVERS, False, 2),
])
def test_exclusionsOfViolationsWithoutItems(
        tmp_path, excluded, ignoreExcluded, reported):
    board = board_with_slivers(
        tmp_path, [sliver_exclusion(x) for x in excluded])
    messages = []

    failed = drc.runImpl(
        board, useMm=True, ignoreExcluded=ignoreExcluded, strict=False,
        level=ReportLevel.error, yieldViolation=messages.append)

    assert "".join(messages).count("[copper_sliver]") == reported
    assert failed == (reported > 0)


def clearance(*uuids, excluded=False, actual="0.1 mm"):
    return CliViolation("clearance", f"Clearance violation ({actual})", "error",
        [{"uuid": x} for x in uuids], excluded)


@pytest.mark.parametrize("violations, exclusions, reported", [
    # KiCAD can report the items in a different order than the exclusion
    ([clearance("b", "a")], [["a", "b"]], 0),
    # The same items collide on two places, only one of them is excluded
    ([clearance("a", "b", actual="0 mm"), clearance("a", "b", excluded=True)],
        [["a", "b"]], 1),
    ([clearance("a", "b"), clearance("b", "a", actual="0 mm")], [["a", "b"]], 1),
    # Both places are excluded, KiCAD recognized only one of them
    ([clearance("b", "a", actual="0 mm"), clearance("a", "b", excluded=True)],
        [["a", "b"], ["a", "b"]], 0),
    # A violation on multiple layers can have only a single exclusion. KiCAD 10
    # uses it for all of them, KiCAD 9 only for the first one.
    ([clearance("a", "b", excluded=True)] * 2, [["a", "b"]], 0),
    ([clearance("a", "b"), clearance("a", "b", excluded=True)], [["a", "b"]], 0),
    ([clearance("b", "a")] * 2, [["a", "b"]], 0),
    ([clearance("a", "c")], [["a", "b"]], 1),
])
def test_exclusionPrunesSingleViolation(violations, exclusions, reported):
    report = DrcReport(drc=violations, unconnected=[], footprint=[])

    report.pruneExclusions([CliDrcExclusion("clearance", x) for x in exclusions])

    assert len(report.drc) == reported
    assert not any(x.excluded for x in report.drc)


ITEM_A = "922f3465-f667-4eb9-90ee-a82293a759ec"
ITEM_B = "f9be7bcb-840b-4ade-a7d4-31f923b7780f"


@pytest.mark.parametrize("fields, serialized", [
    (f"copper_sliver|1|2|{drc.NULL_UUID}|B.Cu", None),
    (f"generic_error|1|2|{ITEM_A}|F.Cu", None),
    # Written by KiCAD 8
    (f"generic_error|1|2|{ITEM_A}|{ITEM_B}", None),
    (f"starved_thermal|1|2|{ITEM_A}|{ITEM_B}|B.Cu", None),
    (f"starved_thermal|1|2|{ITEM_A}|{ITEM_B}", None),
    (f"clearance|1|2|{ITEM_A}|{ITEM_B}", None),
    (f"isolated_copper|1|2|{ITEM_A}|{drc.NULL_UUID}", None),
    # Written by KiKit before it handled the layers
    (f"copper_sliver|1|2|{drc.NULL_UUID}|{drc.NULL_UUID}", None),
    # KiCAD reads both forms and does not use the additional fields
    (f"unconnected_items|1|2|F.Cu|1|{ITEM_A}|{ITEM_B}",
     f"unconnected_items|1|2|{ITEM_A}|{ITEM_B}"),
])
def test_exclusionRoundTrip(monkeypatch, fields, serialized):
    monkeypatch.setattr(drc, "resolveItem", lambda board, uuid:
        None if uuid.AsString() == drc.NULL_UUID
             else item_with_uuid(uuid.AsString()))

    exclusion = drc.deserializeExclusion(fields, None)

    assert serializeExclusion(exclusion) == (serialized or fields)


@pytest.mark.parametrize("exclusion", [
    f"starved_thermal|1|2|{ITEM_A}|{ITEM_B}|B.Cu",
    f"unconnected_items|1|2|F.Cu|1|{ITEM_A}|{ITEM_B}",
])
def test_layerIsNotAnItemOfExclusion(tmp_path, exclusion):
    (tmp_path / "board.kicad_pro").write_text(json.dumps(
        {"board": {"design_settings": {"drc_exclusions": [exclusion]}}}))

    (parsed,) = drc._readExclusionsFromProjectFile(
        str(tmp_path / "board.kicad_pcb"))

    assert parsed.uuids == [ITEM_A, ITEM_B]


@pytest.mark.parametrize("excluded", [[], SLIVERS[:1], SLIVERS])
def test_panelKeepsExclusionsWithoutItems(tmp_path, excluded):
    # KiCAD falls back to F.Cu if the layer in an exclusion is not valid
    source = board_with_slivers(
        tmp_path, [sliver_exclusion(x, "B.Cu") for x in excluded], pcbnew.B_Cu)
    panel = Panel(str(tmp_path / "panel.kicad_pcb"))
    panel.appendBoard(source.GetFileName(), pcbnew.VECTOR2I_MM(50, 60))
    panel.save()
    messages = []

    drc.runImpl(
        pcbnew.LoadBoard(str(tmp_path / "panel.kicad_pcb")),
        useMm=True, ignoreExcluded=True, strict=False,
        level=ReportLevel.error, yieldViolation=messages.append)

    assert "".join(messages).count("[copper_sliver]") == 2 - len(excluded)


def test_boardWithoutProjectHasNoExclusions(tmp_path):
    board = board_with_slivers(tmp_path, [])
    (tmp_path / "board.kicad_pro").unlink()

    def run(level):
        messages = []
        failed = drc.runImpl(
            board, useMm=True, ignoreExcluded=True, strict=False, level=level,
            yieldViolation=messages.append)
        return failed, "".join(messages).count("[copper_sliver]")

    # Slivers are warnings by default
    assert run(ReportLevel.error) == (False, 0)
    assert run(ReportLevel.warning) == (True, 2)


@pytest.mark.parametrize("lines, tested", [
    (["Found 5 violations", "Found 6 unconnected items",
      "Found 0 schematic parity issues"], True),
    (["Found 5 violations", "Found 6 unconnected items"], False),
])
def test_skippedParityIsRecognized(lines, tested):
    output = "\n".join([*lines, "Saved DRC Report to /tmp/tmp1.json", ""])

    assert drc._parityTested(output, "/tmp/tmp1.json") == tested
