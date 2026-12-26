from dataclasses import dataclass
import os
from typing import Any, List
from kikit import plugin
from kikit.units import readLength, readAngle, readPercents
from kikit.defs import Layer, EDA_TEXT_HJUSTIFY_T, EDA_TEXT_VJUSTIFY_T, PAPER_SIZES

class PresetError(RuntimeError):
    pass

ANCHORS = ["tl", "tr", "bl", "br", "mt", "mb", "ml", "mr", "c"]
PAPERS = ["inherit"] + PAPER_SIZES + ["user"]

@dataclass
class FootprintId:
    lib: str
    footprint: str

class SectionBase:
    def __init__(self, isGuiRelevant, description):
        self.description = description
        self.isGuiRelevant = isGuiRelevant

    def validate(self, x: str) -> Any:
        raise NotImplementedError("Validate was not overridden for SectionBase")

class SLength(SectionBase):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def validate(self, x):
        return readLength(x)

class SPercent(SectionBase):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def validate(self, x):
        x = x.strip()
        if not x.endswith("%"):
            raise PresetError("Percentage error has to end with %")
        return readPercents(x)

class SLengthOrPercent(SectionBase):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def validate(self, x):
        x = x.strip()
        if x.endswith("%"):
            return readPercents(x)
        return readLength(x)

class SAngle(SectionBase):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def validate(self, x):
        return readAngle(x)

class SNum(SectionBase):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def validate(self, x):
        return int(x)

class SNaturalNum(SNum):
    def validate(self, x):
        val = int(x)
        if val < 0:
            raise PresetError(f"A non-negative number expected, got '{x}'")
        return val

class SStr(SectionBase):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def validate(self, x):
        return str(x)

class SPlugin(SectionBase):
    seq: int = 0

    def __init__(self, pluginType, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.pluginType = pluginType

    def validate(self, x):
        if x == "none":
            return None
        self.seq += 1

        pieces = str(x).rsplit(".", maxsplit=1)
        if len(pieces) != 2:
            raise RuntimeError(f"Invalid plugin specification '{x}'")
        moduleName, pluginName = pieces[0], pieces[1]
        plugin = self.loadFromFile(moduleName, pluginName) if moduleName.endswith(".py") \
                 else self.loadFromModule(moduleName, pluginName)
        if not issubclass(plugin, self.pluginType):
            raise RuntimeError(f"Invalid plugin type specified, {self.pluginType.__name__} expected")
        setattr(plugin, "__kikit_preset_repr", x)
        return plugin

    def loadFromFile(self, file, name):
        import importlib.util

        if not os.path.exists(file):
            raise RuntimeError(f"File {file} doesn't exist")
        spec = importlib.util.spec_from_file_location(
                f"kikit.user.SPlugin_{self.seq}",
                file)
        if spec is None:
            raise RuntimeError(f"Plugin module '{file}' doesn't exist")
        pluginModule = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pluginModule)
        return getattr(pluginModule, name)

    def loadFromModule(self, module, name):
        import importlib
        pluginModule = importlib.import_module(module)
        return getattr(pluginModule, name)

