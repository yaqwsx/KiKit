import pytest

from kikit.panelize_ui import HookPlugin


@pytest.mark.parametrize("spec, expected", [
    ("pkg.mod.Plugin", ("pkg.mod", "Plugin", "")),
    ("pkg.mod.Plugin:", ("pkg.mod", "Plugin", "")),
    ("pkg.mod.Plugin:arg", ("pkg.mod", "Plugin", "arg")),
    ("pkg.mod.Plugin:key: a.b:c", ("pkg.mod", "Plugin", "key: a.b:c")),
    ("dir/file.py.Plugin", ("dir/file.py", "Plugin", "")),
    ("dir/file.py.Plugin:arg", ("dir/file.py", "Plugin", "arg")),
])
def test_hookPluginSpecification(spec, expected):
    assert HookPlugin().convert(spec, None, None) == expected
