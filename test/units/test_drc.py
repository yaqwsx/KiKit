from types import SimpleNamespace

import pytest

from kikit import drc
from kikit.drc import CliViolation, DrcExclusion, DrcReport, serializeExclusion
from kikit.drc_ui import ReportLevel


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
