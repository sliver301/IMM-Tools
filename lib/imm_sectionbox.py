# -*- coding: utf-8 -*-
"""Shared section box logic and settings for the IMM Section Box tools."""
import json

from Autodesk.Revit.DB import (
    BoundingBoxXYZ, BuiltInCategory, CategoryType, Curve, ElementId,
    FamilyInstance, FilteredElementCollector, GeometryInstance, Grid,
    LabelUtils, Level, LocationCurve, LocationPoint, Mesh, Options,
    PlanViewPlane, Point, RevitLinkInstance, Solid, Transform, UnitUtils,
    View3D, ViewDetailLevel, ViewFamily, ViewFamilyType, ViewPlan, XYZ
)

CONFIG_SECTION = 'IMMSectionBox'

MODE_PARALLEL = 'parallel'
MODE_NATIVE = 'native'

# Internal units are feet
DEFAULT_CREATION_OFFSET = 300.0 / 304.8
DEFAULT_RESIZE_STEP = 500.0 / 304.8
DEFAULT_MODE = MODE_PARALLEL

# Smallest box edge Shrink will leave behind (about 30 mm)
MIN_BOX_SIZE = 0.1

MAX_SAVED_BOXES = 50


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------
# pyrevit.script is imported only when a setting is read or written: it is
# slow to load, and the History window doesn't need it to open.
def _config():
    from pyrevit import script
    return script.get_config(CONFIG_SECTION)


def _save_config():
    from pyrevit import script
    script.save_config()


def _get_float(cfg, name, default):
    try:
        return float(cfg.get_option(name, default))
    except Exception:
        return default


def load_settings():
    cfg = _config()
    mode = cfg.get_option('mode', DEFAULT_MODE)
    if mode not in (MODE_PARALLEL, MODE_NATIVE):
        mode = DEFAULT_MODE
    return {
        'creation_offset': _get_float(cfg, 'creation_offset', DEFAULT_CREATION_OFFSET),
        'resize_step': _get_float(cfg, 'resize_step', DEFAULT_RESIZE_STEP),
        'mode': mode,
    }


def save_settings(creation_offset, resize_step, mode):
    cfg = _config()
    cfg.creation_offset = float(creation_offset)
    cfg.resize_step = float(resize_step)
    cfg.mode = mode
    _save_config()


# --------------------------------------------------------------------------
# Units
# --------------------------------------------------------------------------
def length_unit(doc):
    """Project length unit (ForgeTypeId on 2021+, DisplayUnitType before)."""
    units = doc.GetUnits()
    try:
        from Autodesk.Revit.DB import SpecTypeId
        return units.GetFormatOptions(SpecTypeId.Length).GetUnitTypeId()
    except Exception:
        from Autodesk.Revit.DB import UnitType
        return units.GetFormatOptions(UnitType.UT_Length).DisplayUnits


def length_unit_label(doc):
    unit = length_unit(doc)
    try:
        return LabelUtils.GetLabelForUnit(unit)
    except Exception:
        try:
            return LabelUtils.GetLabelFor(unit)
        except Exception:
            return 'project units'


def to_display(doc, value):
    return UnitUtils.ConvertFromInternalUnits(value, length_unit(doc))


def from_display(doc, value):
    return UnitUtils.ConvertToInternalUnits(value, length_unit(doc))


# --------------------------------------------------------------------------
# Views
# --------------------------------------------------------------------------
def _usable_3d(view):
    return isinstance(view, View3D) and not view.IsTemplate


def find_or_create_default_3d(doc):
    """Return the user's default 3D view, creating it when missing.
    Must be called inside a transaction if creation might be needed."""
    views = [v for v in FilteredElementCollector(doc).OfClass(View3D)
             if _usable_3d(v) and not v.IsPerspective]
    names = ['{3D}']
    if doc.IsWorkshared:
        names.insert(0, '{3D - %s}' % doc.Application.Username)
    for name in names:
        for v in views:
            if v.Name == name:
                return v

    vft = None
    for t in FilteredElementCollector(doc).OfClass(ViewFamilyType):
        if t.ViewFamily == ViewFamily.ThreeDimensional:
            vft = t
            break
    if vft is None:
        return None
    view = View3D.CreateIsometric(doc, vft.Id)
    try:
        view.Name = names[0]
    except Exception:
        pass
    return view


def active_3d_view(uidoc):
    view = uidoc.ActiveView
    if _usable_3d(view):
        return view
    return None


# --------------------------------------------------------------------------
# Remembering boxes so Toggle can restore them
# --------------------------------------------------------------------------
def _box_to_list(box):
    t = box.Transform
    vals = []
    for p in (t.Origin, t.BasisX, t.BasisY, t.BasisZ, box.Min, box.Max):
        vals.extend([p.X, p.Y, p.Z])
    return vals


def _box_from_list(vals):
    pts = [XYZ(vals[i], vals[i + 1], vals[i + 2]) for i in range(0, 18, 3)]
    t = Transform.Identity
    t.Origin, t.BasisX, t.BasisY, t.BasisZ = pts[0], pts[1], pts[2], pts[3]
    box = BoundingBoxXYZ()
    box.Transform = t
    box.Min, box.Max = pts[4], pts[5]
    return box


# Public names, used by the Section Box History
box_to_list = _box_to_list
box_from_list = _box_from_list


def _saved_boxes(cfg):
    raw = cfg.get_option('saved_boxes', '{}')
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return {}


def remember_box(view):
    cfg = _config()
    boxes = _saved_boxes(cfg)
    boxes.pop(view.UniqueId, None)
    boxes[view.UniqueId] = _box_to_list(view.GetSectionBox())
    # Keep the store small; dict order is not guaranteed so trim arbitrarily
    while len(boxes) > MAX_SAVED_BOXES:
        boxes.pop(next(iter(boxes)))
    cfg.saved_boxes = json.dumps(boxes)
    _save_config()


