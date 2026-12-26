import os
import sys

import pytest

import kikit
from kikit import present
from kikit.present import importTemplateRenderer

_DEFAULT_TEMPLATE = os.path.join(
    os.path.dirname(kikit.__file__), "resources", "present", "templates", "default", "index.html"
)


def _render(context):
    # The renderer comes from PcbDraw, which is an optional dependency
    pytest.importorskip("pcbdraw.html_template")
    with open(_DEFAULT_TEMPLATE, encoding="utf-8") as f:
        return importTemplateRenderer()(f.read(), context)


def test_default_template_full_context():
    rendered = _render(
        {
            "repo": "https://example.com/repo",
            "gitRev": "abcdef1234567890",
            "gitRevShort": "abcdef1",
            "datetime": "2026-12-26 15:00",
            "name": 'My Board <Rev "1">',
            "description": "<p>Rendered <strong>markdown</strong></p>",
            "boards": [
                {
                    "front": "img/front.png",
                    "back": "img/back.png",
                    "name": "Main & Power",
                    "comment": "Rev 'A' `note`",
                    "file": "main.kicad_pcb",
                    "gerbers": "main-gerbers.zip",
                }
            ],
        },
    )
    assert "<title>My Board &lt;Rev &quot;1&quot;&gt;</title>" in rendered
    assert '<a href="https://example.com/repo/tree/abcdef1234567890">' in rendered
    assert "abcdef1" in rendered
    assert "<p>Rendered <strong>markdown</strong></p>" in rendered
    assert "<h3>Main &amp; Power</h3>" in rendered
    assert "<p>Rev &#x27;A&#x27; &#x60;note&#x60;</p>" in rendered
    assert 'href="main.kicad_pcb"' in rendered
    assert 'href="main-gerbers.zip"' in rendered


def test_default_template_without_git_or_repo_or_boards():
    rendered = _render(
        {
            "repo": "",
            "gitRev": None,
            "gitRevShort": None,
            "datetime": "2026-12-26",
            "name": "Minimal",
            "description": "",
            "boards": [],
        },
    )
    assert "git revision" not in rendered
    assert "boardPreview" not in rendered
    assert "<title>Minimal</title>" in rendered


def test_default_template_git_without_repo_omits_link():
    rendered = _render(
        {
            "repo": None,
            "gitRev": "1234567890",
            "gitRevShort": "1234567",
            "datetime": "2026-12-26",
            "name": "Local",
            "description": "",
            "boards": [],
        },
    )
    assert "git revision" in rendered
    assert "1234567" in rendered
    assert "/tree/" not in rendered


@pytest.mark.parametrize("missing", ["pcbdraw", "pcbdraw.html_template"])
def test_missing_or_old_pcbdraw_is_reported(monkeypatch, missing):
    monkeypatch.setitem(sys.modules, missing, None)
    if missing == "pcbdraw":
        monkeypatch.delitem(sys.modules, "pcbdraw.html_template", raising=False)
    with pytest.raises(RuntimeError, match="PcbDraw 1.5.0 or newer"):
        importTemplateRenderer()


@pytest.mark.parametrize("renderer", ["plot", "render"])
def test_board_is_drawn_by_pcbdraw_of_current_interpreter(monkeypatch, renderer):
    calls = []
    monkeypatch.setattr(present.subprocess, "check_call",
        lambda cmd, env: calls.append((cmd, env)))
    monkeypatch.setattr(present, "findKicadCli", lambda: "/found/kicad-cli")
    monkeypatch.delenv("KICAD_CLI", raising=False)

    present.drawBoard("in.kicad_pcb", "out.png", "back", renderer)
    monkeypatch.setenv("KICAD_CLI", "/users/kicad-cli")
    present.drawBoard("in.kicad_pcb", "out.png", "back", renderer)

    cmd, env = calls[0]
    assert cmd[:4] == [sys.executable, "-m", "pcbdraw.ui", renderer]
    assert cmd[-3:] == ["--side=back", "in.kicad_pcb", "out.png"]
    assert env["KICAD_CLI"] == "/found/kicad-cli"
    assert calls[1][1]["KICAD_CLI"] == "/users/kicad-cli"
