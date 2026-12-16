# -*- coding: utf-8 -*-
"""Create a section box.

With a selection (any view), the box wraps the selection, links included:
- a selected plan, section, elevation or detail view (in the Project
  Browser, or its line / marker in a plan) gets a box that represents it
  - the same box Box View makes, but the 3D view is not turned,
- a selected level is boxed on its extents, up to the level above
  (3 m when that level is closer than 1.5 m, or there is none),
- a selected link is boxed in full,
- an element picked inside a link (Tab) is boxed on its own,
- host and linked elements selected together share one box.

With nothing selected:
- in a plan, drag a rectangle: the box covers it from the plan level
  (minus the creation offset) up to the plan's cut plane,
- in other views, click elements (host or inside links), then Finish.

Parallel mode turns the box to follow the selected element,
native mode keeps it aligned to the project axes (see Settings)."""
__title__ = 'Create'
__author__ = 'IMM'

from Autodesk.Revit.UI.Selection import PickBoxStyle
from Autodesk.Revit.Exceptions import OperationCanceledException

from pyrevit import forms, revit, script

import imm_sectionbox as sb

doc = __revit__.ActiveUIDocument.Document
uidoc = __revit__.ActiveUIDocument
settings = sb.load_settings()
offset = settings['creation_offset']

# Shift+click: print a report of what Revit says is selected (read-only),
# then carry on as normal
try:
    _shift = __shiftclick__  # noqa: F821 (set by pyRevit)
except NameError:
    _shift = False
if _shift:
    for _line in sb.diagnose_selection(uidoc, settings['mode'], offset):
        print(_line)

# Host elements, elements inside links and whole links, in host coordinates
targets, unloaded = sb.selection_targets(uidoc)
start_view = uidoc.ActiveView

levels, targets = sb.split_level_targets(targets)
source_views, targets = sb.split_view_targets(doc, targets)

if source_views and not levels and not targets:
    # A view (or several: the first is used) is selected: box what it shows
    box, _camera, reason = sb.box_for_view(source_views[0])
    if box is None:
        forms.alert(reason, exitscript=True)

elif levels and not targets:
    box = None      # built below, once the 3D view is known

elif targets:
    box = sb.box_for_elements(targets, settings['mode'], offset)

elif sb.is_plan_view(start_view):
    # Plan with nothing selected: drag a rectangle
    try:
        picked = uidoc.Selection.PickBox(
            PickBoxStyle.Enclosing, 'Drag a rectangle for the section box')
    except OperationCanceledException:
        script.exit()
    box, reason = sb.box_for_plan_rect(start_view, picked.Min, picked.Max, offset)
    if box is None:
        forms.alert(reason, exitscript=True)

else:
    # 3D / other views with nothing selected: click host or linked elements
    targets, more = sb.pick_targets(uidoc)
    unloaded.extend(more)
    if not targets:
        if unloaded:
            forms.alert('The selected link is not loaded:\n\n{}'.format('\n'.join(unloaded)),
                        exitscript=True)
        script.exit()   # cancelled
    levels, targets = sb.split_level_targets(targets)
    if levels and not targets:
        box = None
    else:
        box = sb.box_for_elements(targets, settings['mode'], offset)

if box is None and not levels:
    forms.alert('The selected elements have no geometry to box.', exitscript=True)

view = sb.active_3d_view(uidoc)
switch_view = view is None

try:
    with revit.Transaction('IMM Create Section Box'):
        if view is None:
            view = sb.find_or_create_default_3d(doc)
            if view is None:
                forms.alert('No 3D view type found in this project.', exitscript=True)
        if box is None:
            box, reason = sb.box_for_levels(levels, view, offset)
            if box is None:
                forms.alert(reason, exitscript=True)
        view.IsSectionBoxActive = True
        view.SetSectionBox(box)
except Exception as ex:
    forms.alert('Could not create the section box.\n\n{}'.format(ex), exitscript=True)

if switch_view:
    uidoc.ActiveView = view

# Focus on the new box, so it fills the view (and its History snapshot)
sb.zoom_to_box(uidoc, view, box)