def recall_box(view):
    vals = _saved_boxes(_config()).get(view.UniqueId)
    if not vals or len(vals) != 18:
        return None
    try:
        return _box_from_list(vals)
    except Exception:
        return None


# --------------------------------------------------------------------------
# Geometry
# --------------------------------------------------------------------------
def _horizontal(vec):
    v = XYZ(vec.X, vec.Y, 0)
    if v.GetLength() < 1e-6:
        return None
    return v.Normalize()


def element_direction(elem):
    """Horizontal direction that best describes how an element is laid out."""
    if isinstance(elem, Grid):
        c = elem.Curve
        return _horizontal(c.GetEndPoint(1) - c.GetEndPoint(0))

    loc = elem.Location
    if isinstance(loc, LocationCurve):
        c = loc.Curve
        d = _horizontal(c.GetEndPoint(1) - c.GetEndPoint(0))
        if d is not None:
            return d

    if isinstance(elem, FamilyInstance):
        for vec in (elem.HandOrientation, elem.FacingOrientation):
            try:
                d = _horizontal(vec)
            except Exception:
                d = None
            if d is not None:
                return d

    if isinstance(loc, LocationPoint):
        try:
            import math
            a = loc.Rotation
            return XYZ(math.cos(a), math.sin(a), 0)
        except Exception:
            pass
    return None


# --------------------------------------------------------------------------
# Box targets: host elements, elements inside links, whole links
# --------------------------------------------------------------------------
class BoxTarget(object):
    """One thing to put in the box.
    element    - the element (in its own document)
    transform  - maps that document's coordinates to the host model
                 (None for host elements)
    whole_link - True when element is a RevitLinkInstance boxed in full"""

    def __init__(self, element, transform=None, whole_link=False):
        self.element = element
        self.transform = transform
        self.whole_link = whole_link


def _as_target(item):
    return item if isinstance(item, BoxTarget) else BoxTarget(item)


def _id_int(eid):
    """Integer value of an ElementId (Value on 2024+, IntegerValue before)."""
    try:
        return int(eid.Value)
    except Exception:
        return int(eid.IntegerValue)


def _valid_id(eid):
    return eid is not None and _id_int(eid) != -1


def _link_target(link, linked_id=None):
    """Target for a whole link (linked_id None) or for one element inside
    it. None when the link is unloaded or the element can't be found."""
    link_doc = link.GetLinkDocument()
    if link_doc is None:
        return None
    t = link.GetTotalTransform()
    if linked_id is None:
        return BoxTarget(link, t, whole_link=True)
    elem = link_doc.GetElement(linked_id)
    if elem is None:
        return None
    return BoxTarget(elem, t)


def _collect_targets(doc, refs, ids):
    """Turn references and element ids into box targets.
    A reference into a link (picked with Tab) boxes that linked element.
    A link instance selected on its own boxes the whole link, unless the
    user also picked elements inside that same link.
    Returns (targets, names of unloaded links that were skipped)."""
    linked, hosts, links, unloaded = [], [], [], []
    picked_into = set()     # links the user picked elements inside
    linked_seen = set()     # (link id, linked element id) already added
    host_items = []         # (element) from host refs and plain ids

    for ref in refs:
        if _valid_id(ref.LinkedElementId):
            link = doc.GetElement(ref.ElementId)
            if not isinstance(link, RevitLinkInstance):
                continue
            picked_into.add(_id_int(link.Id))
            key = (_id_int(link.Id), _id_int(ref.LinkedElementId))
            if key in linked_seen:      # same element clicked twice
                continue
            linked_seen.add(key)
            tgt = _link_target(link, ref.LinkedElementId)
            if tgt is None:
                unloaded.append(link.Name)
            else:
                linked.append(tgt)
        else:
            host_items.append(doc.GetElement(ref.ElementId))
    for eid in ids:
        host_items.append(doc.GetElement(eid))

    seen = set()
    for elem in host_items:
        if elem is None or _id_int(elem.Id) in seen:
            continue
        seen.add(_id_int(elem.Id))
        if isinstance(elem, RevitLinkInstance):
            if _id_int(elem.Id) in picked_into:
                continue
            tgt = _link_target(elem)
            if tgt is None:
                unloaded.append(elem.Name)
            else:
                links.append(tgt)
        else:
            hosts.append(BoxTarget(elem))

    # Host elements first, so in parallel mode the box follows them
    return hosts + linked + links, unloaded


def selection_targets(uidoc):
    """Box targets for the current selection, links included.
    Elements picked inside links are only visible through
    Selection.GetReferences (Revit 2023+); on older versions a selected
    link is always boxed as a whole."""
    sel = uidoc.Selection
    try:
        refs = list(sel.GetReferences())
    except Exception:
        refs = []
    return _collect_targets(uidoc.Document, refs, list(sel.GetElementIds()))


def targets_from_references(doc, refs):
    """Box targets for references returned by PickObjects."""
    return _collect_targets(doc, list(refs or []), [])


def pick_targets(uidoc):
    """Let the user click host elements AND elements inside links, then
    Finish. ObjectType.Element can't reach into links and
    ObjectType.LinkedElement can't pick host elements; PointOnElement
    accepts both. Falls back to plain element picking if it is refused.
    Returns (targets, unloaded) - empty when the user cancels."""
    from Autodesk.Revit.UI.Selection import ObjectType
    from Autodesk.Revit.Exceptions import OperationCanceledException

    sel = uidoc.Selection
    try:
        refs = sel.PickObjects(
            ObjectType.PointOnElement,
            'Click elements for the section box (host or inside links), then click Finish')
    except OperationCanceledException:
        return [], []
    except Exception:
        try:
            refs = sel.PickObjects(
                ObjectType.Element,
                'Select elements or linked models for the section box, then click Finish')
        except OperationCanceledException:
            return [], []
    return targets_from_references(uidoc.Document, refs)


