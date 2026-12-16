# -*- coding: utf-8 -*-
"""Dropdown-style check list of what is in the view: model categories, annotation
categories, then linked models and CAD imports grouped by file type. Unchecked items are hidden live."""
__title__ = 'Categories'
__author__ = 'IMM'

# Grab the mouse position first, before any slow work, so the list opens where you clicked.
import clr
clr.AddReference('System.Windows.Forms')
import System.Windows.Forms
CLICK_POS = System.Windows.Forms.Cursor.Position

import os
import json

clr.AddReference('PresentationFramework')
clr.AddReference('PresentationCore')
clr.AddReference('WindowsBase')
clr.AddReference('System.Drawing')
import System.Drawing
import System.Windows.Threading
import System.Windows
import System.Windows.Media
import System.Windows.Controls
from System.Collections.Generic import List
Visibility = System.Windows.Visibility
CheckBox = System.Windows.Controls.CheckBox
from Autodesk.Revit.DB import (CategoryType, Element, ElementId, FilteredElementCollector,
                               ElementCategoryFilter, RevitLinkInstance, ImportInstance)
from pyrevit import forms, revit

import imm_vv as vv

doc = __revit__.ActiveUIDocument.Document
uidoc = __revit__.ActiveUIDocument
view = uidoc.ActiveView
XAML = os.path.join(os.path.dirname(__file__), 'categories.xaml')

vv.require_vg_view(view)

CACHE_KEY = 'IMM_VV_CAT_CACHE_V3'
ANNO = 'anno'
CAD_EXTS = ('dwg', 'dxf', 'dgn', 'sat', 'skp', '3dm', 'axm')


def _domain_get(key):
    try:
        return System.AppDomain.CurrentDomain.GetData(key)
    except Exception:
        return None


def _domain_set(key, value):
    try:
        System.AppDomain.CurrentDomain.SetData(key, value)
    except Exception:
        pass


def _name(el):
    try:
        return el.Name
    except Exception:
        return Element.Name.GetValue(el)


def _ext(name):
    if '.' in name:
        ext = name.rsplit('.', 1)[1].strip().lower()
        if ext and len(ext) <= 4 and ' ' not in ext:
            return ext
    return ''


def _group_rank(group):
    """Order in the list: model categories, annotations, links (.rvt then .ifc), CAD files, anything else."""
    if group == '':
        return (0, '')
    if group == ANNO:
        return (1, '')
    if group == 'rvt':
        return (2, '')
    if group == 'ifc':
        return (3, '')
    if group in CAD_EXTS:
        return (4, group)
    return (5, group)


# Sections: each has a tab (when the list is long) and an "all on/off" check box.
SECTION_TITLES = {'model': 'Model', 'anno': 'Annotations', 'links': 'Links', 'cad': 'CAD', 'other': 'Other'}
TAB_LIMIT = 16  # more rows than this (and more than one section) switches to tabs


def _section(group):
    if group == '':
        return 'model'
    if group == ANNO:
        return 'anno'
    if group in ('rvt', 'ifc'):
        return 'links'
    if group in CAD_EXTS:
        return 'cad'
    return 'other'


# --------------------------------------------------------------------- entries
class CategoryEntry(object):
    def __init__(self, cat, label=None, group=''):
        self.cat = cat
        self.key = 'c:{}'.format(vv.eid_int(cat.Id))
        self.label = label or cat.Name
        self.group = group

    def is_visible(self, v):
        if self.group == ANNO and _annotations_off(v):
            return False
        return not v.GetCategoryHidden(self.cat.Id)

    def set_visible(self, v, visible):
        if visible and self.group == ANNO and _annotations_off(v):
            # The view's "show annotation categories" switch is off. Turn it on, but keep
            # every other annotation category hidden so only this one appears.
            for cat in ANNO_CATS:
                try:
                    if not v.GetCategoryHidden(cat.Id):
                        v.SetCategoryHidden(cat.Id, True)
                except Exception:
                    pass
            v.AreAnnotationCategoriesHidden = False
        if v.GetCategoryHidden(self.cat.Id) == visible:
            v.SetCategoryHidden(self.cat.Id, not visible)


