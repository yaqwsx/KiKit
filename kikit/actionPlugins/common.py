"""
Rules for action plugins

The plugins run inside pcbnew and share its board, projects and global state. A
mistake crashes pcbnew, often much later in an unrelated place. Therefore:

- Never keep a reference to the opened board after control returns to pcbnew
  (e.g., in a modeless dialog). The user can open another one, call
  pcbnew.GetBoard() again.
- Never free items or nets of the opened board (Delete, DeleteAll...). Pcbnew
  holds pointers to them for undo. Only remove them.
- The opened board has to have its own project attached when the plugin
  finishes. Do not link the project with settings of another board, pcbnew would
  save them.
- Never load a project as active, KiCAD would unload the one of the opened board.
  Unload all projects that were loaded by the plugin (pcbnew.LoadBoard loads them
  too), but detach them from the opened board first.
- Use pcbnew only from the main thread.
- Run lengthy operations in a separate process, see kikit.panelize_process. Its
  crash doesn't affect pcbnew and it cannot change the state of pcbnew.
"""

import wx
import threading

app = None

def initDialog(initFn):
    global app
    try:
        return initFn()
    except Exception:
        try:
            # Some Linux distributions ship incompatible wxPhoenix version.
            # So we start a custom wxApp loop
            app = wx.App()
            app.InitLocale()
            t = threading.Thread(target=app.MainLoop)
            t.daemon = True
            t.start()
            return initFn()
        except Exception as e:
            raise e from None

def destroyDialog(dialog):
    if dialog is not None:
        dialog.Destroy()