# --------------------------------------------------------------------------
# Plan views: box from a dragged rectangle
# --------------------------------------------------------------------------
def is_plan_view(view):
    return isinstance(view, ViewPlan) and not view.IsTemplate


def level_model_z(level):
    """Height of a level in model coordinates (the ones section boxes use).

    Level.ProjectElevation is measured from the project base point, which
    can sit above or below the model origin, so it is not used directly:
    a sketch plane is made on the level inside a transaction that is rolled
    back, and its height is read. Nothing is left in the model.
    Falls back to ProjectElevation if the probe fails."""
    from Autodesk.Revit.DB import SketchPlane, SubTransaction, Transaction
    doc = level.Document
    z = None
    try:
        if doc.IsModifiable:            # already inside a transaction
            st = SubTransaction(doc)
            st.Start()
            try:
                z = SketchPlane.Create(doc, level.Id).GetPlane().Origin.Z
            finally:
                st.RollBack()
        elif not doc.IsReadOnly:
            t = Transaction(doc, 'IMM level height')
            t.Start()
            try:
                z = SketchPlane.Create(doc, level.Id).GetPlane().Origin.Z
            finally:
                t.RollBack()
    except Exception:
        z = None
    return level.ProjectElevation if z is None else z


def level_shift(level):
    """What to add to any Level.ProjectElevation in this model to get model Z."""
    if level is None:
        return 0.0
    return level_model_z(level) - level.ProjectElevation


def _plan_level(view):
    lvl = view.GenLevel
    if lvl is None:
        vr = view.GetViewRange()
        lvl = view.Document.GetElement(vr.GetLevelId(PlanViewPlane.CutPlane))
    return lvl if isinstance(lvl, Level) else None


def plan_cut_elevation(view, shift=None):
    """Cut plane height of a plan, in model coordinates (feet)."""
    vr = view.GetViewRange()
    lvl = view.Document.GetElement(vr.GetLevelId(PlanViewPlane.CutPlane))
    if not isinstance(lvl, Level):      # 'Associated level' and similar
        lvl = view.GenLevel
    if lvl is None:
        return None
    if shift is None:
        shift = level_shift(lvl)
    return lvl.ProjectElevation + shift + vr.GetOffset(PlanViewPlane.CutPlane)


def box_for_plan_rect(view, p1, p2, offset):
    """Section box from a rectangle dragged in a plan view.
    XY:     the rectangle exactly, aligned to the screen (so a rotated
            plan gives a box rotated the same way)
    bottom: plan level - offset
    top:    plan cut plane, exactly
    Returns (box, None) or (None, reason)."""
    level = _plan_level(view)
    if level is None:
        return None, 'This plan has no level, so the box height is unknown.'
    shift = level_shift(level)
    top = plan_cut_elevation(view, shift)
    if top is None:
        return None, 'This plan has no level, so the box height is unknown.'
    bottom = level.ProjectElevation + shift - offset
    if top - bottom < MIN_BOX_SIZE:
        return None, 'The cut plane is at or below the bottom of the box.'

    bx = _horizontal(view.RightDirection) or XYZ.BasisX
    by = XYZ.BasisZ.CrossProduct(bx)
    us = (p1.DotProduct(bx), p2.DotProduct(bx))
    vs = (p1.DotProduct(by), p2.DotProduct(by))
    if max(us) - min(us) < MIN_BOX_SIZE or max(vs) - min(vs) < MIN_BOX_SIZE:
        return None, 'The rectangle is too small. Drag a larger one.'

    t = Transform.Identity
    t.BasisX, t.BasisY, t.BasisZ = bx, by, XYZ.BasisZ
    box = BoundingBoxXYZ()
    box.Transform = t
    box.Min = XYZ(min(us), min(vs), bottom)
    box.Max = XYZ(max(us), max(vs), top)
    return box, None


# --------------------------------------------------------------------------
# Box View: the same box Revit makes with ViewCube > Orient to View
# --------------------------------------------------------------------------
# Plans:    crop region in XY; height from the view depth to the cut plane
#           (ceiling plans: from the cut plane up to the view depth).
#           The camera looks straight down (up for ceiling plans).
# Sections, elevations, detail views: the crop region and the far clip
#           depth. The camera looks the way the view looks.
_ORIENTABLE_VIEW_TYPES = ('FloorPlan', 'CeilingPlan', 'EngineeringPlan', 'AreaPlan',
                          'Section', 'Elevation', 'Detail')


def is_orientable_view(view):
    """True for views Box View can turn into a section box."""
    try:
        return (not view.IsTemplate) and str(view.ViewType) in _ORIENTABLE_VIEW_TYPES
    except Exception:
        return False


def _plane_elevation(view, vr, plane, shift):
    """Height of one view range plane in model Z, or None when 'Unlimited'."""
    lvl = view.Document.GetElement(vr.GetLevelId(plane))
    if not isinstance(lvl, Level):
        return None
    return lvl.ProjectElevation + shift + vr.GetOffset(plane)


def _level_extremes(doc, shift):
    elevs = [l.ProjectElevation + shift
             for l in FilteredElementCollector(doc).OfClass(Level)]
    if not elevs:
        return None, None
    return min(elevs), max(elevs)


