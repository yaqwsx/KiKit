import importlib.util
import io
import json
import os

import pytest

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_JSONC_PATH = os.path.join(_ROOT, "kikit", "jsonc.py")
_PRESETS_DIR = os.path.join(_ROOT, "kikit", "resources", "panelizePresets")

# Import jsonc directly without triggering kikit/__init__.py (which imports pcbnew).
_spec = importlib.util.spec_from_file_location("kikit_jsonc", _JSONC_PATH)
jsonc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(jsonc)


def test_builtin_presets_load():
    for name in sorted(os.listdir(_PRESETS_DIR)):
        if name.endswith(".json"):
            path = os.path.join(_PRESETS_DIR, name)
            with open(path, "r", encoding="utf-8") as f:
                data = jsonc.load(f)
            assert isinstance(data, dict)
            with open(path, "r", encoding="utf-8") as f:
                assert data == json.load(f)


def test_comments_and_trailing_commas():
    sample = """
    {
        // C-style line comment
        # Hash line comment (supported by commentjson)
        /* Single-line block comment */
        /*
         * Multi-line block comment
         */
        "layout": {
            "type": "grid", // inline comment before comma
            "rows": 1, // trailing comma followed by comment
        },
        "framing": {
            "type": "none",
            "thickness": "0mm",
        },
        "items": [
            1,
            2, /* inline block comment */
        ],
    } // comment at EOF without newline"""
    result = jsonc.loads(sample)
    assert result == {
        "layout": {"type": "grid", "rows": 1},
        "framing": {"type": "none", "thickness": "0mm"},
        "items": [1, 2],
    }


def test_strings_are_preserved_verbatim():
    sample = r"""
    {
        "url": "https://example.com/a#b",
        "block": "keep /* this */ inside",
        "comma_brace": "a,}",
        "comma_bracket": "b,]",
        "escaped_quote": "say \"// not a comment\"",
        "escaped_backslash": "path\\"
    }
    """
    result = jsonc.loads(sample)
    assert result == {
        "url": "https://example.com/a#b",
        "block": "keep /* this */ inside",
        "comma_brace": "a,}",
        "comma_bracket": "b,]",
        "escaped_quote": 'say "// not a comment"',
        "escaped_backslash": "path\\",
    }


def test_docs_example_parses():
    sample = """
    {
        // There can be C-like comments
        "layout": {
            "type": "grid",
            "rows": 1,
            "cols": 1,
            "hspace": "0mm",
            "vspace": "0mm",
            "rotation": "0deg",
            "alternation": "none",
            "renamenet": "Board_{n}-{orig}",
            "renameref": "{orig}"
        },
        "source": {
            "type": "auto",
            "tolerance": "1mm"
        },
        "tabs": {
            "type": "normal",
            "source": "none"
        },
        "cuts": {
            "type": "none"
        },
        "framing": {
            "type": "none",
            "thickness": "0mm",
        },
        "post": {
            "type": "auto",
            "millradius": "0mm",
            "copperfill": false
        }
    }
    """
    result = jsonc.loads(sample)
    assert result["framing"] == {"type": "none", "thickness": "0mm"}
    assert result["post"]["copperfill"] is False


def test_load_from_stream():
    stream = io.StringIO('{\n  // stream comment\n  "a": 1,\n}\n')
    assert jsonc.load(stream) == {"a": 1}


@pytest.mark.parametrize("bad", [
    '{"a": 1 /* unterminated',
    '{"a": 1,,}',
    '[1, ,]',
    '[,]',
    '{,}',
    '{"a": ,}',
    '[1/*x*/2]',
    '{"a": "unterminated}',
])
def test_invalid_inputs_raise_json_decode_error(bad):
    with pytest.raises(json.JSONDecodeError):
        jsonc.loads(bad)


def test_line_numbers_preserved_in_errors():
    bad = '{\n/*\nline3\n*/\n// line5\n"a": invalid\n}'
    with pytest.raises(json.JSONDecodeError) as exc:
        jsonc.loads(bad)
    assert exc.value.lineno == 6


def test_crlf_comments_preserve_line_numbers():
    bad = '{\r\n// line2\r\n"a": invalid\r\n}'
    with pytest.raises(json.JSONDecodeError) as exc:
        jsonc.loads(bad)
    assert exc.value.lineno == 3


def test_bare_cr_and_block_comment_before_trailing_comma():
    sample = '{\r// bare cr comment\r"a": [1 /* c */ , 2 /* d */ ,] /* e */ ,\r}'
    assert jsonc.loads(sample) == {"a": [1, 2]}


def test_trailing_comma_after_nested_container():
    assert jsonc.loads('{"a": {"b": [1,],},}') == {"a": {"b": [1]}}
