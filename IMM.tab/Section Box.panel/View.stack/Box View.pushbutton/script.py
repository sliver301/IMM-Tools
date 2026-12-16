# -*- coding: utf-8 -*-
"""Section box the current view - the same as right-clicking the ViewCube >
Orient to View > picking this view, but run from inside the view.

Which view is boxed:
  1. a viewport selected on a sheet, or a view selected in the Project
     Browser (this is also what the right-click menu item uses),
  2. else, in a plan, ceiling plan, section, elevation or detail view:
     that view,
  3. else, in a 3D view: pick one from a list (like the ViewCube menu).

The box:
  - plans:          crop region, from the view depth up to the cut plane
  - ceiling plans:  crop region, from the cut plane up to the view depth
  - sections / elevations: crop region and far clip depth
  With the crop region off, the box takes what the view shows instead.

The result goes in the 3D view you are in, or the default 3D view.
Shift+click: also prints where every number came from."""
__title__ = 'Box View'
__author__ = 'IMM'

from Autodesk.Revit.DB import View, Viewport

from pyrevit import forms, revit, script

import imm_sectionbox as sb

doc = __revit__.ActiveUIDocument.Document
uidoc = __revit__.ActiveUIDocument

try:
    _shift = __shiftclick__  # noqa: F821 (set by pyRevit)
except NameError:
    _shift = False

_TYPE_LABELS = {
    'FloorPlan': 'Floor Plan',
    'CeilingPlan': 'Ceiling Plan',
    'EngineeringPlan': 'Structural Plan',
    'AreaPlan': 'Area Plan',
    'Section': 'Section',
    'Elevation': 'Elevation',
    'Detail': 'Detail View',
}


def view_label(v):
    return '{}: {}'.format(_TYPE_LABELS.get(str(v.ViewType), str(v.ViewType)), v.Name)


def selected_source_view():
    """The view of a viewport selected on a sheet, or a plan / section /
    elevation selected in the Project Browser. None when neither."""
    for eid in uidoc.Selection.GetElementIds():
        el = doc.GetElement(eid)
        if isinstance(el, Viewport):
            el = doc.GetElement(el.ViewId)
        if isinstance(el, View) and sb.is_orientable_view(el):
            return el
    return None


active = uidoc.ActiveView
target_3d = sb.active_3d_view(uidoc)    # set when we start in a 3D view

# ---- 1. Which view to box ----------------------------------------------
source = selected_source_view()
if source is None:
    if target_3d is not None:
        # In 3D: pick the view from a list, like ViewCube > Orient to View
        views = sb.orientable_views(doc)
        if not views:
            forms.alert('There are no plans, sections or elevations in this project.',
                        exitscript=True)
        by_label = dict((view_label(v), v) for v in views)
        choice = forms.SelectFromList.show(sorted(by_label.keys()),
                                           title='Box View - orient this 3D view to',
                                           button_name='Box View',
                                           multiselect=False)
        if not choice:
            script.exit()   # cancelled
        source = by_label[choice]
    elif sb.is_orientable_view(active):
        source = active
    else:
        forms.alert('Open a plan, ceiling plan, section, elevation or detail view '
                    '(or select its viewport on a sheet), then click Box View.\n\n'
                    'In a 3D view, Box View lets you pick the view from a list.',
                    exitscript=True)

# ---- 2. Box and camera from that view (read-only) ------------------------
report = [] if _shift else None
box, camera, reason = sb.box_for_view(source, report)
if box is None:
    forms.alert(reason, exitscript=True)
forward, up = camera

# ---- 3. Apply to the 3D view (modifies the model: one undoable step) -----
view = target_3d
switch_view = view is None
try:
    with revit.Transaction('IMM Box View'):
        if view is None:
            view = sb.find_or_create_default_3d(doc)
            if view is None:
                forms.alert('No 3D view type found in this project.', exitscript=True)
        if view.IsLocked:
            forms.alert('The 3D view "{}" is locked, so it cannot be turned.\n'
                        'Unlock it and try again.'.format(view.Name), exitscript=True)
        view.IsSectionBoxActive = True
        view.SetSectionBox(box)
        view.SetOrientation(sb.orientation_for_box(box, forward, up))
except Exception as ex:
    forms.alert('Could not box the view.\n\n{}'.format(ex), exitscript=True)

if switch_view:
    uidoc.ActiveView = view

# Fill the screen with the new box (and its History snapshot)
zoomed = sb.zoom_to_box(uidoc, view, box)

if report is not None:
    report.append('3D view: "{}"{}'.format(view.Name, ' (opened)' if switch_view else ''))
    report.append('Zoom to box: {}'.format('done' if zoomed else 'not possible'))
    print('Box View report')
    for line in report:
        print('  ' + line)