class SChoiceBase(SectionBase):
    def __init__(self, vals, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.vals = vals

    def validate(self, s):
        if s not in self.vals:
            c = ", ".join(self.vals)
            raise PresetError(f"'{s}' is not allowed Use one of {c}.")
        return s

class SChoice(SChoiceBase):
    def __init__(self, vals, *args, **kwargs):
        super().__init__(vals, *args, **kwargs)

class SBool(SChoiceBase):
    def __init__(self, *args, **kwargs):
        super().__init__(["True", "False"], *args, **kwargs)

    def validate(self, s):
        if isinstance(s, bool):
            return s
        if isinstance(s, str):
            sl = str(s).lower()
            if sl in ["1", "true", "yes"]:
                return True
            if sl in ["0", "false", "no"]:
                return False
            raise PresetError(f"Uknown boolean value '{s}'")
        raise PresetError(f"Got {s}, expected boolean value")

class SHJustify(SChoiceBase):
    def __init__(self, *args, **kwargs):
        super().__init__(["left", "right", "center"], *args, **kwargs)

    def validate(self, s):
        choices = {
            "left": EDA_TEXT_HJUSTIFY_T.GR_TEXT_HJUSTIFY_LEFT,
            "right": EDA_TEXT_HJUSTIFY_T.GR_TEXT_HJUSTIFY_RIGHT,
            "center": EDA_TEXT_HJUSTIFY_T.GR_TEXT_HJUSTIFY_CENTER
        }
        if s in choices:
            return choices[s]
        raise PresetError(f"'{s}' is not valid justification value")

class SVJustify(SChoiceBase):
    def __init__(self, *args, **kwargs):
        super().__init__(["top", "bottom", "center"], *args, **kwargs)

    def validate(self, s):
        choices = {
            "top": EDA_TEXT_VJUSTIFY_T.GR_TEXT_VJUSTIFY_TOP,
            "center": EDA_TEXT_VJUSTIFY_T.GR_TEXT_VJUSTIFY_CENTER,
            "bottom": EDA_TEXT_VJUSTIFY_T.GR_TEXT_VJUSTIFY_BOTTOM
        }
        if s in choices:
            return choices[s]
        raise PresetError(f"'{s}' is not valid justification value")

class SLayer(SChoiceBase):
    def __init__(self, *args, **kwargs):
        super().__init__(
            [item.name.replace("Layer.", "").replace("_", ".")
                for item in Layer], *args, **kwargs)

    def validate(self, s):
        if isinstance(s, int) or s.isdigit():
            if int(s) in tuple(item.value for item in Layer):
                return Layer(int(s))
            raise PresetError(f"{s} is not a valid layer number")
        if isinstance(s, str):
            try:
                return Layer[s.replace(".", "_")]
            except Exception:
                pass
        raise PresetError(f"Got {s}, expected layer name or number")

class SList(SectionBase):
    def validate(self, x: str) -> Any:
        return [v.strip() for v in x.split(",")]

class SLayerList(SList):
    def __init__(self, isGuiRelevant, description, shortcuts={}):
        super().__init__(isGuiRelevant, description)
        self._shortcuts = shortcuts

    def validate(self, x: str) -> Any:
        if x in self._shortcuts:
            return self._shortcuts[x]
        return [self.readLayer(x) for x in super().validate(x)]

    def readLayer(self, s: str) -> Layer:
        if isinstance(s, int) or s.isdigit():
            if int(s) in tuple(item.value for item in Layer):
                return Layer(int(s))
            raise PresetError(f"{s} is not a valid layer number")
        if isinstance(s, str):
            try:
                return Layer[s.replace(".", "_")]
            except Exception:
                pass
        raise PresetError(f"Got {s}, expected layer name or number")

class SFootprintList(SList):
    def validate(self, x: str) -> Any:
        result: List[FootprintId] = []
        for v in super().validate(x):
            s = v.split(":", 1)
            if len(s) != 2:
                PresetError(f"'{v}' is not a valid footprint name in the form '<lib>:<footprint>'")
            result.append(FootprintId(s[0], s[1]))
        return result


def validateSection(name, sectionDefinition, section):
    try:
        for key, validator in sectionDefinition.items():
            if key not in section:
                continue
            section[key] = validator.validate(section[key])
    except Exception as e:
        raise PresetError(f"Error in section {name}: {e}")
    return section

def typeIn(values):
    return lambda section: section["type"] in values

def always():
    return lambda section: True

def never():
    return lambda section: False

LAYOUT_SECTION = {
    "type": SChoice(
        ["grid", "plugin"],
        always(),
        "Layout type"),
    "alternation": SChoice(
        ["none", "rows", "cols", "rowsCols"],
        typeIn(["grid", "plugin"]),
        "Specify alternations of board rotation"),
    "hspace": SLength(
        always(),
        "Specify horizontal gap between the boards"),
    "vspace": SLength(
        always(),
        "Specify vertical gap between the boards"),
    "space": SLength(
        never(),
        "Specify the gap between the boards in both direction"),
    "hevendiff": SLength(
        always(),
        "Extra spacing added to even spaces between boards columns"),
    "vevendiff": SLength(
        always(),
        "Extra spacing added to even spaces between boards rows"),
    "hbackbone": SLength(
        typeIn(["grid", "plugin"]),
        "The width of horizontal backbone (0 means no backbone)"),
    "vbackbone": SLength(
        typeIn(["grid", "plugin"]),
        "The width of vertical backbone (0 means no backbone)"),
    "hboneskip": SNaturalNum(
        typeIn(["grid", "plugin"]),
        "Skip every given number of horizontal backbones"),
    "vboneskip": SNaturalNum(
        typeIn(["grid", "plugin"]),
        "Skip every given number of vertical backbones"),
    "hbonefirst": SNaturalNum(
        typeIn(["grid", "plugin"]),
        "Specify first horizontal backbone to render"),
    "vbonefirst": SNaturalNum(
        typeIn(["grid", "plugin"]),
        "Specify first vertical backbone to render"),
    "rotation": SAngle(
        always(),
        "Rotate the boards before placing them in the panel"),
    "rows": SNaturalNum(
        typeIn(["grid", "plugin"]),
        "Specify the number of rows in the grid pattern"),
    "cols": SNaturalNum(
        typeIn(["grid", "plugin"]),
        "Specify the number of columns in the grid pattern"),
    "vbonecut": SBool(
        typeIn(["grid", "plugin"]),
        "Add cuts in vertical backbones for easier depanelization"),
    "hbonecut": SBool(
        typeIn(["grid", "plugin"]),
        "Add cuts in horizontal backbones for easier depanelization"),
    "renamenet": SStr(
        always(),
        "Net renaming pattern"),
    "renameref": SStr(
        always(),
        "Reference renaming pattern"),
    "baketext": SBool(
        always(),
        "Substitute variables in text elements"
    ),
    "bakeref": SBool(
        always(),
        "Bake old references before renaming"
    ),
    "code": SPlugin(
        plugin.LayoutPlugin,
        typeIn(["plugin"]),
        "Plugin specification as moduleName.pluginName"),
    "arg": SStr(
        typeIn(["plugin"]),
        "String argument for the layout plugin")
}

def ppLayout(section):
    section = validateSection("layout", LAYOUT_SECTION, section)
    # The space parameter overrides hspace and vspace
    if "space" in section:
        section["hspace"] = section["vspace"] = section["space"]

SOURCE_SECTION = {
    "type": SChoice(
        ["auto", "rectangle", "annotation"],
        always(),
        "Source type"),
    "tolerance": SLength(
        typeIn(["auto", "annotation"]),
        "Tolerance enlarges the source area by given amount"),
    "tlx": SLength(
        typeIn(["rectangle"]),
        "Corner of the rectangle"),
    "tly": SLength(
        typeIn(["rectangle"]),
        "Corner of the rectangle"),
    "brx": SLength(
        typeIn(["rectangle"]),
        "Corner of the rectangle"),
    "bry": SLength(
        typeIn(["rectangle"]),
        "Corner of the rectangle"),
    "ref": SStr(
        typeIn(["annotation"]),
        "Specify reference of KiKit annotation symbol"),
    "layer": SLayer(
        typeIn(["annotation"]),
        "Specify layer for annotation lines (default: Edge.Cuts)"),
    "stack": SChoice(
        ["inherit", "2layer", "4layer", "6layer"],
        always(),
        "Specify the number of layers of the panel")
}

def ppSource(section):
    section = validateSection("source", SOURCE_SECTION, section)

TABS_SECTION = {
    "type": SChoice(
        ["none", "fixed", "spacing", "full", "corner", "annotation", "plugin"],
        always(),
        "Tab type"),
    "vwidth": SLength(
        typeIn(["fixed", "spacing", "plugin"]),
        "Specify width of vertical tabs"),
    "hwidth": SLength(
        typeIn(["fixed", "spacing", "plugin"]),
        "Specify width of horizontal tabs"),
    "width": SLength(
        typeIn(["corner", "plugin"]),
        "Specify tab width"),
    "mindistance": SLength(
        typeIn(["fixed", "plugin"]),
        "Minimal spacing between the tabs. If there are too many tabs, their count is reduced."),
    "spacing": SLength(
        typeIn(["spacing", "plugin"]),
        "The maximum spacing of the tabs."),
    "vcount": SNum(
        typeIn(["fixed", "plugin"]),
        "Number of tabs in a given direction."),
    "hcount": SNum(
        typeIn(["fixed", "plugin"]),
        "Number of tabs in a given direction."),
    "cutout": SLength(
        typeIn(["fixed", "full", "plugin"]),
        "Depth of cutouts into the frame"),
    "patchcorners": SBool(
        typeIn(["fixed", "full", "plugin"]),
        "This option has no effect, corners are always patched"
    ),
    "tabfootprints": SFootprintList(
        typeIn(["annotation", "plugin"]),
        "Specify custom footprints that will be used for tab annotations."),
    "fillet": SLength(
        typeIn(["fixed", "spacing", "corner", "annotation", "plugin"]),
        "Specify tab fillet radius (experimental)"
    ),
    "code": SPlugin(
        plugin.TabsPlugin,
        typeIn(["plugin"]),
        "Plugin specification as moduleName.pluginName"),
    "arg": SStr(
        typeIn(["plugin"]),
        "String argument for the layout plugin")
}

def ppTabs(section):
    section = validateSection("tabs", TABS_SECTION, section)
    if "width" in section:
        section["vwidth"] = section["hwidth"] = section["width"]

CUTS_SECTION = {
    "type": SChoice(
        ["none", "mousebites", "vcuts", "layer", "plugin"],
        always(),
        "Cut type"),
    "drill": SLength(
        typeIn(["mousebites", "plugin"]),
        "Drill diameter"),
    "spacing": SLength(
        typeIn(["mousebites", "plugin"]),
        "Hole spacing"),
    "offset": SLength(
        typeIn(["mousebites", "vcuts", "plugin"]),
        "Offset cuts into the board"),
    "prolong": SLength(
        typeIn(["mousebites", "layer", "plugin"]),
        "Tangentiall prolong cuts (to cut mill fillets)"),
    "clearance": SLength(
        typeIn(["vcuts", "plugin"]),
        "Add copper clearance around V-cuts"),
    "cutcurves": SBool(
        typeIn(["vcuts", "plugin"]),
        "Approximate curves with straight cut"),
    "linewidth": SLength(
        typeIn(["vcuts", "layer", "plugin"]),
        "Line width to plot cuts with"),
    "textthickness": SLength(
        typeIn(["vcuts", "plugin"]),
        "Text thickness for width"),
    "textsize": SLength(
        typeIn(["vcuts", "plugin"]),
        "Text size for vcuts"),
    "endprolongation": SLength(
        typeIn(["vcuts", "plugin"]),
        "Prolongation on the end of V-CUT without text"),
    "textprolongation": SLength(
        typeIn(["vcuts", "plugin"]),
        "Prolongation of the text size of V-CUT"),
    "textoffset": SLength(
        typeIn(["vcuts", "plugin"]),
        "Text offset from the V-CUT"),
    "template": SStr(
        typeIn(["vcuts", "plugin"]),
        "Text template for the V-CUT"),
    "layer": SLayer(
        typeIn(["vcuts", "layer", "plugin"]),
        "Specify layer for the drawings"),
    "code": SPlugin(
        plugin.CutsPlugin,
        typeIn(["plugin"]),
        "Plugin specification as moduleName.pluginName"),
    "arg": SStr(
        typeIn(["plugin"]),
        "String argument for the layout plugin")
}

def ppCuts(section):
    section = validateSection("cuts", CUTS_SECTION, section)

FRAMING_SECTION = {
    "type": SChoice(
        ["none", "railstb", "railslr", "frame", "tightframe", "plugin"],
        always(),
        "Framing type"),
    "hspace": SLength(
        typeIn(["frame", "railslr", "tightframe", "plugin"]),
        "Horizontal space between PCBs and the frame"),
    "vspace": SLength(
        typeIn(["frame", "railstb", "tightframe", "plugin"]),
        "Vertical space between PCBs and the frame"),
    "space": SLength(
        never(),
        "Space between frame/rails and PCBs"),
    "width": SLength(
        typeIn(["frame", "railstb", "railslr", "tightframe", "plugin"]),
        "Width of the framing"),
    "mintotalheight": SLength(
        typeIn(["frame", "railstb", "railslr", "tightframe", "plugin"]),
        "Minimal height of the panel"
    ),
    "mintotalwidth": SLength(
        typeIn(["frame", "railstb", "railslr", "tightframe", "plugin"]),
        "Minimal width of the panel"
    ),
    "maxtotalheight": SLength(
        typeIn(["frame", "railstb", "railslr", "tightframe", "plugin"]),
        "Maximal height of the panel"
    ),
    "maxtotalwidth": SLength(
        typeIn(["frame", "railstb", "railslr", "tightframe", "plugin"]),
        "Maximal width of the panel"
    ),
    "slotwidth": SLength(
        typeIn(["tightframe", "plugin"]),
        "Width of the milled slot"),
    "cuts": SChoice(
        ["none", "both", "v", "h"],
        typeIn(["frame", "plugin"]),
        "Add cuts to the corners of the frame"),
    "chamferwidth": SLength(
        typeIn(["tightframe", "frame", "railslr", "railstb", "plugin"]),
        "Add chamfer to the 4 corners of the panel. Specify chamfer width."),
    "chamferheight": SLength(
        typeIn(["tightframe", "frame", "railslr", "railstb", "plugin"]),
        "Add chamfer to the 4 corners of the panel. Specify chamfer height."),
    "chamfer": SLength(
        never(),
        "Add chamfer to the 4 corners of the panel. Specifies a 45° chamfer."),
    "fillet": SLength(
        typeIn(["tightframe", "frame", "railslr", "railstb", "plugin"]),
        "Add fillet to the 4 corners of the panel. Specify fillet radius."),
    "code": SPlugin(
        plugin.FramingPlugin,
        typeIn(["plugin"]),
        "Plugin specification as moduleName.pluginName"),
    "arg": SStr(
        typeIn(["plugin"]),
        "String argument for the layout plugin")
}

def ppFraming(section):
    section = validateSection("framing", FRAMING_SECTION, section)
    # The space parameter overrides hspace and vspace
    if "space" in section:
        section["hspace"] = section["vspace"] = section["space"]
    if "chamfer" in section:
        section["chamferwidth"] = section["chamferheight"] = section["chamfer"]

TOOLING_SECTION = {
    "type": SChoice(
        ["none", "3hole", "4hole", "plugin"],
        always(),
        "Tooling type"),
    "hoffset": SLength(
        typeIn(["3hole", "4hole", "plugin"]),
        "Horizontal offset for the hole"),
    "voffset": SLength(
        typeIn(["3hole", "4hole", "plugin"]),
        "Vertical offset for the hole"),
    "size": SLength(
        typeIn(["3hole", "4hole", "plugin"]),
        "Hole diameter"),
    "paste": SBool(
        typeIn(["3hole", "4hole", "plugin"]),
        "Include holes on the paste layer"),
    "soldermaskmargin": SLength(
        typeIn(["3hole", "4hole", "plugin"]),
        "Solder mask expansion/margin"),
    "code": SPlugin(
        plugin.ToolingPlugin,
        typeIn(["plugin"]),
        "Plugin specification as moduleName.pluginName"),
    "arg": SStr(
        typeIn(["plugin"]),
        "String argument for the layout plugin")
}

def ppTooling(section):
    section = validateSection("tooling", TOOLING_SECTION, section)

FIDUCIALS_SECTION = {
    "type": SChoice(
        ["none", "3fid", "4fid", "plugin"],
        always(),
        "Fiducial type"),
    "hoffset": SLength(
        typeIn(["3fid", "4fid", "plugin"]),
        "Horizontal offset for the fiducial"),
    "voffset": SLength(
        typeIn(["3fid", "4fid", "plugin"]),
        "Vertical offset for the fiducial"),
    "coppersize": SLength(
        typeIn(["3fid", "4fid", "plugin"]),
        "Diameter of the copper part"),
    "opening": SLength(
        typeIn(["3fid", "4fid", "plugin"]),
        "Diameter of the opening"),
    "paste": SBool(
        typeIn(["3fid", "4fid", "plugin"]),
        "Include fiducials on the paste layer"),
    "code": SPlugin(
        plugin.FiducialsPlugin,
        typeIn(["plugin"]),
        "Plugin specification as moduleName.pluginName"),
    "arg": SStr(
        typeIn(["plugin"]),
        "String argument for the layout plugin")
}

def ppFiducials(section):
    section = validateSection("fiducials", FIDUCIALS_SECTION, section)

TEXT_SECTION = {
    "type": SChoice(
        ["none", "simple"],
        always(),
        "Text type"),
    "hoffset": SLength(
        typeIn(["simple"]),
        "Horizontal offset of the text from anchor"),
    "voffset": SLength(
        typeIn(["simple"]),
        "Vertical offset of the text from anchor"),
    "width": SLength(
        typeIn(["simple"]),
        "Width of a character"),
    "height": SLength(
        typeIn(["simple"]),
        "Height of a character"),
    "thickness": SLength(
        typeIn(["simple"]),
        "Thickness of a character"),
    "hjustify": SHJustify(
        typeIn(["simple"]),
        "Text alignment"),
    "vjustify": SVJustify(
        typeIn(["simple"]),
        "Text alignment"),
    "layer": SLayer(
        typeIn(["simple"]),
        "Text layer"),
    "orientation": SAngle(
        typeIn(["simple"]),
        "Orientation of the text"),
    "text": SStr(
        typeIn(["simple"]),
        "Text to render"),
    "anchor": SChoice(
        ANCHORS,
        typeIn(["simple"]),
        "Anchor for positioning the text"),
    "plugin": SPlugin(
        plugin.TextVariablePlugin,
        typeIn(["simple"]),
        "Plugin for extra text variables")
}

def ppText(section):
    section = validateSection("text", TEXT_SECTION, section)

COPPERFILL_SECTION = {
    "type": SChoice(
        ["none", "solid", "hatched", "hex"],
        always(),
        "Fill non board areas with copper"),
    "clearance": SLength(
        typeIn(["solid", "hatched", "hex"]),
        "Clearance between the fill and boards"),
    "edgeclearance": SLength(
        typeIn(["solid", "hatched", "hex"]),
        "Clearance between the fill and boards"),
    "layers": SLayerList(
        typeIn(["solid", "hatched", "hex"]),
        "Specify which layer to fill with copper",
        {
            # Resolve this shortcut once the panel's enabled layers are known.
            "all": "all"
        }),
    "width": SLength(
        typeIn(["hatched"]),
        "Width of hatch strokes"),
    "spacing": SLength(
        typeIn(["hatched", "hex"]),
        "Spacing of hatch strokes or hexagons"),
    "orientation": SAngle(
        typeIn(["hatched"]),
        "Orientation of the strokes"),
    "diameter": SLength(
        typeIn(["hex"]),
        "Diameter of hexagons"
    ),
    "threshold": SPercent(
        typeIn(["hex"]),
        "Remove fragments smaller than threshold"
    )
}

def ppCopper(section):
    section = validateSection("copperfill", COPPERFILL_SECTION, section)

class SDimensionLayer(SLayer):
    """
    Layer for dimensions; only layers that are not used for manufacturing
    """
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.vals = [l.name.replace("_", ".") for l in Layer.allUser()]

    def validate(self, s):
        layer = super().validate(s)
        if layer not in Layer.allUser():
            raise PresetError(f"Dimensions cannot be drawn on layer '{s}', use one of {', '.join(self.vals)}")
        return layer

DIMENSIONS_SECTION = {
    "type": SChoice(
        ["none", "auto"],
        always(),
        "Draw dimensions around the panel"),
    "panel": SBool(
        typeIn(["auto"]),
        "Dimension the size of the panel"),
    "frame": SBool(
        typeIn(["auto"]),
        "Dimension the width of rails and their distance from boards"),
    "boards": SBool(
        typeIn(["auto"]),
        "Dimension the size of boards"),
    "gaps": SBool(
        typeIn(["auto"]),
        "Dimension the space between boards"),
    "tooling": SBool(
        typeIn(["auto"]),
        "Dimension the position and size of tooling holes"),
    "fiducials": SBool(
        typeIn(["auto"]),
        "Dimension the position and size of fiducials"),
    "vcuts": SBool(
        typeIn(["auto"]),
        "Dimension the position of V-cuts"),
    "reference": SChoice(
        ["nearest", "tl", "tr", "bl", "br"],
        typeIn(["auto"]),
        "Measure positions from the nearest panel edge (V-cuts as a chain) or from a panel corner"),
    "layer": SDimensionLayer(
        typeIn(["auto"]),
        "Layer to draw the dimensions on"),
    "units": SChoice(
        ["mm", "inch", "mils"],
        typeIn(["auto"]),
        "Units of the dimensions"),
    "textsize": SLength(
        typeIn(["auto"]),
        "Size of the text; it also determines spacing of the dimensions")
}

def ppDimensions(section):
    section = validateSection("dimensions", DIMENSIONS_SECTION, section)

POST_SECTION = {
    "type": SChoice(
        ["auto"],
        never(),
        "Postprocessing type"),
    "copperfill": SBool(
        always(),
        "DEPRECATED, use section copperfill instead. Fill unused areas of the panel with copper"),
    "millradius": SLength(
        always(),
        "Simulate milling operation"),
    "millradiusouter": SLength(
        always(),
        "Simulate milling operation only on the outer perimeter of boards"),
    "reconstructarcs": SBool(
        always(),
        "Try to reconstruct arcs"),
    "refillzones": SBool(
        always(),
        "Refill all zones in the panel"),
    "script": SStr(
        always(),
        "Specify path to a custom postprocessing script"),
    "scriptarg": SStr(
        always(),
        "String argument for the postprocessing script"),
    "origin": SChoice(
        ANCHORS + [""],
        always(),
        "Place auxiliary origin"),
    "dimensions": SBool(
        always(),
        "DEPRECATED, use section dimensions instead. Add dimensions of the panel size"
    ),
    "edgewidth": SLength(
        always(),
        "Specify line width for the Edge.Cuts of the panel"
    )
}

def ppPost(section):
    section = validateSection("post", POST_SECTION, section)

PAGE_SECTION = {
    "type": SChoice(
        PAPERS,
        always(),
        "Size of paper"),
    "anchor": SChoice(
        ANCHORS,
        always(),
        "Anchor for positioning the panel on the page"),
    "posx": SLengthOrPercent(
        always(),
        "X position of the panel. Length or percents of page width."),
    "posy": SLengthOrPercent(
        always(),
        "Y position of the panel. Length or percents of page height."),
    "width": SLength(
        typeIn(["user"]),
        "Width of custom paper"),
    "height": SLength(
        typeIn(["user"]),
        "Height of custom paper"),
}

def ppPage(section):
    section = validateSection("page", PAGE_SECTION, section)

DEBUG_SECTION = {
    "type": SChoice(
        ["none"],
        never(),
        ""),
    "drawPartitionLines": SBool(
        always(),
        "Draw parition lines"),
    "drawBackboneLines": SBool(
        always(),
        "Draw backbone lines"),
    "drawboxes": SBool(
        always(),
        "Draw board bounding boxes"),
    "trace": SBool(
        always(),
        "Print stacktrace"),
    "drawtabfail": SBool(
        always(),
        "Visualize tab building failures"
    ),
    "deterministic": SBool(
        always(),
        "Make KiCAD IDs deterministic"),
    "drawTabFillet": SBool(
        always(),
        "Draw forward tabs, reverse tabs, and raw frame geometry for fillet debugging")
}

def ppDebug(section):
    section = validateSection("debug", DEBUG_SECTION, section)

availableSections = {
    "Layout": LAYOUT_SECTION,
    "Source": SOURCE_SECTION,
    "Tabs": TABS_SECTION,
    "Cuts": CUTS_SECTION,
    "Framing": FRAMING_SECTION,
    "Tooling": TOOLING_SECTION,
    "Fiducials": FIDUCIALS_SECTION,
    "Text": TEXT_SECTION,
    "Text2": TEXT_SECTION,
    "Text3": TEXT_SECTION,
    "Text4": TEXT_SECTION,
    "Copperfill": COPPERFILL_SECTION,
    "Dimensions": DIMENSIONS_SECTION,
    "Page": PAGE_SECTION,
    "Post": POST_SECTION,
    "Debug": DEBUG_SECTION,
}
