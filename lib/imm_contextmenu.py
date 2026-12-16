# -*- coding: utf-8 -*-
"""IMM right-click menu items (Revit 2025 and newer; does nothing on 2024).

"IMM Box View" appears when you right-click
  - a viewport on a sheet, or
  - a plan / section / elevation in the Project Browser,
and runs the Section Box > Box View button on it.

How it works: Revit's context menu API (2025+) needs a compiled command
class. pyRevit already compiles one for every ribbon button, so the menu
item points at the Box View button's class (looked up on the ribbon at each
right-click, so it survives a pyRevit reload).

Revit allows the menu to be registered once per session. The registered
object only calls the latest 'build' function stored in the AppDomain, so a
pyRevit reload swaps in the new code without registering again."""
from System import Action, AppDomain

from Autodesk.Revit.DB import View, Viewport

REGISTERED_KEY = 'IMM_CTXMENU_REGISTERED'
BUILD_KEY = 'IMM_CTXMENU_BUILD'

TAB_NAME = 'IMM'
BOX_VIEW_TEXT = 'boxview'          # the button's text, letters only
BOX_VIEW_LABEL = 'IMM Box View'

_ORIENTABLE = ('FloorPlan', 'CeilingPlan', 'EngineeringPlan', 'AreaPlan',
               'Section', 'Elevation', 'Detail')


def _letters(text):
    return ''.join(c for c in (text or '').lower() if c.isalnum())


def _find_button(uiapp, text_key):
    """(class name, assembly path) of an IMM ribbon button, or None."""
    try:
        panels = uiapp.GetRibbonPanels(TAB_NAME)
    except Exception:
        return None
    for panel in panels:
        try:
            items = panel.GetItems()
        except Exception:
            continue
        for item in items:
            # stacked buttons are listed one by one; pulldown children are not
            candidates = [item]
            try:
                candidates.extend(item.GetItems())
            except Exception:
                pass
            for it in candidates:
                try:
                    if _letters(it.ItemText) != text_key:
                        continue
                    cls, asm = it.ClassName, it.AssemblyName
                    if cls and asm:
                        return cls, asm
                except Exception:
                    pass
    return None


def _box_view_applies(uidoc):
    """True when the selection is a viewport / view Box View can use."""
    doc = uidoc.Document
    ids = list(uidoc.Selection.GetElementIds())
    if len(ids) != 1:
        return False
    el = doc.GetElement(ids[0])
    if isinstance(el, Viewport):
        el = doc.GetElement(el.ViewId)
    if not isinstance(el, View):
        return False
    try:
        return (not el.IsTemplate) and str(el.ViewType) in _ORIENTABLE
    except Exception:
        return False


def _make_build(uiapp):
    from Autodesk.Revit.UI import CommandMenuItem

    def build(menu):
        try:
            uidoc = uiapp.ActiveUIDocument
            if uidoc is None or not _box_view_applies(uidoc):
                return
            found = _find_button(uiapp, BOX_VIEW_TEXT)
            if found is None:
                return
            menu.AddItem(CommandMenuItem(BOX_VIEW_LABEL, found[0], found[1]))
        except Exception:
            pass
    return build


def start(uiapp):
    """Called from startup.py. Returns a short status string."""
    if not hasattr(uiapp, 'RegisterContextMenu'):
        return 'context menu needs Revit 2025 or newer'

    # always store the newest build function (pyRevit reload)
    AppDomain.CurrentDomain.SetData(BUILD_KEY, Action[object](_make_build(uiapp)))

    if AppDomain.CurrentDomain.GetData(REGISTERED_KEY) is not None:
        return 'context menu already registered (code refreshed)'

    from Autodesk.Revit.UI import IContextMenuCreator

    class ImmContextMenu(IContextMenuCreator):
        def BuildContextMenu(self, menu):
            try:
                fn = AppDomain.CurrentDomain.GetData(BUILD_KEY)
                if fn is not None:
                    fn.Invoke(menu)
            except Exception:
                pass

    creator = ImmContextMenu()
    uiapp.RegisterContextMenu('IMM.ContextMenu', creator)
    AppDomain.CurrentDomain.SetData(REGISTERED_KEY, creator)
    return 'context menu registered'
