import time
from kikit.defs import EDA_TEXT_HJUSTIFY_T, EDA_TEXT_VJUSTIFY_T
import pcbnew
from kikit.panelize_ui_impl import loadPresetChain, mergePresets
from kikit.panelize_process import panelizeInProcess
from kikit.panelize import (NonFatalErrors, collectNetNames, duplicateItem,
    remapBoardNets)
from kikit.common import PKG_BASE, findBoardBoundingBox, fromMm
from .common import initDialog, destroyDialog
import kikit.panelize_ui_sections
import wx
import json
import tempfile
import shutil
import os
from itertools import chain

PANEL_COPY_NAME = "panel-copy.kicad_pcb"
PREVIEW_NOTICE = "PREVIEW ONLY."

PLATFORMS = ["Linux/MacOS", "Windows"]

# Size of the dialog columns and the preferred and the minimal height of the
# text fields with the output. The fields shrink if the display is too small.
COLUMN_WIDTH = 500
OUTPUT_HEIGHT = 400
MIN_OUTPUT_HEIGHT = 80

def replaceExt(file, ext):
    return os.path.splitext(file)[0] + ext

def pcbnewPythonPath():
    return os.path.dirname(pcbnew.__file__)

def presetDifferential(source, target):
    result = {}
    for sectionName, section in target.items():
        if sectionName not in source:
            result[sectionName] = section
            continue
        updateKeys = {}
        sourceSection = source[sectionName]
        for key, value in section.items():
            if key not in sourceSection or str(sourceSection[key]).lower() != str(value).lower():
                updateKeys[key] = value
        if len(updateKeys) > 0:
            result[sectionName] = updateKeys
    return result


def releaseProjects(boardFiles, openedProject):
    """
    Unload projects that KiCAD loaded together with the given boards, except for
    the project of the board opened in pcbnew. No board that uses the unloaded
    projects can be touched afterwards.

    KiCAD considers the first loaded project to be the active one. If we left
    ours loaded, it would become active once the user opens another board and
    KiCAD would mix that board with our project.
    """
    manager = pcbnew.GetSettingsManager()
    for boardFile in boardFiles:
        # KiCAD identifies projects by path without resolving symlinks, but
        # KiKit also loads them under the resolved path
        for path in [os.path.abspath(boardFile), os.path.realpath(boardFile)]:
            project = manager.GetProject(replaceExt(path, ".kicad_pro"))
            if project is not None and project != openedProject:
                manager.UnloadProject(project, False)

def transplateBoard(source, target):
    """
    Replace the content of target, the board opened in pcbnew, with a copy of
    source.

    The items are added and removed in the bulk mode. Otherwise, pcbnew notifies
    its panels about every single item and, e.g., an opened Net Inspector
    recomputes all nets each time. The panels are notified once at the end.

    The board is not consistent until the function finishes, so do not process
    UI events from here.
    """
    # Use the design settings of the source. Detach the project first, as KiCAD
    # would store the settings into it. CloneFrom makes the boards share the net
    # settings which belong to the project of the source, so put ours back.
    settings = target.GetDesignSettings()
    netSettings = settings.m_NetSettings
    project = target.GetProject()
    target.ClearProject()
    settings.CloneFrom(source.GetDesignSettings())
    settings.m_NetSettings = netSettings
    # Pcbnew expects the opened board to have a project. Attach it only as a
    # reference, so it isn't linked with the design settings of the source.
    if project is not None:
        target.SetProject(project, True)

    items = chain(
        list(target.GetDrawings()),
        list(target.GetFootprints()),
        list(target.GetTracks()),
        list(target.Zones()))
    # Pcbnew keeps pointers to the original items. RemoveNative, unlike Remove,
    # never makes Python their owner, so they cannot be freed.
    for x in items:
        target.RemoveNative(x, pcbnew.REMOVE_MODE_BULK)
    # Keep the unconnected net, pcbnew relies on its existence
    for x in list(target.GetNetInfo().NetsByNetcode().values()):
        if x.GetNetCode() != 0:
            target.RemoveNative(x, pcbnew.REMOVE_MODE_BULK)

    target.SetEnabledLayers(source.GetEnabledLayers())
    target.SetProperties(source.GetProperties())
    target.SetPageSettings(source.GetPageSettings())
    target.SetTitleBlock(source.GetTitleBlock())

    def add(item):
        item.thisown = 0 # The board is the new owner
        target.AddNative(item, pcbnew.ADD_MODE_BULK_APPEND)

    # The copied items refer to the nets of the source, so give them new ones
    nets = {"": target.GetNetInfo().GetNetItem(0)}
    for name in collectNetNames(source):
        nets[name] = pcbnew.NETINFO_ITEM(target, name)
        add(nets[name])
    for x in chain(source.GetDrawings(), source.GetFootprints(),
                   source.GetTracks(), source.Zones()):
        add(duplicateItem(x))
    remapBoardNets(target, nets)

    # Assigns the net classes and makes the panels of pcbnew reload the nets
    target.SynchronizeNetsAndNetClasses(False)


