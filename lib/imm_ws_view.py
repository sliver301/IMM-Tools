# -*- coding: utf-8 -*-
"""IMM Worksets: showing elements in Revit views.

  * show_workset_in_3d: section box + temporary isolate of a workset's
    elements, in the active 3D view or the default 3D view.
  * show_elements: like the Show button of Revit's warnings: the active view
    if it shows the elements, else plans first (their level first), then
    sections, elevations, details and 3D; again = the next view.
All of it needs a valid Revit API context (a button, or an ExternalEvent).
"""
from System.Collections.Generic import List

from Autodesk.Revit.DB import (
    BoundingBoxXYZ, ElementId, ElementWorksetFilter, FilteredElementCollector,
    FilteredWorksetCollector, TemporaryViewMode, Transaction, View3D, ViewFamily,
    ViewFamilyType, WorksetId, WorksetKind, XYZ
)

import imm_ws_common as common
import imm_ws_core as core

OFFSET_FT = 1.0          # about 300 mm around the elements


def _default_3d(doc, me):
    """The user's default 3D view ({3D - user} or {3D}), made if missing."""
    wanted = [u'{{3D - {}}}'.format(me), u'{3D}']
    found = {}
    for v in FilteredElementCollector(doc).OfClass(View3D):
        try:
            if not v.IsTemplate and v.Name in wanted:
                found[v.Name] = v
        except Exception:
            continue
    for name in wanted:
        if name in found:
            return found[name]
    vft = None
    for t in FilteredElementCollector(doc).OfClass(ViewFamilyType):
        if t.ViewFamily == ViewFamily.ThreeDimensional:
            vft = t
            break
    if vft is None:
        raise Exception('This model has no 3D view type to make a 3D view with.')
    t = Transaction(doc, '{}: Default 3D view'.format(common.TXN_PREFIX))
    t.Start()
    try:
        view = View3D.CreateIsometric(doc, vft.Id)
        try:
            view.Name = wanted[0]
        except Exception:
            pass
        t.Commit()
    except Exception:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        raise
    return view


# categories where only some elements have a workset of their own:
# reference planes drawn inside sketches follow the sketch. These are
# checked one by one; every other locked category is left out by
# core.listable_filter.
MIXED_BICS = ('OST_CLines',)


def _mixed_filter():
    from System.Collections.Generic import List
    from Autodesk.Revit.DB import BuiltInCategory, ElementMulticategoryFilter
    bics = [getattr(BuiltInCategory, n) for n in MIXED_BICS if hasattr(BuiltInCategory, n)]
    return ElementMulticategoryFilter(List[BuiltInCategory](bics))


def locked_elements(doc, ws_id=None, flt=None):
    """{workset id: set of element ids} of the MIXED_BICS elements whose
    workset Revit locks, among the ones the lists show (flt)."""
    col = FilteredElementCollector(doc).WherePasses(_mixed_filter()) \
        .WhereElementIsNotElementType().WhereElementIsViewIndependent()
    if flt is not None:
        col = col.WherePasses(flt)
    if ws_id is not None:
        col = col.WherePasses(ElementWorksetFilter(WorksetId(int(ws_id)), False))
    out = {}
    for el in col:
        if core.partition_param(el) is None:
            out.setdefault(common.eid_int(el.WorksetId), set()).add(common.eid_int(el.Id))
    return out


def workset_element_ids(doc, ws_id, flt=None):
    """The elements of a workset a person works with: model elements whose
    workset can be changed, not sketch lines, annotations, parts of railings
    or other Revit internals. flt: a core.listable_filter(doc) to reuse."""
    flt = flt if flt is not None else core.listable_filter(doc)
    col = FilteredElementCollector(doc).WherePasses(ElementWorksetFilter(WorksetId(int(ws_id)), False)) \
        .WhereElementIsNotElementType().WhereElementIsViewIndependent()
    if flt is not None:
        col = col.WherePasses(flt)
    locked = locked_elements(doc, ws_id, flt).get(int(ws_id), set())
    return [el for el in col if common.eid_int(el.Id) not in locked] if locked else list(col)


def workset_counts(doc, flt=None):
    """{workset id: elements}, counted exactly the way workset_element_ids
    lists them."""
    flt = flt if flt is not None else core.listable_filter(doc)
    locked = locked_elements(doc, None, flt)
    counts = {}
    for ws in FilteredWorksetCollector(doc).OfKind(WorksetKind.UserWorkset):
        wid = ws.Id.IntegerValue
        col = FilteredElementCollector(doc).WherePasses(ElementWorksetFilter(ws.Id, False)) \
            .WhereElementIsNotElementType().WhereElementIsViewIndependent()
        if flt is not None:
            col = col.WherePasses(flt)
        counts[wid] = col.GetElementCount() - len(locked.get(wid, ()))
    return counts


def _bounds(elements):
    lo = hi = None
    for el in elements:
        try:
            bb = el.get_BoundingBox(None)
        except Exception:
            bb = None
        if bb is None:
            continue
        a, b = bb.Min, bb.Max
        if lo is None:
            lo, hi = [a.X, a.Y, a.Z], [b.X, b.Y, b.Z]
        else:
            lo = [min(lo[0], a.X), min(lo[1], a.Y), min(lo[2], a.Z)]
            hi = [max(hi[0], b.X), max(hi[1], b.Y), max(hi[2], b.Z)]
    if lo is None:
        return None
    box = BoundingBoxXYZ()
    box.Min = XYZ(lo[0] - OFFSET_FT, lo[1] - OFFSET_FT, lo[2] - OFFSET_FT)
    box.Max = XYZ(hi[0] + OFFSET_FT, hi[1] + OFFSET_FT, hi[2] + OFFSET_FT)
    return box