def _crop_corners(view):
    """The 8 corners of the view's crop box, in model coordinates."""
    cb = view.CropBox
    t = cb.Transform
    lo, hi = cb.Min, cb.Max
    return [t.OfPoint(XYZ(x, y, z))
            for x in (lo.X, hi.X) for y in (lo.Y, hi.Y) for z in (lo.Z, hi.Z)]


def _visible_extents(view, frame):
    """Extents, in `frame` coordinates, of the model elements and links shown
    in a view. Used when the view's crop region is off, because the stored
    crop box is then often stale and smaller than what the view shows.
    Returns an _Extents (may be empty)."""
    ext = _Extents(frame.Inverse)
    skip = _link_skip_category_keys()
    col = FilteredElementCollector(view.Document, view.Id).WhereElementIsNotElementType()
    for el in col:
        try:
            if isinstance(el, RevitLinkInstance):
                bb = el.get_BoundingBox(None)
            else:
                cat = el.Category
                if cat is None or not _is_model_category(cat) or _id_int(cat.Id) in skip:
                    continue
                bb = el.get_BoundingBox(None)
            if bb is not None:
                ext.add_bbox(bb)
        except Exception:
            pass
    return ext


def _crop_or_visible_xy(view, bx, by, report=None):
    """XY range (in the bx/by frame) for the box: the crop region when it is
    on, else what the view shows. Returns (umin, umax, vmin, vmax)."""
    pts = _crop_corners(view)
    us = [p.DotProduct(bx) for p in pts]
    vs = [p.DotProduct(by) for p in pts]
    crop = (min(us), max(us), min(vs), max(vs))
    if view.CropBoxActive:
        if report is not None:
            report.append('XY from: crop region (on)')
        return crop
    t = Transform.Identity
    t.BasisX, t.BasisY, t.BasisZ = bx, by, bx.CrossProduct(by)
    ext = _visible_extents(view, t)
    if ext.empty:
        if report is not None:
            report.append('XY from: stored crop box (crop is off, nothing visible found)')
        return crop
    if report is not None:
        report.append('XY from: elements shown in the view (crop is off)')
    return (ext.lo[0], ext.hi[0], ext.lo[1], ext.hi[1])


def _plan_view_box(view, report=None):
    vr = view.GetViewRange()
    level = _plan_level(view)
    shift = level_shift(level)
    if report is not None and level is not None:
        report.append('Level "{}": ProjectElevation {} mm, model Z {} mm (shift {} mm)'.format(
            level.Name, _mm1(level.ProjectElevation),
            _mm1(level.ProjectElevation + shift), _mm1(shift)))
    cut = _plane_elevation(view, vr, PlanViewPlane.CutPlane, shift)
    if cut is None:
        cut = plan_cut_elevation(view, shift)
    if cut is None:
        return None, None, 'This plan has no level, so the box height is unknown.'

    looks_up = str(view.ViewType) == 'CeilingPlan'
    one_m = 1000.0 / 304.8

    def first_set(*values):
        for v in values:
            if v is not None:
                return v
        return None

    # View depth, else the clip plane on the same side, else the lowest /
    # highest level plus one metre ('Unlimited' view range)
    low_lvl, high_lvl = _level_extremes(view.Document, shift)
    if looks_up:
        far = first_set(_plane_elevation(view, vr, PlanViewPlane.ViewDepthPlane, shift),
                        _plane_elevation(view, vr, PlanViewPlane.TopClipPlane, shift))
        if far is None or far <= cut:
            far = max(first_set(high_lvl, cut), cut) + one_m
        bottom, top = cut, far
    else:
        far = first_set(_plane_elevation(view, vr, PlanViewPlane.ViewDepthPlane, shift),
                        _plane_elevation(view, vr, PlanViewPlane.BottomClipPlane, shift))
        if far is None or far >= cut:
            far = min(first_set(low_lvl, cut), cut) - one_m
        bottom, top = far, cut
    if report is not None:
        report.append('Height: {} mm to {} mm (model Z)'.format(_mm1(bottom), _mm1(top)))

    # XY: the crop region (or what the view shows when the crop is off),
    # aligned with the plan's screen directions: a plan rotated to true
    # north or a rotated crop gives a box turned the same way
    bx = _horizontal(view.RightDirection) or XYZ.BasisX
    by = XYZ.BasisZ.CrossProduct(bx)
    umin, umax, vmin, vmax = _crop_or_visible_xy(view, bx, by, report)

    t = Transform.Identity
    t.BasisX, t.BasisY, t.BasisZ = bx, by, XYZ.BasisZ
    box = BoundingBoxXYZ()
    box.Transform = t
    box.Min = XYZ(umin, vmin, bottom)
    box.Max = XYZ(umax, vmax, top)

    forward = XYZ.BasisZ if looks_up else XYZ.BasisZ.Negate()
    up = _horizontal(view.UpDirection) or by
    return box, (forward, up), None


def _section_view_box(view, report=None):
    """Crop box of a section / elevation: its local X/Y are the screen
    directions and its local Z runs from the far clip to the view line."""
    cb = view.CropBox
    t = cb.Transform
    lo, hi = cb.Min, cb.Max
    umin, umax, vmin, vmax = lo.X, hi.X, lo.Y, hi.Y
    if not view.CropBoxActive:
        ext = _visible_extents(view, t)
        if not ext.empty:
            umin, umax, vmin, vmax = ext.lo[0], ext.hi[0], ext.lo[1], ext.hi[1]
            if report is not None:
                report.append('XY from: elements shown in the view (crop is off)')
    elif report is not None:
        report.append('XY from: crop region (on)')
    box = BoundingBoxXYZ()
    box.Transform = t
    box.Min = XYZ(umin, vmin, min(lo.Z, hi.Z))
    box.Max = XYZ(umax, vmax, max(lo.Z, hi.Z))
    if report is not None:
        report.append('Depth (local Z): {} mm to {} mm'.format(_mm1(lo.Z), _mm1(hi.Z)))
    return box, (view.ViewDirection.Negate(), view.UpDirection), None