def canBeReplaced(board):
    """
    Decide if the board opened in pcbnew can be replaced by a preview: it is
    either empty, or it already is a preview.
    """
    return board.IsEmpty() or any(
        isinstance(x, pcbnew.PCB_TEXT) and x.GetText().startswith(PREVIEW_NOTICE)
        for x in board.GetDrawings())

def drawTemporaryNotification(board, sourceFilename):
    try:
        bbox = findBoardBoundingBox(board)
    except Exception:
        # If the output is empty...
        bbox = pcbnew.BOX2I(pcbnew.VECTOR2I(0, 0), pcbnew.VECTOR2I(0, 0))

    lset = board.GetEnabledLayers()
    lset.AddLayer(pcbnew.Margin)
    board.SetEnabledLayers(lset)

    text = pcbnew.PCB_TEXT(board)
    text.SetLayer(pcbnew.Margin)
    text.SetText(f"{PREVIEW_NOTICE} PANEL SAVED IN {sourceFilename}")
    text.SetPosition(pcbnew.VECTOR2I(bbox.GetX() + bbox.GetWidth() // 2, bbox.GetY() + bbox.GetHeight()) + pcbnew.VECTOR2I(0, fromMm(2)))
    text.SetTextThickness(fromMm(0.4))
    text.SetTextSize(pcbnew.VECTOR2I(fromMm(3), fromMm(3)))
    text.SetVertJustify(EDA_TEXT_VJUSTIFY_T.GR_TEXT_VJUSTIFY_TOP)
    text.SetHorizJustify(EDA_TEXT_HJUSTIFY_T.GR_TEXT_HJUSTIFY_CENTER)
    board.Add(text)


class SFile():
    def __init__(self, nameFilter):
        self.nameFilter = nameFilter
        self.description = ""
        self.isGuiRelevant = lambda section: True

    def validate(self, x):
        return x

class SInputFile(SFile):
    def __init__(self, nameFilter):
        super().__init__(nameFilter)
        self.description = "Input file"
        self.isGuiRelevant = lambda section: True

class SOuputFile(SFile):
    def __init__(self, nameFilter):
        super().__init__(nameFilter)
        self.description = "Output file"
        self.isGuiRelevant = lambda section: True

class ParameterWidgetBase:
    def __init__(self, parent, name, parameter):
        self.name = name
        self.parameter = parameter
        self.label = wx.StaticText(parent,
                                   label=name,
                                   size=wx.Size(150, -1),
                                   style=wx.ALIGN_RIGHT)
        self.label.SetToolTip(parameter.description)
        self.fresh = True

    def showIfRelevant(self, preset):
        relevant = self.parameter.isGuiRelevant(preset)
        if self.fresh or self.label.IsShown() != relevant:
            self.label.Show(relevant)
            self.widget.Show(relevant)
            self.fresh = False
            return True
        return False


class TextWidget(ParameterWidgetBase):
    def __init__(self, parent, name, parameter, onChange):
        super().__init__(parent, name, parameter)
        self.widget = wx.TextCtrl(
            parent, wx.ID_ANY, wx.EmptyString, wx.DefaultPosition, wx.DefaultSize, 0)
        self.widget.Bind(wx.EVT_TEXT, onChange)

    def setValue(self, value):
        self.widget.ChangeValue(str(value))

    def getValue(self):
        return self.widget.GetValue()


class ChoiceWidget(ParameterWidgetBase):
    def __init__(self, parent, name, parameter, onChange):
        super().__init__(parent, name, parameter)
        self.widget = wx.Choice(parent, wx.ID_ANY, wx.DefaultPosition, wx.DefaultSize,
                                parameter.vals, 0)
        self.widget.SetSelection(0)
        self.widget.Bind(wx.EVT_CHOICE, onChange)

    def setValue(self, value):
        for i, option in enumerate(self.parameter.vals):
            if option.lower() == str(value).lower():
                self.widget.SetSelection(i)
                break

    def getValue(self):
        return self.parameter.vals[self.widget.GetSelection()]


class InputFileWidget(ParameterWidgetBase):
    def __init__(self, parent, name, parameter, onChange):
        super().__init__(parent, name, parameter)
        self.widget = wx.FilePickerCtrl(
            parent, wx.ID_ANY, wx.EmptyString, name,
            parameter.nameFilter, wx.DefaultPosition, wx.DefaultSize,
            wx.FLP_OPEN | wx.FLP_FILE_MUST_EXIST)
        self.widget.Bind(wx.EVT_FILEPICKER_CHANGED, onChange)

    def getValue(self):
        return self.widget.GetPath()

    def setValue(self, value):
        self.widget.SetPath(value)

class OutputFileWidget(ParameterWidgetBase):
    def __init__(self, parent, name, parameter, onChange):
        super().__init__(parent, name, parameter)
        self.widget = wx.FilePickerCtrl(
            parent, wx.ID_ANY, wx.EmptyString, name,
            parameter.nameFilter, wx.DefaultPosition, wx.DefaultSize,
            wx.FLP_SAVE | wx.FLP_OVERWRITE_PROMPT)
        self.widget.Bind(wx.EVT_FILEPICKER_CHANGED, onChange)

    def getValue(self):
        return self.widget.GetPath()

    def setValue(self, value):
        self.widget.SetPath(value)

def obtainParameterWidget(parameter):
    if isinstance(parameter, kikit.panelize_ui_sections.SChoiceBase):
        return ChoiceWidget
    if isinstance(parameter, SInputFile):
        return InputFileWidget
    if isinstance(parameter, SOuputFile):
        return OutputFileWidget
    return TextWidget


class SectionGui():
    def __init__(self, parent, name, section, onResize, onChange):
        self.name = name
        self.parent = parent
        self.container = wx.CollapsiblePane(
            parent, wx.ID_ANY, name, wx.DefaultPosition, wx.DefaultSize,
            wx.CP_DEFAULT_STYLE | wx.CP_NO_TLW_RESIZE)
        self.container.Collapse(False)

        self.container.Bind(wx.EVT_COLLAPSIBLEPANE_CHANGED, onResize)
        self.container.SetSizeHints(wx.DefaultSize, wx.DefaultSize)
        self.container.GetPane().SetSizeHints(wx.DefaultSize, wx.DefaultSize)

        self.itemGrid = wx.FlexGridSizer(0, 2, 2, 2)
        self.itemGrid.AddGrowableCol(1)
        self.itemGrid.SetFlexibleDirection(wx.BOTH)
        self.itemGrid.SetNonFlexibleGrowMode(wx.FLEX_GROWMODE_ALL)

        self.items = {
            name: obtainParameterWidget(param)(
                self.container.GetPane(), name, param, onChange)
            for name, param in section.items()
        }
        for widget in self.items.values():
            self.itemGrid.Add(widget.label, 0,  wx.ALL |
                              wx.ALIGN_CENTER_VERTICAL | wx.EXPAND | wx.RIGHT, 5)
            self.itemGrid.Add(widget.widget, 0,  wx.ALL |
                              wx.ALIGN_CENTER_VERTICAL | wx.EXPAND | wx.RIGHT, 5)

        self.container.GetPane().SetSizer(self.itemGrid)

    def populateInitialValue(self, values):
        for name, widget in self.items.items():
            if name not in values:
                continue
            widget.setValue(values[name])

    def collectPreset(self):
        return {name: widget.getValue() for name, widget in self.items.items()}

    def showOnlyRelevantFields(self):
        changed = False
        preset = self.collectPreset()
        for name, widget in self.items.items():
            if name not in preset:
                continue
            ch = widget.showIfRelevant(preset)
            changed = changed or ch
        if changed:
            # This is hacky, but it is the only reliable way to force collapsible
            # pane to correctly adjust its size
            self.container.Collapse()
            self.container.Expand()
        return changed

    def collectReleventPreset(self):
        preset = self.collectPreset()
        return {name: widget.getValue()
                for name, widget in self.items.items()
                if widget.parameter.isGuiRelevant(preset)}


class PanelizeDialog(wx.Dialog):
    def __init__(self, parent=None, board=None, preset=None):
        wx.Dialog.__init__(
            self, parent, title=f'Panelize a board  (version {kikit.__version__})',
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.Bind(wx.EVT_CLOSE, self.OnClose, id=self.GetId())

        self.board = board
        self.progressDlg = None
        self.lastPulse = time.time()

        topMostBoxSizer = wx.BoxSizer(wx.VERTICAL)

        middleSizer = wx.BoxSizer(wx.HORIZONTAL)

        self.scrollWindow = wx.ScrolledWindow(
            self, wx.ID_ANY, wx.DefaultPosition, wx.DefaultSize, wx.VSCROLL)
        self.scrollWindow.SetMinSize(wx.Size(COLUMN_WIDTH, 2 * MIN_OUTPUT_HEIGHT))
        self.scrollWindow.SetScrollRate(5, 5)
        self._buildSections(self.scrollWindow)
        middleSizer.Add(self.scrollWindow, 0, wx.EXPAND | wx.ALL, 5)

        self._buildOutputSections(middleSizer)

        topMostBoxSizer.Add(middleSizer, 1, wx.EXPAND | wx.ALL, 5)
        self._buildBottomButtons(topMostBoxSizer)

        self.SetSizer(topMostBoxSizer)
        self.populateInitialValue(preset)
        self.buildOutputSections()
        self.showOnlyRelevantFields()
        self.OnResize()
        self._setInitialSize()

        if os.name != "nt":
            self.SetBackgroundColour( wx.SystemSettings.GetColour(wx.SYS_COLOUR_BACKGROUND))


    def _buildOutputSections(self, sizer):
        internalSizer = wx.BoxSizer(wx.VERTICAL)

        cliLabel = wx.StaticText(self, label="KiKit CLI command:",
                                 size=wx.DefaultSize, style=wx.ALIGN_LEFT)
        internalSizer.Add(cliLabel, 0, wx.EXPAND | wx.ALL, 2)

        self.platformSelector = wx.Choice(self, wx.ID_ANY, wx.DefaultPosition,
            wx.DefaultSize, PLATFORMS, 0)
        if os.name == "nt":
            self.platformSelector.SetSelection(PLATFORMS.index("Windows"))
        else:
            self.platformSelector.SetSelection(0) # Choose posix by default
        self.platformSelector.Bind(wx.EVT_CHOICE, lambda evt: self.buildOutputSections())
        internalSizer.Add(self.platformSelector, 0, wx.EXPAND | wx.ALL, 2 )

        self.kikitCmdWidget = wx.TextCtrl(
            self, wx.ID_ANY, "KiKit Command", wx.DefaultPosition, wx.DefaultSize,
            wx.TE_MULTILINE | wx.TE_READONLY)
        self.kikitCmdWidget.SetMinSize(wx.Size(COLUMN_WIDTH, MIN_OUTPUT_HEIGHT))
        cmdFont = self.kikitCmdWidget.GetFont()
        cmdFont.SetFamily(wx.FONTFAMILY_TELETYPE)
        self.kikitCmdWidget.SetFont(cmdFont)
        internalSizer.Add(self.kikitCmdWidget, 1, wx.EXPAND | wx.ALL, 2)

        jsonLabel = wx.StaticText(self, label="KiKit JSON preset (contains only changed keys):",
                                  size=wx.DefaultSize, style=wx.ALIGN_LEFT)
        internalSizer.Add(jsonLabel, 0, wx.EXPAND | wx.ALL, 2)

        self.kikitJsonWidget = wx.TextCtrl(
            self, wx.ID_ANY, "KiKit JSON", wx.DefaultPosition, wx.DefaultSize,
            wx.TE_MULTILINE | wx.TE_READONLY)
        self.kikitJsonWidget.SetMinSize(wx.Size(COLUMN_WIDTH, MIN_OUTPUT_HEIGHT))
        cmdFont = self.kikitJsonWidget.GetFont()
        cmdFont.SetFamily(wx.FONTFAMILY_TELETYPE)
        self.kikitJsonWidget.SetFont(cmdFont)
        internalSizer.Add(self.kikitJsonWidget, 1, wx.EXPAND | wx.ALL, 2)

        ieButtonsSizer = wx.BoxSizer(wx.HORIZONTAL)
        ieButtonsSizer.Add((0, 0), 1, wx.EXPAND, 5)

        self.importButton = wx.Button(self, wx.ID_ANY, u"Import JSON configuration",
            wx.DefaultPosition, wx.DefaultSize, 0)
        try:
            self.importButton.SetBitmap(wx.BitmapBundle(wx.ArtProvider.GetBitmap(wx.ART_FILE_OPEN)))
        except:
            self.importButton.SetBitmap(wx.ArtProvider.GetBitmap(wx.ART_FILE_OPEN))
        ieButtonsSizer.Add(self.importButton, 0, wx.ALL, 5)
        self.importButton.Bind(wx.EVT_BUTTON, self.onImport)

        self.exportButton = wx.Button(self, wx.ID_ANY, u"Export JSON configuration",
            wx.DefaultPosition, wx.DefaultSize, 0)
        try:
            self.exportButton.SetBitmap(wx.BitmapBundle(wx.ArtProvider.GetBitmap(wx.ART_FILE_SAVE)))
        except:
            self.exportButton.SetBitmap(wx.ArtProvider.GetBitmap(wx.ART_FILE_SAVE))
        ieButtonsSizer.Add(self.exportButton, 0, wx.ALL, 5)
        self.exportButton.Bind(wx.EVT_BUTTON, self.onExport)

        internalSizer.Add(ieButtonsSizer, 0, wx.EXPAND, 5)

        sizer.Add(internalSizer, 1, wx.EXPAND | wx.ALL, 2)

    def _buildSections(self, parentWindow):
        sectionsSizer = wx.BoxSizer(wx.VERTICAL)

        sections = {
            "Input": {
                "Input file": SInputFile("*.kicad_pcb")
            },
            "Output": {
                "Output file": SOuputFile("*.kicad_pcb")
            }
        }
        sections.update(kikit.panelize_ui_sections.availableSections)

        self.sections = {
            name: SectionGui(parentWindow, name, section,
                             lambda evt: self.OnResize(), lambda evt: self.OnChange())
            for name, section in sections.items()
        }
        for section in self.sections.values():
            sectionsSizer.Add(section.container, 0, wx.ALL | wx.EXPAND, 5)

        parentWindow.SetSizer(sectionsSizer)

    def _buildBottomButtons(self, parentSizer):
        button_box = wx.BoxSizer(wx.HORIZONTAL)
        closeButton = wx.Button(self, label='Close')
        self.Bind(wx.EVT_BUTTON, self.OnClose, id=closeButton.GetId())
        button_box.Add(closeButton, 1, wx.RIGHT, 10)
        self.okButton = wx.Button(self, label='Panelize')
        self.Bind(wx.EVT_BUTTON, self.OnPanelize, id=self.okButton.GetId())
        button_box.Add(self.okButton, 1)

        parentSizer.Add(button_box, 0, wx.ALIGN_RIGHT |
                        wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

    def OnResize(self):
        # Only the content of the scrolled area changes, the dialog keeps its size
        self.scrollWindow.FitInside()
        self.GetSizer().Layout()

    def _setInitialSize(self):
        # The user invoked the plugin on the display with the mouse cursor
        display = wx.Display.GetFromPoint(wx.GetMousePosition())
        rect = self._fitToDisplay(display)
        if wx.Platform == "__WXGTK__":
            # GTK loses the position when it shows the dialog and it doesn't
            # know the size of the decorations before that. The activation
            # comes too early or not at all in some environments, so watch both.
            self.Bind(wx.EVT_SIZE, self.OnDecorationsKnown)
            self.Bind(wx.EVT_ACTIVATE, self.OnFirstActivate)
        else:
            self.SetPosition(rect.GetPosition())

    def _fitToDisplay(self, display):
        """
        Set the preferred size of the dialog, but do not exceed the usable area
        (i.e., without taskbars) of the display. Return the dialog rectangle
        centered on the display.
        """
        area = wx.Display(max(display, 0)).GetClientArea()
        decorations = self.GetSize() - self.GetClientSize()
        minSize = self.GetSizer().GetMinSize() + decorations
        size = minSize + wx.Size(0, 2 * (OUTPUT_HEIGHT - MIN_OUTPUT_HEIGHT))

        size.DecTo(area.GetSize())
        minSize.DecTo(size)
        self.SetMinSize(minSize)
        self.SetSize(size)
        return wx.Rect(size).CenterIn(area)

    def OnFirstActivate(self, event):
        event.Skip()
        self.Unbind(wx.EVT_ACTIVATE)
        wx.CallAfter(self._adjustToActualDisplay)

    def OnDecorationsKnown(self, event):
        event.Skip()
        if self.GetSize() != self.GetClientSize():
            self.Unbind(wx.EVT_SIZE)
            wx.CallAfter(self._adjustToActualDisplay)

    def _adjustToActualDisplay(self):
        rect = self._fitToDisplay(wx.Display.GetFromWindow(self))
        self.SetPosition(rect.GetPosition())

    def OnClose(self, event):
        self.EndModal(0)

    def _updatePanelizationProgress(self, message, force=False):
        self.phase = message
        now = time.time()

        if now - self.lastPulse > 1 / 50 or force:
            if self.progressDlg is not None:
                self.progressDlg.Pulse(newmsg=f"Running KiKit: {self.phase}")
            if force:
                self.progressDlg.Refresh()
            wx.GetApp().Yield()
            # Measure the pause from here; the update itself can take longer
            # than the pause and we would do nothing but update.
            self.lastPulse = time.time()

    def _loadPanel(self, tempdir, panelFile):
        # KiCAD 6 does something strange here, so we will load an empty
        # file if we read it directly, but we can always make a copy and
        # read that.
        copyPanelName = os.path.join(tempdir, PANEL_COPY_NAME)
        shutil.copy(panelFile, copyPanelName)
        try:
            shutil.copy(replaceExt(panelFile, ".kicad_pro"), replaceExt(copyPanelName, ".kicad_pro"))
            shutil.copy(replaceExt(panelFile, ".kicad_prl"), replaceExt(copyPanelName, ".kicad_prl"))
        except FileNotFoundError:
            # We don't care if we didn't manage to copy the files
            pass
        return pcbnew.LoadBoard(copyPanelName)

    def OnPanelize(self, event):
        with tempfile.TemporaryDirectory(prefix="kikit") as dirname:
            loadedBoards = []
            panel = None
            try:
                self.progressDlg = wx.ProgressDialog(
                    "Running kikit", f"Running KiKit:",
                    parent=self)
                self._updatePanelizationProgress("Starting up")
                self.progressDlg.Show()

                args = self.kikitArgs()
                input = self.sections["Input"].items["Input file"].getValue()
                if len(input) == 0:
                    dlg = wx.MessageDialog(
                        None, f"No input file specified", "Error", wx.OK)
                    dlg.ShowModal()
                    dlg.Destroy()
                    return
                panelFile = self.sections["Output"].items["Output file"].getValue()
                if len(panelFile) == 0:
                    dlg = wx.MessageDialog(
                        None, f"No output file specified", "Error", wx.OK)
                    dlg.ShowModal()
                    dlg.Destroy()
                    return
                if os.path.realpath(input) == os.path.realpath(pcbnew.GetBoard().GetFileName()):
                    dlg = wx.MessageDialog(
                        None,
                        f"The file {input} is the same as currently opened board. Cannot continue.\n\n" + \
                         "Please, run the panelization tool when no board is opened in pcbnew.",
                        "Error", wx.OK)
                    dlg.ShowModal()
                    dlg.Destroy()
                    return
                if os.path.realpath(panelFile) == os.path.realpath(pcbnew.GetBoard().GetFileName()):
                    # The panel is written in two passes and reloaded in between,
                    # while the items of the opened board are replaced by the
                    # result afterwards. Doing that to the very file that pcbnew
                    # currently has open crashes pcbnew and truncates the panel.
                    dlg = wx.MessageDialog(
                        None,
                        f"The output file {panelFile} is the same as currently opened board. Cannot continue.\n\n" + \
                         "Please, run the panelization tool when no board is opened in pcbnew.",
                        "Error", wx.OK)
                    dlg.ShowModal()
                    dlg.Destroy()
                    return

                # Only the preview of the finished panel is loaded into pcbnew
                panelizeInProcess(input, panelFile, args, dirname,
                    onWait=lambda: self._updatePanelizationProgress("Panelization"))

                self._updatePanelizationProgress("Rendering the new board in UI", force=True)
                loadedBoards = [os.path.join(dirname, PANEL_COPY_NAME)]
                panel = self._loadPanel(dirname, panelFile)
                transplateBoard(panel, self.board)
                drawTemporaryNotification(self.board, panelFile)
                self._updatePanelizationProgress("Pcbnew will now refresh panel, the UI might freeze", force=True)
                pcbnew.Refresh()
                self._updatePanelizationProgress("Done", force=True)
            except Exception as e:
                dlg = wx.MessageDialog(
                    None, f"Cannot perform:\n\n{e}", "Error", wx.OK)
                dlg.ShowModal()
                dlg.Destroy()
            finally:
                self.progressDlg.Hide()
                self.progressDlg.Destroy()
                self.progressDlg = None
                panel = None
                releaseProjects(loadedBoards, self.board.GetProject())

    def populateInitialValue(self, initialPreset=None):
        preset = loadPresetChain([":default"])
        if initialPreset is not None:
            mergePresets(preset, initialPreset)
        for name, section in self.sections.items():
            if name.lower() not in preset:
                continue
            section.populateInitialValue(preset[name.lower()])
        self.buildOutputSections()

    def showOnlyRelevantFields(self):
        changed = False
        for section in self.sections.values():
            sectionChanged = section.showOnlyRelevantFields()
            changed = changed or sectionChanged
        return changed

    def collectPreset(self, includeInput=False):
        preset = loadPresetChain([":default"])
        if includeInput:
            preset["input"] = {}
        for name, section in self.sections.items():
            if name.lower() not in preset:
                continue
            preset[name.lower()].update(section.collectPreset())
        return preset

    def collectReleventPreset(self):
        preset = {}
        for name, section in self.sections.items():
            preset[name.lower()] = section.collectReleventPreset()
        del preset["input"]
        del preset["output"]
        return preset

    def OnChange(self):
        if self.showOnlyRelevantFields():
            self.OnResize()
        self.buildOutputSections()

    def buildOutputSections(self):
        defaultPreset = loadPresetChain([":default"])
        preset = self.collectReleventPreset()
        presetUpdates = presetDifferential(defaultPreset, preset)

        self.kikitJsonWidget.ChangeValue(json.dumps(presetUpdates, indent=4))

        command = self._buildUnixCommand(presetUpdates) \
                    if self.platformSelector.GetSelection() == 0 \
                    else self._buildWindowsCommand(presetUpdates)
        self.kikitCmdWidget.ChangeValue(command)

    def _buildUnixCommand(self, presetUpdates):
        kikitCommand = "kikit panelize \\\n"
        for section, values in presetUpdates.items():
            if len(values) == 0:
                continue
            attrs = "; ".join(
                [f"{key}: {value}" for key, value in values.items()])
            kikitCommand += f"    --{section} '{attrs}' \\\n"

        inputFilename = self.sections["Input"].items["Input file"].getValue()
        if len(inputFilename) == 0:
            inputFilename = "<missingInput>"

        outputFilename = self.sections["Output"].items["Output file"].getValue()
        if len(outputFilename) == 0:
            outputFilename = "<missingOutput>"

        kikitCommand += f"    '{inputFilename}' '{outputFilename}'"

        return kikitCommand

    def _buildWindowsCommand(self, presetUpdates):
        kikitCommand = "kikit panelize^\n"
        for section, values in presetUpdates.items():
            if len(values) == 0:
                continue
            attrs = "; ".join(
                [f"{key}: {value}" for key, value in values.items()])
            kikitCommand += f"    --{section} \"{attrs}\" ^\n"

        inputFilename = self.sections["Input"].items["Input file"].getValue()
        if len(inputFilename) == 0:
            inputFilename = "<missingInput>"

        outputFilename = self.sections["Output"].items["Output file"].getValue()
        if len(outputFilename) == 0:
            outputFilename = "<missingOutput>"

        kikitCommand += f"    \"{inputFilename}\" \"{outputFilename}\""
        return kikitCommand


    def kikitArgs(self):
        defaultPreset = loadPresetChain([":default"])
        preset = self.collectReleventPreset()
        presetUpdates = presetDifferential(defaultPreset, preset)

        args = {}
        for section, values in presetUpdates.items():
            if len(values) == 0:
                continue
            args[section] = values
        return args

    def onExport(self, evt):
        with wx.FileDialog(self, "Export configuration", wildcard="KiKit configurations (*.json)|*.json",
                style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as fileDialog:

            if fileDialog.ShowModal() == wx.ID_CANCEL:
                return

            pathname = fileDialog.GetPath()
            try:
                defaultPreset = loadPresetChain([":default"])
                preset = self.collectReleventPreset()
                presetUpdates = presetDifferential(defaultPreset, preset)
                with open(pathname, "w", encoding="utf-8") as file:
                    json.dump(presetUpdates, file, indent=4)
                wx.MessageBox(f"Configuration exported to {pathname}", "Success",
                    style=wx.OK | wx.ICON_INFORMATION, parent=self)
            except IOError as e:
                wx.MessageBox(f"Cannot export to file {pathname}: {e}", "Error",
                    style=wx.OK | wx.ICON_ERROR, parent=self)

    def onImport(self, evt):
        with wx.FileDialog(self, "Open KiKit configuration", wildcard="KiKit configurations (*.json)|*.json",
                       style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as fileDialog:

            if fileDialog.ShowModal() == wx.ID_CANCEL:
                return
            pathname = fileDialog.GetPath()
            try:
                with open(pathname, "r", encoding="utf-8") as file:
                    preset = json.load(file)
                    self.populateInitialValue(preset)
                    self.OnChange()
            except Exception as e:
                wx.MessageBox(f"Cannot load configuration: {e}", "Error",
                    style=wx.OK | wx.ICON_ERROR, parent=self)


class PanelizePlugin(pcbnew.ActionPlugin):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.preset = {}

    def defaults(self):
        self.name = "KiKit: Panelize PCB"
        self.category = "KiKit"
        self.description = "Create a panel"
        self.icon_file_name = os.path.join(PKG_BASE, "resources", "graphics", "panelizeIcon_24x24.png")
        self.show_toolbar_button = True

    def Run(self):
        try:
            dialog = None
            if not canBeReplaced(pcbnew.GetBoard()):
                dlg = wx.MessageDialog(
                    None,
                    "The currently opened board is not empty. Cannot continue, " + \
                    "as the board would be replaced by a preview of the panel.\n\n" + \
                    "Please, run the panelization tool from a stand-alone pcbnew " + \
                    "instance with no board opened.",
                    "Error", wx.OK | wx.ICON_ERROR)
                dlg.ShowModal()
                dlg.Destroy()
                return
            dialog = initDialog(lambda: PanelizeDialog(None, pcbnew.GetBoard(), self.preset))
            dialog.ShowModal()
            self.preset = dialog.collectPreset(includeInput=True)
        except Exception as e:
            dlg = wx.MessageDialog(
                None, f"Cannot perform: {e}", "Error", wx.OK)
            dlg.ShowModal()
            dlg.Destroy()
        finally:
            destroyDialog(dialog)


plugin = PanelizePlugin

if __name__ == "__main__":
    # Run test dialog
    import json
    app = wx.App()

    dialog = PanelizeDialog()
    dialog.ShowModal()
    print(json.dumps(dialog.collectPreset(True), indent=4))


