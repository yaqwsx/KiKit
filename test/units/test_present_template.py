import importlib.util
import os

import pytest

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_MODULE_PATH = os.path.join(_ROOT, "kikit", "html_template.py")
_DEFAULT_TEMPLATE = os.path.join(
    _ROOT, "kikit", "resources", "present", "templates", "default", "index.html"
)

# Load html_template directly without triggering kikit/__init__.py (imports pcbnew).
_spec = importlib.util.spec_from_file_location("kikit_html_template", _MODULE_PATH)
html_template = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(html_template)


def _read_default_template():
    with open(_DEFAULT_TEMPLATE, "r", encoding="utf-8") as f:
        return f.read()


def test_default_template_full_context():
    rendered = html_template.renderTemplate(
        _read_default_template(),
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
    rendered = html_template.renderTemplate(
        _read_default_template(),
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
    rendered = html_template.renderTemplate(
        _read_default_template(),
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


def test_escaping_matches_pybars3_six_chars():
    out = html_template.renderTemplate(
        "{{val}}|{{{val}}}|{{& val}}",
        {"val": """<&>"'`"""},
    )
    assert out == """&lt;&amp;&gt;&quot;&#x27;&#x60;|<&>"'`|<&>"'`"""


def test_if_unless_else_each_and_comments():
    tpl = (
        "{{! single comment }}{{!-- multi\nline --}}"
        "{{#if flag}}yes{{else}}no{{/if}}|"
        "{{#unless flag}}hidden{{else}}shown{{/unless}}|"
        "{{#each items}}[{{this.k}}:{{k}}:{{this}}]{{else}}empty{{/each}}|"
        "{{#each emptyItems}}x{{else}}none{{/each}}|"
        "{{a.b.c}}|{{missing}}"
    )
    rendered = html_template.renderTemplate(
        tpl,
        {
            "flag": True,
            "items": [{"k": "v1"}, {"k": "v2"}],
            "emptyItems": [],
            "a": {"b": {"c": 42}},
        },
    )
    assert "[v1:v1:" in rendered
    assert rendered.startswith("yes|shown|[v1:v1:")
    assert rendered.endswith("|none|42|")


def test_scalar_each_and_attribute_safety():
    tpl = "{{#each nums}}{{this}},{{/each}}"
    assert html_template.renderTemplate(tpl, {"nums": [1, 2, 3]}) == "1,2,3,"
    # Dict-only lookup does not leak Python object attributes like __class__.
    assert html_template.renderTemplate("{{x.__class__}}", {"x": "hi"}) == ""


@pytest.mark.parametrize(
    "bad_template",
    [
        # CVE-2026-119716 / CWE-94 style bracketed code-injection payload
        '{{foo["] + __import__("os").system("echo PWN") + ["]}}',
        "{{helper arg}}",
        "{{> partial}}",
        "{{#with obj}}{{/with}}",
        "{{#if a}}unclosed",
        "{{#if a}}{{/each}}",
        "{{/if}}",
        "{{else}}",
        "{{#if a}}1{{else}}2{{else}}3{{/if}}",
        "{{unclosed",
        "{{{unclosed}}",
        "{{!unclosed",
        "{{!--unclosed",
        "{{}}",
        "{{a..b}}",
    ],
)
def test_rejects_malformed_or_injection_templates(bad_template):
    with pytest.raises(ValueError):
        html_template.renderTemplate(bad_template, {"a": True, "obj": {}})