def _zoom(uidoc, view):
    try:
        for uiview in uidoc.GetOpenUIViews():
            if uiview.ViewId == view.Id:
                uiview.ZoomToFit()
                return
    except Exception:
        pass


def show_workset_in_3d(uiapp, ws_id):
    """Returns a sentence for the user."""
    uidoc = uiapp.ActiveUIDocument
    doc = uidoc.Document
    me = common.username(doc)
    active = uidoc.ActiveView
    if isinstance(active, View3D) and not active.IsTemplate:
        view = active
    else:
        view = _default_3d(doc, me)
    elements = workset_element_ids(doc, ws_id)
    if not elements:
        return 'That workset has no elements to show.'
    box = _bounds(elements)
    ids = List[ElementId]([el.Id for el in elements])

    if uidoc.ActiveView.Id != view.Id:
        uidoc.ActiveView = view

    note = ''
    t = Transaction(doc, '{}: Show workset in 3D'.format(common.TXN_PREFIX))
    t.Start()
    try:
        if box is not None:
            try:
                view.IsSectionBoxActive = True
                view.SetSectionBox(box)
            except Exception as ex:
                note = ' The section box was not changed ({}).'.format(
                    'a view template controls it' if 'template' in str(ex).lower() else ex)
        # an isolate already on the view (an earlier workset) would only
        # isolate within what it shows, which can leave the view empty
        try:
            if view.IsTemporaryHideIsolateActive():
                view.DisableTemporaryViewMode(TemporaryViewMode.TemporaryHideIsolate)
        except Exception:
            pass
        view.IsolateElementsTemporary(ids)
        t.Commit()
    except Exception:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        raise
    _zoom(uidoc, view)
    try:
        ws_name = doc.GetWorksetTable().GetWorkset(WorksetId(int(ws_id))).Name
    except Exception:
        ws_name = 'The workset'
    n = len(elements)
    return u'{} ({:,} element{}) isolated in "{}".{} Reset Temporary Hide/Isolate brings the rest back.'.format(
        ws_name, n, '' if n == 1 else 's', view.Name, note)


# Revit's warning "Show" looks for a view in this order: plans first
VIEW_ORDER = ('FloorPlan', 'CeilingPlan', 'EngineeringPlan', 'AreaPlan', 'Section',
              'Elevation', 'Detail', 'ThreeD')
_LAST_SHOW = {'key': None, 'view': None}


def _candidate_views(doc, levels):
    """Views in the Show order: plans first (the element's level before the
    others), then sections, elevations, details and 3D views."""
    from Autodesk.Revit.DB import View
    by_kind = {}
    for v in FilteredElementCollector(doc).OfClass(View):
        try:
            if v.IsTemplate:
                continue
            kind = str(v.ViewType)
            if kind not in VIEW_ORDER:
                continue
            on_level = False
            try:
                lvl = v.GenLevel
                on_level = lvl is not None and common.eid_int(lvl.Id) in levels
            except Exception:
                pass
            by_kind.setdefault(kind, []).append((0 if on_level else 1, v.Name.lower(), v))
        except Exception:
            continue
    out = []
    for kind in VIEW_ORDER:
        out.extend(v for a, b, v in sorted(by_kind.get(kind, []), key=lambda x: (x[0], x[1])))
    return out


def _shows(doc, view, ids):
    try:
        from Autodesk.Revit.DB import ElementIdSetFilter
        return FilteredElementCollector(doc, view.Id).WherePasses(
            ElementIdSetFilter(ids)).GetElementCount() > 0
    except Exception:
        return False


def show_elements(uiapp, element_ids, select=True):
    """Like Revit's warning Show: stay in the active view if it shows them,
    else go to the first view that does, plans first. Pressing Show again
    for the same elements goes on to the next view, like Revit."""
    uidoc = uiapp.ActiveUIDocument
    doc = uidoc.Document
    ids = List[ElementId]([common.make_eid(i) if not isinstance(i, ElementId) else i
                           for i in element_ids])
    if select:
        try:
            uidoc.Selection.SetElementIds(ids)
        except Exception:
            pass
    key = tuple(sorted(common.eid_int(i) for i in ids))
    active = uidoc.ActiveView
    again = _LAST_SHOW['key'] == key and _LAST_SHOW['view'] == common.eid_int(active.Id)

    levels = set()
    for i in ids:
        el = doc.GetElement(i)
        try:
            if el is not None and common.eid_int(el.LevelId) > 0:
                levels.add(common.eid_int(el.LevelId))
        except Exception:
            pass

    target = None
    if not again and str(active.ViewType) in VIEW_ORDER and _shows(doc, active, ids):
        target = active
    else:
        views = _candidate_views(doc, levels)
        start = 0
        if again:
            ids_now = [common.eid_int(v.Id) for v in views]
            here = common.eid_int(active.Id)
            start = ids_now.index(here) + 1 if here in ids_now else 0
        # go round once, starting after the view shown last time
        for v in views[start:] + views[:start]:
            if _shows(doc, v, ids):
                target = v
                break
    if target is None:
        uidoc.ShowElements(ids)         # Revit's own choice
        _LAST_SHOW.update(key=key, view=common.eid_int(uidoc.ActiveView.Id))
        return uidoc.ActiveView.Name
    if common.eid_int(target.Id) != common.eid_int(active.Id):
        uidoc.ActiveView = target
    uidoc.ShowElements(ids)             # zooms to them in the view now active
    _LAST_SHOW.update(key=key, view=common.eid_int(target.Id))
    return target.Name