def _mm1(feet):
    return '{:.0f}'.format(feet * 304.8)


def box_world_bounds(box):
    """(min XYZ, max XYZ) of a box's 8 corners in model coordinates."""
    t = box.Transform
    lo, hi = box.Min, box.Max
    pts = [t.OfPoint(XYZ(x, y, z))
           for x in (lo.X, hi.X) for y in (lo.Y, hi.Y) for z in (lo.Z, hi.Z)]
    return (XYZ(min(p.X for p in pts), min(p.Y for p in pts), min(p.Z for p in pts)),
            XYZ(max(p.X for p in pts), max(p.Y for p in pts), max(p.Z for p in pts)))


def box_for_view(view, report=None):
    """Section box and camera matching a plan, section or elevation, the way
    ViewCube > Orient to View does it. Pass a list as `report` to get a
    plain-text account of where each number came from (Shift+click).
    Returns (box, (forward, up), None) or (None, None, reason)."""
    if not is_orientable_view(view):
        return None, None, ('Box View works from a plan, ceiling plan, section, '
                            'elevation or detail view.')
    if report is not None:
        report.append('View: "{}" ({}), crop region {}'.format(
            view.Name, view.ViewType, 'on' if view.CropBoxActive else 'off'))
    try:
        if isinstance(view, ViewPlan):
            box, cam, reason = _plan_view_box(view, report)
        else:
            box, cam, reason = _section_view_box(view, report)
    except Exception as ex:
        return None, None, 'Could not read the view extents.\n\n{}'.format(ex)
    if box is None:
        return None, None, reason
    lo, hi = box.Min, box.Max
    if min(hi.X - lo.X, hi.Y - lo.Y, hi.Z - lo.Z) < MIN_BOX_SIZE:
        return None, None, ('The view extents are too thin to make a box '
                            '(check its crop region and view range / far clip).')
    if report is not None:
        wlo, whi = box_world_bounds(box)
        report.append('Box size: {} x {} x {} mm'.format(
            _mm1(hi.X - lo.X), _mm1(hi.Y - lo.Y), _mm1(hi.Z - lo.Z)))
        report.append('Box in model coords: ({}, {}, {}) to ({}, {}, {}) mm'.format(
            _mm1(wlo.X), _mm1(wlo.Y), _mm1(wlo.Z), _mm1(whi.X), _mm1(whi.Y), _mm1(whi.Z)))
    return box, cam, None


def orientation_for_box(box, forward, up):
    """A ViewOrientation3D looking along `forward` at the middle of the box,
    from far enough back to see all of it."""
    from Autodesk.Revit.DB import ViewOrientation3D
    t = box.Transform
    center = t.OfPoint(box.Min.Add(box.Max).Multiply(0.5))
    reach = box.Max.Subtract(box.Min).GetLength()
    forward = forward.Normalize()
    # make up exactly perpendicular to forward
    up = up.Subtract(forward.Multiply(up.DotProduct(forward))).Normalize()
    eye = center.Subtract(forward.Multiply(reach))
    return ViewOrientation3D(eye, up, forward)


def orientable_views(doc):
    """Plans, sections and elevations for the Box View picker, sorted."""
    out = []
    for v in FilteredElementCollector(doc).OfClass(ViewPlan):
        if is_orientable_view(v):
            out.append(v)
    from Autodesk.Revit.DB import ViewSection
    for v in FilteredElementCollector(doc).OfClass(ViewSection):
        if is_orientable_view(v):
            out.append(v)
    return out


def target_direction(target):
    """Horizontal direction of a target, in host coordinates."""
    t = target.transform
    if target.whole_link:
        return _horizontal(t.BasisX)
    d = element_direction(target.element)
    if d is None or t is None:
        return d
    return _horizontal(t.OfVector(d))


def selection_transform(items, mode):
    """Box orientation: rotated to the first oriented element in parallel
    mode, aligned to the project axes in native mode.
    items may be elements or BoxTargets."""
    t = Transform.Identity
    if mode != MODE_PARALLEL:
        return t
    for item in items:
        d = target_direction(_as_target(item))
        if d is not None:
            t.BasisX = d
            t.BasisY = XYZ.BasisZ.CrossProduct(d)
            t.BasisZ = XYZ.BasisZ
            return t
    return t


def _walk_geometry(geo, pts):
    for obj in geo:
        if isinstance(obj, Solid):
            for edge in obj.Edges:
                pts.extend(edge.Tessellate())
        elif isinstance(obj, Curve):
            try:
                pts.extend(obj.Tessellate())
            except Exception:
                pass
        elif isinstance(obj, Mesh):
            pts.extend(obj.Vertices)
        elif isinstance(obj, Point):
            pts.append(obj.Coord)
        elif isinstance(obj, GeometryInstance):
            _walk_geometry(obj.GetInstanceGeometry(), pts)


def element_points(elem):
    pts = []
    opts = Options()
    opts.DetailLevel = ViewDetailLevel.Medium
    try:
        geo = elem.get_Geometry(opts)
        if geo is not None:
            _walk_geometry(geo, pts)
    except Exception:
        pts = []
    if pts:
        return pts

    bb = elem.get_BoundingBox(None)
    if bb is None:
        return []
    lo, hi = bb.Min, bb.Max
    corners = []
    for x in (lo.X, hi.X):
        for y in (lo.Y, hi.Y):
            for z in (lo.Z, hi.Z):
                corners.append(bb.Transform.OfPoint(XYZ(x, y, z)))
    return corners