def _annotations_off(v):
    try:
        return bool(v.AreAnnotationCategoriesHidden)
    except Exception:
        return False


class LinkEntry(object):
    """All instances of one linked model (Revit or IFC), hidden as elements in the view."""
    def __init__(self, link_type, instances):
        self.key = 'l:{}'.format(vv.eid_int(link_type.Id))
        label = _name(link_type)
        if not _ext(label):
            label += '.rvt'
        self.label = label
        self.group = _ext(label)
        self.ids = [i.Id for i in instances]

    def _elements(self):
        return [e for e in (doc.GetElement(i) for i in self.ids) if e is not None]

    def is_visible(self, v):
        return any(not e.IsHidden(view) for e in self._elements())

    def set_visible(self, v, visible):
        # Element hiding always acts on the view itself, not on a view template.
        if visible:
            ids = [e.Id for e in self._elements() if e.IsHidden(view)]
            if ids:
                view.UnhideElements(List[ElementId](ids))
        else:
            ids = [e.Id for e in self._elements() if not e.IsHidden(view) and e.CanBeHidden(view)]
            if ids:
                view.HideElements(List[ElementId](ids))


def view_categories(cat_type):
    """Built-in categories of one type (Model or Annotation) that this view can hide."""
    cats = []
    seen = set()
    for cat in doc.Settings.Categories:
        try:
            if cat.CategoryType != cat_type:
                continue
            if cat_type == CategoryType.Model and cat.IsTagCategory:
                continue
            if vv.eid_int(cat.Id) >= 0:  # imported CAD categories are listed separately
                continue
            if cat.Name in seen or not view.CanCategoryBeHidden(cat.Id):
                continue
            seen.add(cat.Name)
            cats.append(cat)
        except Exception:
            continue
    return cats


def link_groups():
    """{link type id: (type, [instances])} for the whole project (a cheap class filter)."""
    groups = {}
    for inst in FilteredElementCollector(doc).OfClass(RevitLinkInstance):
        tid = inst.GetTypeId()
        key = vv.eid_int(tid)
        if key not in groups:
            groups[key] = (doc.GetElement(tid), [])
        groups[key][1].append(inst)
    return groups


def import_groups():
    """{import category id: (category, label)} for CAD files usable in this view."""
    groups = {}
    for inst in FilteredElementCollector(doc).OfClass(ImportInstance):
        try:
            if inst.ViewSpecific and inst.OwnerViewId != view.Id:
                continue
            cat = inst.Category
            if cat is None:
                continue
            key = vv.eid_int(cat.Id)
            if key in groups:
                continue
            tid = inst.GetTypeId()
            label = _name(doc.GetElement(tid)) if tid != ElementId.InvalidElementId else cat.Name
            if not _ext(label):
                label = cat.Name if _ext(cat.Name) else label + '.dwg'
            groups[key] = (cat, label)
        except Exception:
            continue
    return groups


def _any_in_view(cat_id):
    col = FilteredElementCollector(doc, view.Id).WherePasses(ElementCategoryFilter(cat_id))
    return col.WhereElementIsNotElementType().FirstElementId() != ElementId.InvalidElementId


def _any_in_project(cat_id):
    col = FilteredElementCollector(doc).OfCategoryId(cat_id).WhereElementIsNotElementType()
    return col.FirstElementId() != ElementId.InvalidElementId


def scan_keys(cats):
    """Keys of everything present in this view. Hidden items (not collected by the view)
    are kept when they exist in the project, so they can be turned back on."""
    keys = set()
    for cat in cats:
        try:
            if view.GetCategoryHidden(cat.Id) or (cat.CategoryType == CategoryType.Annotation
                                                  and _annotations_off(view)):
                if _any_in_project(cat.Id):
                    keys.add('c:{}'.format(vv.eid_int(cat.Id)))
            elif _any_in_view(cat.Id):
                keys.add('c:{}'.format(vv.eid_int(cat.Id)))
        except Exception:
            continue
    try:
        in_view = set(vv.eid_int(i) for i in
                      FilteredElementCollector(doc, view.Id).OfClass(RevitLinkInstance).ToElementIds())
        for key, (ltype, insts) in link_groups().items():
            if any(vv.eid_int(i.Id) in in_view or i.IsHidden(view) for i in insts):
                keys.add('l:{}'.format(key))
    except Exception:
        pass
    try:
        in_view = set(vv.eid_int(i.Category.Id) for i in
                      FilteredElementCollector(doc, view.Id).OfClass(ImportInstance) if i.Category)
        for key, (cat, label) in import_groups().items():
            if key in in_view or view.GetCategoryHidden(cat.Id):
                keys.add('i:{}'.format(key))
    except Exception:
        pass
    return keys