class _Extents(object):
    """Running min/max in box coordinates. to_box maps host -> box."""

    def __init__(self, to_box):
        self.to_box = to_box
        self.lo = [float('inf')] * 3
        self.hi = [float('-inf')] * 3

    @property
    def empty(self):
        return self.lo[0] == float('inf')

    def _grow(self, i, a, b):
        if a < self.lo[i]:
            self.lo[i] = a
        if b > self.hi[i]:
            self.hi[i] = b

    def _map(self, to_host):
        return self.to_box if to_host is None else self.to_box.Multiply(to_host)

    def add_points(self, pts, to_host=None):
        """Points in a document whose coords to_host maps to the host."""
        m = self._map(to_host)
        for p in pts:
            q = m.OfPoint(p)
            self._grow(0, q.X, q.X)
            self._grow(1, q.Y, q.Y)
            self._grow(2, q.Z, q.Z)

    def add_bbox(self, bb, to_host=None):
        """A BoundingBoxXYZ. The transformed centre plus |A|·half-size gives
        the same result as mapping all 8 corners, at an eighth of the cost
        (matters when a whole link adds thousands of boxes)."""
        lo, hi = bb.Min, bb.Max
        if hi.X < lo.X or hi.Y < lo.Y or hi.Z < lo.Z:
            return
        m = self._map(to_host).Multiply(bb.Transform)
        c = m.OfPoint(XYZ((lo.X + hi.X) / 2.0, (lo.Y + hi.Y) / 2.0,
                          (lo.Z + hi.Z) / 2.0))
        hx, hy, hz = (hi.X - lo.X) / 2.0, (hi.Y - lo.Y) / 2.0, (hi.Z - lo.Z) / 2.0
        bx, by, bz = m.BasisX, m.BasisY, m.BasisZ
        ex = abs(bx.X) * hx + abs(by.X) * hy + abs(bz.X) * hz
        ey = abs(bx.Y) * hx + abs(by.Y) * hy + abs(bz.Y) * hz
        ez = abs(bx.Z) * hx + abs(by.Z) * hy + abs(bz.Z) * hz
        self._grow(0, c.X - ex, c.X + ex)
        self._grow(1, c.Y - ey, c.Y + ey)
        self._grow(2, c.Z - ez, c.Z + ez)


# Categories left out when boxing a whole link: points and datums that can
# sit far away from the building and would blow the box up. Names missing
# from older Revit versions are ignored.
_LINK_SKIP_CATEGORY_NAMES = (
    'OST_ProjectBasePoint', 'OST_SharedBasePoint', 'OST_SitePoint',
    'OST_IOS_GeoSite', 'OST_Cameras', 'OST_Levels', 'OST_Grids', 'OST_CLines',
    'OST_VolumeOfInterest', 'OST_SectionBox', 'OST_Viewers', 'OST_RvtLinks',
)
_link_skip_keys = None


def _link_skip_category_keys():
    global _link_skip_keys
    if _link_skip_keys is None:
        keys = set()
        for name in _LINK_SKIP_CATEGORY_NAMES:
            bic = getattr(BuiltInCategory, name, None)
            if bic is not None:
                try:
                    keys.add(_id_int(ElementId(bic)))
                except Exception:
                    pass
        _link_skip_keys = keys
    return _link_skip_keys


def _is_model_category(cat):
    try:
        return str(cat.CategoryType) == 'Model'
    except Exception:
        return False


def _add_whole_link(ext, link, to_host):
    """Extents of every model element in the link. Tighter than the link
    instance's own bounding box, and follows the link's rotation.
    Returns counts describing what was used (for the Shift+click report)."""
    stats = {'elements': 0, 'no_category': 0, 'not_model': 0, 'skipped': 0,
             'no_bbox': 0, 'used': 0, 'fallback': ''}
    link_doc = link.GetLinkDocument()
    skip = _link_skip_category_keys()
    loose = []      # bounding boxes of elements the filters rejected
    if link_doc is not None:
        elems = (FilteredElementCollector(link_doc)
                 .WhereElementIsNotElementType()
                 .WhereElementIsViewIndependent())
        for e in elems:
            stats['elements'] += 1
            try:
                bb = e.get_BoundingBox(None)
            except Exception:
                bb = None
            if bb is None:
                stats['no_bbox'] += 1
                continue
            cat = e.Category
            if cat is None:
                stats['no_category'] += 1
                continue
            if _id_int(cat.Id) in skip:
                stats['skipped'] += 1
                continue
            if not _is_model_category(cat):
                stats['not_model'] += 1
                loose.append(bb)
                continue
            ext.add_bbox(bb, to_host)
            stats['used'] += 1

    if stats['used'] == 0 and loose:
        # The category filter rejected everything: use what we have
        for bb in loose:
            ext.add_bbox(bb, to_host)
        stats['fallback'] = 'non-model elements'
    elif stats['used'] == 0:
        # Nothing usable inside: fall back to the instance box (host coords)
        bb = link.get_BoundingBox(None)
        if bb is not None:
            ext.add_bbox(bb)
            stats['fallback'] = 'link instance bounding box'
        else:
            stats['fallback'] = 'none (link instance has no bounding box)'
    return stats


def box_for_elements(items, mode, offset):
    """Section box around elements, padded by offset on every side.
    items may be host elements or BoxTargets (linked elements, whole
    links), all boxed together in host coordinates."""
    targets = [_as_target(i) for i in items]
    t = selection_transform(targets, mode)
    ext = _Extents(t.Inverse)
    for tgt in targets:
        if tgt.whole_link:
            _add_whole_link(ext, tgt.element, tgt.transform)
        else:
            ext.add_points(element_points(tgt.element), tgt.transform)
    if ext.empty:
        return None

    lo, hi = ext.lo, ext.hi
    box = BoundingBoxXYZ()
    box.Transform = t
    box.Min = XYZ(lo[0] - offset, lo[1] - offset, lo[2] - offset)
    box.Max = XYZ(hi[0] + offset, hi[1] + offset, hi[2] + offset)
    return box


box_for_targets = box_for_elements


# --------------------------------------------------------------------------
# Section box from selected levels
# --------------------------------------------------------------------------
# Plan extents: the level's extents in the 3D view.
# Height: from the level up to the next level above; when that level is
# closer than LEVEL_MIN_GAP (or there is none), LEVEL_DEFAULT_HEIGHT.
LEVEL_MIN_GAP = 1.5 / 0.3048
LEVEL_DEFAULT_HEIGHT = 3.0 / 0.3048


def _level_plan_points(level, view):
    """End points of the level's extent curves in view (model coordinates)."""
    from Autodesk.Revit.DB import DatumExtentType
    for ext_type in (DatumExtentType.Model, DatumExtentType.ViewSpecific):
        pts = []
        try:
            for c in level.GetCurvesInView(ext_type, view):
                pts.append(c.GetEndPoint(0))
                pts.append(c.GetEndPoint(1))
        except Exception:
            pts = []
        if pts:
            return pts
    try:
        bb = level.get_BoundingBox(view)
    except Exception:
        bb = None
    if bb is None:
        return []
    return [bb.Transform.OfPoint(bb.Min), bb.Transform.OfPoint(bb.Max)]


def box_for_levels(levels, view, offset):
    """Section box for one or more levels of the host model, aligned to
    the project axes.
    XY:     the levels' extents in view, padded by offset
    bottom: the lowest selected level - offset (keeps its floor in)
    top:    the next level above the highest selected one; 3 m above the
            level when that is closer than 1.5 m, or when there is none
    Returns (box, None) or (None, reason)."""
    doc = levels[0].Document
    shift = level_shift(levels[0])
    elevs = sorted(set(l.ProjectElevation + shift
                       for l in FilteredElementCollector(doc).OfClass(Level)))
    xs, ys = [], []
    bottom = top = None
    for lvl in levels:
        z = lvl.ProjectElevation + shift
        above = [e for e in elevs if e > z + 1e-4]
        h = LEVEL_DEFAULT_HEIGHT
        if above and above[0] - z >= LEVEL_MIN_GAP:
            h = above[0] - z
        bottom = z if bottom is None else min(bottom, z)
        top = z + h if top is None else max(top, z + h)
        for p in _level_plan_points(lvl, view):
            xs.append(p.X)
            ys.append(p.Y)
    if not xs:
        return None, 'Could not read the extents of the selected level in this view.'
    if max(xs) - min(xs) < 1.0 or max(ys) - min(ys) < 1.0:
        return None, ('The level extents are too small or a single line in this view. '
                      'Open a 3D view where the level shows as an outline, or select '
                      'elements instead.')

    box = BoundingBoxXYZ()
    box.Transform = Transform.Identity
    box.Min = XYZ(min(xs) - offset, min(ys) - offset, bottom - offset)
    box.Max = XYZ(max(xs) + offset, max(ys) + offset, top)
    return box, None


def split_level_targets(targets):
    """(host level elements, the remaining targets)."""
    levels = [t for t in targets if t.transform is None and isinstance(t.element, Level)]
    rest = [t for t in targets if t not in levels]
    return [t.element for t in levels], rest


def split_view_targets(doc, targets):
    """(views the selection stands for, the remaining targets).
    A view counts when it is a plan, section, elevation or detail view
    selected in the Project Browser or in a plan (its section line or
    callout), a viewport on a sheet, or an elevation marker (all the
    views it holds). Everything else stays in the remaining targets."""
    from Autodesk.Revit.DB import ElevationMarker, View, Viewport
    views, rest, seen = [], [], set()

    def add(v):
        if isinstance(v, View) and is_orientable_view(v) and _id_int(v.Id) not in seen:
            seen.add(_id_int(v.Id))
            views.append(v)
            return True
        return False

    for t in targets:
        el = t.element if t.transform is None else None
        if isinstance(el, Viewport):
            el = doc.GetElement(el.ViewId)
        if isinstance(el, ElevationMarker):
            found = False
            for i in range(el.MaximumViewCount):
                try:
                    if el.IsAvailableIndex(i):
                        continue
                    found = add(doc.GetElement(el.GetViewId(i))) or found
                except Exception:
                    pass
            if not found:
                rest.append(t)
        elif el is None or not add(el):
            rest.append(t)
    return views, rest


# --------------------------------------------------------------------------
# Shift+click report: what Revit says is selected, and what gets boxed
# --------------------------------------------------------------------------
def _describe(elem):
    if elem is None:
        return 'None'
    try:
        cat = elem.Category.Name if elem.Category is not None else 'no category'
    except Exception:
        cat = '?'
    return '{} #{} [{}]'.format(type(elem).__name__, _id_int(elem.Id), cat)


def _mm(p):
    return '({:.0f}, {:.0f}, {:.0f})'.format(p.X * 304.8, p.Y * 304.8, p.Z * 304.8)