def build_entries(cats, keys):
    entries = []
    for cat in cats:
        if 'c:{}'.format(vv.eid_int(cat.Id)) in keys:
            group = ANNO if cat.CategoryType == CategoryType.Annotation else ''
            entries.append(CategoryEntry(cat, group=group))
    for key, (ltype, insts) in link_groups().items():
        if 'l:{}'.format(key) in keys and ltype is not None:
            entries.append(LinkEntry(ltype, insts))
    for key, (cat, label) in import_groups().items():
        if 'i:{}'.format(key) in keys:
            entries.append(CategoryEntry(cat, label, _ext(label)))
    return entries


# ---------------------------------------------------------------------- cache
CACHE_ID = '{}|{}'.format(doc.Title, vv.eid_int(view.Id))


def load_cache():
    try:
        raw = _domain_get(CACHE_KEY)
        return set(json.loads(raw).get(CACHE_ID, [])) if raw else set()
    except Exception:
        return set()


def save_cache(keys):
    try:
        raw = _domain_get(CACHE_KEY)
        data = json.loads(raw) if raw else {}
        data[CACHE_ID] = sorted(keys)
        _domain_set(CACHE_KEY, json.dumps(data))
    except Exception:
        pass


# -------------------------------------------------------------- restore point
# One restore point per view, kept while Revit is open. It is saved automatically just
# before the first change, survives closing the list, and only moves when you press Keep.
RESTORE_KEY = 'IMM_VV_CAT_RESTORE'
ANNO_FLAG = '__annotations_off__'


def load_restore_point():
    try:
        raw = _domain_get(RESTORE_KEY)
        return json.loads(raw).get(CACHE_ID) if raw else None
    except Exception:
        return None


def save_restore_point(point):
    try:
        raw = _domain_get(RESTORE_KEY)
        data = json.loads(raw) if raw else {}
        data[CACHE_ID] = point
        _domain_set(RESTORE_KEY, json.dumps(data))
    except Exception:
        pass


# --------------------------------------------------------------------- window
def safe(fn):
    """A WPF event handler must never raise inside Revit: swallow everything."""
    def wrapper(self, *args):
        try:
            return fn(self, *args)
        except Exception:
            pass
    return wrapper