def diagnose_selection(uidoc, mode, offset):
    """Lines describing the selection, step by step. Read-only."""
    import sys
    doc = uidoc.Document
    sel = uidoc.Selection
    app = uidoc.Application.Application
    out = ['Revit {} ({}), Python {}'.format(app.VersionNumber, app.VersionBuild,
                                            sys.version.split()[0])]

    ids = list(sel.GetElementIds())
    out.append('GetElementIds: {}'.format(len(ids)))
    for eid in ids:
        out.append('    ' + _describe(doc.GetElement(eid)))

    try:
        refs = list(sel.GetReferences())
        out.append('GetReferences: {}'.format(len(refs)))
    except Exception as ex:
        refs = []
        out.append('GetReferences failed: {}'.format(ex))
    for r in refs:
        host = doc.GetElement(r.ElementId)
        out.append('    ElementId -> {}, LinkedElementId={}, type={}'.format(
            _describe(host), _id_int(r.LinkedElementId), r.ElementReferenceType))
        if _valid_id(r.LinkedElementId) and isinstance(host, RevitLinkInstance):
            ld = host.GetLinkDocument()
            if ld is None:
                out.append('        link not loaded')
            else:
                out.append('        linked element: ' + _describe(ld.GetElement(r.LinkedElementId)))

    targets, unloaded = selection_targets(uidoc)
    out.append('Targets: {}'.format(len(targets)))
    for tgt in targets:
        kind = ('whole link' if tgt.whole_link else
                'linked element' if tgt.transform is not None else 'host element')
        out.append('    {}: {}'.format(kind, _describe(tgt.element)))
        if tgt.whole_link:
            stats = _add_whole_link(_Extents(Transform.Identity), tgt.element, tgt.transform)
            out.append('        ' + ', '.join('{}={}'.format(k, stats[k]) for k in sorted(stats)))
        else:
            out.append('        geometry points: {}'.format(len(element_points(tgt.element))))
    if unloaded:
        out.append('Unloaded links skipped: ' + '; '.join(unloaded))

    box = box_for_elements(targets, mode, offset) if targets else None
    if box is None:
        out.append('Box: None')
    else:
        out.append('Box (mm, box coords): min {} max {}'.format(_mm(box.Min), _mm(box.Max)))
        out.append('Box origin {} basisX {}'.format(_mm(box.Transform.Origin),
                                                    box.Transform.BasisX))
    return out


def resized_box(box, delta):
    """Move every face out by delta (in by a negative delta). Each axis
    keeps at least MIN_BOX_SIZE so the box never collapses."""
    lo, hi = box.Min, box.Max
    new_lo, new_hi = [], []
    for a, b in ((lo.X, hi.X), (lo.Y, hi.Y), (lo.Z, hi.Z)):
        center = (a + b) / 2.0
        half = max((b - a) / 2.0 + delta, MIN_BOX_SIZE / 2.0)
        new_lo.append(center - half)
        new_hi.append(center + half)
    out = BoundingBoxXYZ()
    out.Transform = box.Transform
    out.Min = XYZ(*new_lo)
    out.Max = XYZ(*new_hi)
    return out


def is_at_min_size(box):
    lo, hi = box.Min, box.Max
    return all((b - a) <= MIN_BOX_SIZE + 1e-6
               for a, b in ((lo.X, hi.X), (lo.Y, hi.Y), (lo.Z, hi.Z)))


def zoom_to_box(uidoc, view, box, margin=0.08):
    """Zoom the view so the box fills it (with a small margin). The 8 corners
    are projected on the screen plane, so the fit is exact from any angle.
    Call after the transaction, with the view open. Returns True when done."""
    try:
        uiview = None
        for attempt in (0, 1):
            for uv in uidoc.GetOpenUIViews():
                if str(uv.ViewId) == str(view.Id):
                    uiview = uv
                    break
            if uiview is not None or attempt:
                break
            # a view opened a moment ago may not be listed yet
            try:
                uidoc.RefreshActiveView()
            except Exception:
                pass
        if uiview is None or view.IsPerspective:
            return False
        right, up, vdir = view.RightDirection, view.UpDirection, view.ViewDirection
        t = box.Transform
        lo, hi = box.Min, box.Max
        us, vs, ws = [], [], []
        for x in (lo.X, hi.X):
            for y in (lo.Y, hi.Y):
                for z in (lo.Z, hi.Z):
                    p = t.OfPoint(XYZ(x, y, z))
                    us.append(p.DotProduct(right))
                    vs.append(p.DotProduct(up))
                    ws.append(p.DotProduct(vdir))
        du = (max(us) - min(us)) * margin
        dv = (max(vs) - min(vs)) * margin
        w = (max(ws) + min(ws)) / 2.0

        def point(u, v):
            return right.Multiply(u).Add(up.Multiply(v)).Add(vdir.Multiply(w))

        uiview.ZoomAndCenterRectangle(point(min(us) - du, min(vs) - dv),
                                      point(max(us) + du, max(vs) + dv))
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------
# Grow / Shrink buttons
# --------------------------------------------------------------------------
def run_resize(uidoc, grow):
    from pyrevit import forms, revit

    view = active_3d_view(uidoc)
    if view is None:
        forms.alert('Open a 3D view first.', exitscript=True)
    if not view.IsSectionBoxActive:
        forms.alert('The section box is off in this view. Use Toggle or Create first.',
                    exitscript=True)

    step = load_settings()['resize_step']
    box = view.GetSectionBox()
    if not grow and is_at_min_size(box):
        forms.alert('The section box is already as small as it can go.', exitscript=True)

    new_box = resized_box(box, step if grow else -step)
    name = 'IMM Grow Section Box' if grow else 'IMM Shrink Section Box'
    try:
        with revit.Transaction(name):
            view.SetSectionBox(new_box)
    except Exception as ex:
        forms.alert('Could not resize the section box.\n\n{}'.format(ex), exitscript=True)