class CategoriesWindow(forms.WPFWindow):
    def __init__(self, entries, target, refresh_fn):
        forms.WPFWindow.__init__(self, XAML)
        self.target = target
        self.refresh_fn = refresh_fn
        self.busy = False
        self.closing = False
        self.rows = []  # (entry, checkbox)
        self.headers = {}  # section -> "all on/off" check box
        self.tab = None
        self.original = {}  # entry key -> visible when the list opened (the automatic restore point)
        self.anno_off_at_open = _annotations_off(target)
        for e in entries:
            self._add_row(e)
        self._layout()
        # Mouse position is in screen pixels, WPF wants device-independent units.
        g = System.Drawing.Graphics.FromHwnd(System.IntPtr.Zero)
        self.scale = g.DpiX / 96.0
        g.Dispose()
        self._place()
        self._update_restore_button()
        self.ticks = 0
        self.timer = System.Windows.Threading.DispatcherTimer()
        self.timer.Interval = System.TimeSpan.FromMilliseconds(100)
        self.timer.Tick += self.timer_tick
        self.timer.Start()
        self.KeyDown += self.key_down
        # Click-drag across rows: every row passed over takes the first row's new state.
        self.drag = None  # (new state, [rows painted so far])
        self.PreviewMouseLeftButtonUp += self.mouse_up
        self.refresh_timer = System.Windows.Threading.DispatcherTimer()
        self.refresh_timer.Interval = System.TimeSpan.FromMilliseconds(150)
        self.refresh_timer.Tick += self.refresh_tick
        self.refresh_timer.Start()
        # However the window closes, no timer may outlive it: pyRevit clears
        # this script's names when it ends, and a late tick would then run
        # outside Revit's API context (or crash Revit).
        self.Closed += self.on_closed

    def _place(self):
        """Open at the click, but always inside the screen's working area (above the taskbar)."""
        s = self.scale
        try:
            wa = System.Windows.Forms.Screen.FromPoint(CLICK_POS).WorkingArea
            left, top, right, bottom = wa.Left / s, wa.Top / s, wa.Right / s, wa.Bottom / s
        except Exception:
            left, top = 0, 0
            right = System.Windows.SystemParameters.WorkArea.Right
            bottom = System.Windows.SystemParameters.WorkArea.Bottom
        if self.Height > bottom - top:
            self.Height = bottom - top
        if self.Width > right - left:
            self.Width = right - left
        x = CLICK_POS.X / s - 24
        y = CLICK_POS.Y / s + 6
        self.Left = min(max(x, left), right - self.Width)
        self.Top = min(max(y, top), bottom - self.Height)

    def _stop_timers(self):
        for timer in (self.timer, self.refresh_timer):
            try:
                timer.Stop()
            except Exception:
                pass

    def on_closed(self, sender, args):
        self.closing = True
        self._stop_timers()

    def _add_row(self, entry):
        cb = CheckBox()
        cb.Content = entry.label
        try:
            cb.IsChecked = entry.is_visible(self.target)
        except Exception:
            cb.IsChecked = True
        self.original.setdefault(entry.key, bool(cb.IsChecked))
        cb.Click += self.box_clicked  # keyboard (Space); mouse clicks go through row_down
        cb.PreviewMouseLeftButtonDown += self.row_down
        cb.MouseEnter += self.row_enter
        self.rows.append((entry, cb))

    def _layout(self):
        """Fill the list: one section after another, each with an "all on/off" check box,
        or tabs per section when the list is long. Searching looks through every section."""
        self.rows.sort(key=lambda r: (_group_rank(r[0].group), r[0].label.lower()))
        self.CatPanel.Children.Clear()
        self.headers = {}
        text = (self.SearchBox.Text or '').lower()
        sections = []
        for entry, _ in self.rows:
            sec = _section(entry.group)
            if sec not in sections:
                sections.append(sec)
        use_tabs = len(sections) > 1 and len(self.rows) > TAB_LIMIT
        if use_tabs and self.tab not in sections:
            self.tab = sections[0]
        self._build_tabs(sections if use_tabs and not text else [])
        last_sec = last_group = None
        for entry, cb in self.rows:
            sec = _section(entry.group)
            show = text in entry.label.lower() and (not use_tabs or bool(text) or sec == self.tab)
            cb.Visibility = Visibility.Visible if show else Visibility.Collapsed
            if show:
                if sec != last_sec:
                    if last_sec is not None:
                        self._add_separator()
                    self._add_header(sec)
                elif entry.group != last_group:
                    self._add_separator()
                last_sec, last_group = sec, entry.group
            self.CatPanel.Children.Add(cb)
        self._refresh_headers()

    def _add_separator(self):
        sep = System.Windows.Controls.Separator()
        sep.Margin = System.Windows.Thickness(0, 5, 0, 5)
        self.CatPanel.Children.Add(sep)

    def _add_header(self, sec):
        head = CheckBox()
        head.Content = 'All ' + SECTION_TITLES[sec]
        head.Tag = sec
        head.FontWeight = System.Windows.FontWeights.SemiBold
        head.Foreground = System.Windows.Media.Brushes.DimGray
        head.Margin = System.Windows.Thickness(0, 2, 0, 4)
        head.ToolTip = 'Show or hide everything in this section.'
        head.Click += self.header_clicked
        self.headers[sec] = head
        self.CatPanel.Children.Add(head)

    def _build_tabs(self, sections):
        self.TabBar.Children.Clear()
        if not sections:
            self.TabBar.Visibility = Visibility.Collapsed
            return
        self.TabBar.Visibility = Visibility.Visible
        style = self.FindResource('Flat')
        for sec in sections:
            btn = System.Windows.Controls.Button()
            btn.Content = SECTION_TITLES[sec]
            btn.Tag = sec
            btn.Style = style
            if sec == self.tab:
                btn.FontWeight = System.Windows.FontWeights.Bold
                btn.Foreground = System.Windows.Media.Brushes.Black
            btn.ToolTip = 'Show only this section.'
            btn.Click += self.tab_clicked
            self.TabBar.Children.Add(btn)

    def _refresh_headers(self):
        """Ticked when the whole section is visible, empty when all hidden, a dash when mixed."""
        for sec, head in self.headers.items():
            states = set(bool(cb.IsChecked) for e, cb in self.rows
                         if _section(e.group) == sec and cb.Visibility == Visibility.Visible)
            if states == set([True]):
                head.IsChecked = True
            elif states == set([False]):
                head.IsChecked = False
            else:
                head.IsChecked = None

    @safe
    def tab_clicked(self, sender, args):
        self.tab = sender.Tag
        self._layout()

    @safe
    def header_clicked(self, sender, args):
        sec = sender.Tag
        on = bool(sender.IsChecked)
        rows = [(e, cb) for e, cb in self._shown_rows() if _section(e.group) == sec]
        for _, cb in rows:
            cb.IsChecked = on
        self._apply(rows)

    @safe
    def refresh_tick(self, sender, args):
        """After the list is on screen, re-scan the view and add items that appeared."""
        self.refresh_timer.Stop()
        if self.closing:
            return
        self.busy = True
        try:
            fresh = self.refresh_fn()
        finally:
            self.busy = False
        known = set(e.key for e, _ in self.rows)
        new = [e for e in fresh if e.key not in known]
        if new:
            for e in new:
                self._add_row(e)
            self._layout()

    @safe
    def timer_tick(self, sender, args):
        """Close when the mouse is pressed anywhere outside the card."""
        self.ticks += 1
        if self.drag is not None:
            # Dragging (maybe outside the card): never close; finish once the button is up.
            if int(System.Windows.Forms.Control.MouseButtons) == 0:
                self._finish_drag()
            return
        if self.busy or self.closing or self.ticks < 4:
            return
        if int(System.Windows.Forms.Control.MouseButtons) == 0:
            return
        p = System.Windows.Forms.Cursor.Position
        s = self.scale
        inside = (self.Left * s + 8 <= p.X <= (self.Left + self.ActualWidth) * s - 8 and
                  self.Top * s + 8 <= p.Y <= (self.Top + self.ActualHeight) * s - 8)
        if not inside:
            self._close_later()

    def _close_later(self):
        if self.closing:
            return
        self.closing = True
        try:
            self.Dispatcher.BeginInvoke(System.Action(self._do_close))
        except Exception:
            self._do_close()

    def _do_close(self):
        self._stop_timers()
        try:
            self.Close()
        except Exception:
            pass

    @safe
    def key_down(self, sender, args):
        if args.Key == System.Windows.Input.Key.Escape:
            self._close_later()

    def _shown_rows(self):
        return [(e, cb) for e, cb in self.rows if cb.Visibility == Visibility.Visible]

    def _update_restore_button(self):
        self.RestoreBtn.IsEnabled = load_restore_point() is not None

    def _apply(self, rows, record=True):
        if record and load_restore_point() is None:
            # First change in this view: remember how it looked just before.
            point = dict(self.original)
            point[ANNO_FLAG] = self.anno_off_at_open
            save_restore_point(point)
        self.busy = True
        try:
            with revit.Transaction('IMM VV Categories'):
                for entry, cb in rows:
                    try:
                        entry.set_visible(self.target, bool(cb.IsChecked))
                    except Exception:
                        pass
            uidoc.RefreshActiveView()
        except Exception:
            pass
        self.busy = False
        try:
            self._refresh_headers()
            self.KeepBtn.Content = 'Keep'
            self._update_restore_button()
        except Exception:
            pass

    def _row_of(self, cb):
        for row in self.rows:
            if row[1] is cb:
                return row
        return None

    @safe
    def row_down(self, sender, args):
        args.Handled = True  # we toggle ourselves, so the normal click does not fire too
        row = self._row_of(sender)
        if row is None:
            return
        state = not bool(sender.IsChecked)
        sender.IsChecked = state
        self.drag = (state, [row])

    @safe
    def row_enter(self, sender, args):
        if self.drag is None or args.LeftButton != System.Windows.Input.MouseButtonState.Pressed:
            return
        state, rows = self.drag
        row = self._row_of(sender)
        if row is not None and not any(r[1] is sender for r in rows):
            sender.IsChecked = state
            rows.append(row)

    @safe
    def mouse_up(self, sender, args):
        self._finish_drag()

    def _finish_drag(self):
        if self.drag is None:
            return
        state, rows = self.drag
        self.drag = None
        self._apply(rows)

    @safe
    def box_clicked(self, sender, args):
        for entry, cb in self.rows:
            if cb is sender:
                self._apply([(entry, cb)])

    @safe
    def search_changed(self, sender, args):
        self._layout()

    @safe
    def select_all(self, sender, args):
        rows = self._shown_rows()
        for _, cb in rows:
            cb.IsChecked = True
        self._apply(rows)

    @safe
    def select_none(self, sender, args):
        rows = self._shown_rows()
        for _, cb in rows:
            cb.IsChecked = False
        self._apply(rows)

    @safe
    def restore_clicked(self, sender, args):
        """Go back to the restore point (all tabs, ignoring the search). The point stays."""
        point = load_restore_point()
        if point is None:
            return
        changed = []
        for entry, cb in self.rows:
            was = point.get(entry.key)
            if was is not None and bool(cb.IsChecked) != was:
                cb.IsChecked = was
                changed.append((entry, cb))
        if changed:
            self._apply(changed, record=False)
        if point.get(ANNO_FLAG) and not _annotations_off(self.target):
            try:
                with revit.Transaction('IMM VV Categories (restore)'):
                    self.target.AreAnnotationCategoriesHidden = True
                uidoc.RefreshActiveView()
            except Exception:
                pass

    @safe
    def keep_clicked(self, sender, args):
        """Make the current look the new restore point."""
        point = dict((entry.key, bool(cb.IsChecked)) for entry, cb in self.rows)
        point[ANNO_FLAG] = _annotations_off(self.target)
        save_restore_point(point)
        self.KeepBtn.Content = u'Kept \u2713'
        self._update_restore_button()

    @safe
    def select_invert(self, sender, args):
        rows = self._shown_rows()
        for _, cb in rows:
            cb.IsChecked = not cb.IsChecked
        self._apply(rows)


# ----------------------------------------------------------------------- main
ANNO_CATS = view_categories(CategoryType.Annotation)
all_cats = view_categories(CategoryType.Model) + ANNO_CATS
cached = load_cache()
if cached:
    entries = build_entries(all_cats, cached)  # instant: the window refreshes itself once open
else:
    keys = scan_keys(all_cats)
    save_cache(keys)
    entries = build_entries(all_cats, keys)


def refresh():
    keys = scan_keys(all_cats)
    save_cache(keys)
    return build_entries(all_cats, keys)


if not entries and not cached:
    forms.alert('Nothing to list in this view.', exitscript=True)

mode = vv.pick_target(doc, view)
target = view
try:
    with revit.Transaction('IMM VV Categories (prepare)'):
        target = vv.prepare_target(doc, view, mode)
        try:
            if target.AreModelCategoriesHidden:
                target.AreModelCategoriesHidden = False
        except Exception:
            pass
except Exception as ex:
    forms.alert('Could not prepare the view.\n\n{}'.format(ex), exitscript=True)

CategoriesWindow(entries, target, refresh).ShowDialog()
