# -*- coding: utf-8 -*-
"""IMM Worksets: the Review page of the Workset Manager.

One workset at a time (or all of them): every element on it, red when a
workset filter sends it to another workset, green when it was approved to
stay. Red rows first, then green, then the rest. Move, approve, select or
show them.

Mixed into ManagerWindow (imm_ws_manager.py), like the Workset filters
page. Every read or change of the model goes through the window's _safe(),
which runs it in Revit's API context.
"""
import clr
clr.AddReference('PresentationFramework')
clr.AddReference('PresentationCore')
clr.AddReference('WindowsBase')
from System import Action, Double, TimeSpan
from System.Globalization import CultureInfo
from System.ComponentModel import (GroupDescription, INotifyPropertyChanged,
                                    PropertyChangedEventArgs)
from System.Windows import (Duration, FlowDirection, FontStretches, FontStyles, FontWeights,
                            Point, PresentationSource, Rect, RoutedEventHandler, SystemParameters,
                            UIElement, Visibility, WindowState)
from System.Windows.Controls import Button, Canvas, ComboBoxItem, DataGridLength
from System.Windows.Data import CollectionViewSource
from System.Windows.Interop import WindowInteropHelper
from System.Windows.Media import (Brushes, FontFamily, FormattedText, TranslateTransform, Typeface,
                                  VisualTreeHelper)
from System.Windows.Media.Animation import DoubleAnimation, EasingMode, QuadraticEase
from System.Windows.Threading import DispatcherPriority, DispatcherTimer

import imm_ws_audit as audit
import imm_ws_common as common
import imm_ws_core as core
import imm_ws_filters as wsf
import imm_ws_store as store
import imm_ws_theme as theme
import imm_ws_view as wsview

VISIBLE = Visibility.Visible
HIDDEN = Visibility.Collapsed

NEW_WS_LABEL = u'+ New workset...'
REC_LABEL = u'Recommended'        # first in the Move to workset list, the default
UI_FONT = FontFamily('Segoe UI')

# the tip that points at the list: shown on its own the first few times the
# page opens, then only from the ? button
TIP_AUTO_TIMES = 5
# one play of the small list in the tip: (step, ms until the next step).
# It plays TIP_PLAYS times, then the card fades away.
TIP_SCRIPT = (('reset', 1600), ('open', 1200), ('row1', 1100), ('row2', 1200), ('pick', 2200))
TIP_PLAYS = 3
TIP_ROW = 26.0                    # a row of the small list (rvTipDrop)
TIP_STILL_SECONDS = 20            # with Windows animations off: a still card this long

PICK_FIRST = u'Select element(s) in the schedule first.'

# the table's text columns fit their longest value, up to a cap: (row
# attribute, cap in px, workset font). Columns it cannot fit share the cut,
# widest first; the window grows once to make room, never past the screen.
FIT_COLS = {
    u'Element': ('label', 440, False),
    u'Category': ('category', 260, False),
    u'Level': ('level', 220, False),
    u'Filter': ('filter', 300, False),
    u'Workset': ('ws_name', 300, True),
    u'Recommended workset': ('target', 300, True),
}
FIT_MIN = 70.0
FIT_PAD = 30.0          # the cell's 12 px each side, and a little air


def _trim_limit(widths, room):
    """The widest a column may be so that all of them fit in room, cutting
    the widest ones first (short columns keep their width)."""
    widths = sorted(widths)
    used = 0.0
    for i, w in enumerate(widths):
        rest = len(widths) - i
        if used + w * rest >= room:
            return max(FIT_MIN, (room - used) / rest)
        used += w
    return widths[-1] if widths else FIT_MIN

# the first line of the workset list: what needs a look, on every workset
ALL_WS = -100

S_WRONG = u'Wrong workset'
S_LOCKED = u'Checked out'
S_APPROVED = u'Approved'
S_RIGHT = u'Correct'
S_NONE = u'No filter'
S_HOSTED = u'Follows host'
STATUS_TIPS = {
    S_WRONG: u'Its filter sends it to another workset. Move it, or approve it here.',
    S_LOCKED: u'On the wrong workset, but checked out by someone else, so it cannot move now.',
    S_APPROVED: u'Its filter sends it elsewhere, but it was approved to stay here.',
    S_RIGHT: u'Its filter puts it on this workset.',
    S_NONE: u'No workset filter covers it, so there is nothing to check.',
    S_HOSTED: u'Revit keeps it on the workset of the element it belongs to (a railing, '
              u'stair, curtain wall or host family). Move that element instead.',
}

GROUPS = [('category', 'Category'), ('type', 'Family and type'), ('level', 'Level'),
          ('filter', 'Filter'), ('workset', 'Workset'), ('none', 'None')]
GROUP_ATTRS = {'category': 'category', 'type': 'type', 'level': 'level',
               'filter': 'filter', 'workset': 'ws_name'}
RANK = {audit.BAD: 0, audit.OK: 1, '': 2}
AUTO_SECONDS = 3

LEVEL_PARAMS = ('FAMILY_LEVEL_PARAM', 'SCHEDULE_LEVEL_PARAM', 'WALL_BASE_CONSTRAINT',
                'INSTANCE_REFERENCE_LEVEL_PARAM', 'LEVEL_PARAM', 'RBS_START_LEVEL_PARAM',
                'STAIRS_BASE_LEVEL_PARAM', 'ROOF_BASE_LEVEL_PARAM', 'FAMILY_BASE_LEVEL_PARAM')

# not itemized: these columns show this when the elements of a row differ
VARIES = u'(varies)'
VARY_FIELDS = ('level', 'filter', 'target')


def _plural(n, word):
    return u'{:,} {}{}'.format(n, word, '' if n == 1 else 's')


class Row(object):
    pass


class WsItem(object):
    """One line of the workset list: name, then "100 : (15) (7)" with the
    wrong ones in red and the approved ones in green."""

    def __init__(self, name, total, bad, ok, everything=False):
        self.name = name
        self.total = u'{:,}'.format(total) if not everything else u''
        self.sep = u' :' if (bad or ok) and not everything else u''
        self.bad = u' ({})'.format(bad) if bad else u''
        self.ok = u' ({})'.format(ok) if ok else u''
        if everything:
            tips = [u'Every element on the wrong workset or approved, on all worksets']
        else:
            tips = [_plural(total, 'element') + u' on this workset']
        if bad:
            tips.append(u'{} on the wrong workset (red)'.format(bad))
        if ok:
            tips.append(u'{} approved (green)'.format(ok))
        self.tip = u'\n'.join(tips)

    def __str__(self):
        return self.name


class GroupKey(INotifyPropertyChanged):
    """The name of one group: what its header shows (name, element count)
    and whether it is open. One per group name, so the open state survives
    the list scrolling (rows are recycled) and Expand all / Collapse all."""

    def __init__(self, name, count, is_open, remember):
        self._handlers = []
        self.name = name
        self.count = u'{:,}'.format(count)
        self._open = is_open
        self._remember = remember

    def add_PropertyChanged(self, handler):
        self._handlers.append(handler)

    def remove_PropertyChanged(self, handler):
        try:
            self._handlers.remove(handler)
        except ValueError:
            pass

    @property
    def is_open(self):
        return self._open

    @is_open.setter
    def is_open(self, value):
        value = bool(value)
        if value == self._open:
            return
        self._open = value
        self._remember(self.name, value)
        args = PropertyChangedEventArgs('is_open')
        for handler in list(self._handlers):
            handler(self, args)


class ByAttr(GroupDescription):
    """Groups rows by one of their attributes (rows are Python objects)."""

    # IronPython hands constructor arguments to the .NET base class unless
    # __new__ takes them; GroupDescription's constructor takes none
    def __new__(cls, attr, keys):
        inst = GroupDescription.__new__(cls)
        inst.attr = attr
        inst.keys = keys
        return inst

    def __init__(self, attr, keys):
        pass

    def GroupNameFromItem(self, item, level, culture):
        return self.keys[group_value(item, self.attr)]


def group_value(row, attr):
    return getattr(row, attr, u'') or u'(none)'


_LEVEL_BIPS = []


def _level_bips():
    if not _LEVEL_BIPS:
        from Autodesk.Revit.DB import BuiltInParameter
        for name in LEVEL_PARAMS:
            bip = getattr(BuiltInParameter, name, None)
            if bip is not None:
                _LEVEL_BIPS.append(bip)
    return _LEVEL_BIPS


# a category whose first elements have no level in any of these parameters
# (balusters, curtain panels...) is not searched again: reading parameters
# one element at a time is what makes a big workset slow
NO_LEVEL_AFTER = 25


def _level_name(doc, el, cache, cat_key=None):
    lid = None
    try:
        lid = el.LevelId
    except Exception:
        lid = None
    if lid is None or common.eid_int(lid) <= 0:
        lid = None
        misses = cache.setdefault(('misses', cat_key), [0, False])
        if not (misses[0] >= NO_LEVEL_AFTER and not misses[1]):
            for bip in _level_bips():
                try:
                    p = el.get_Parameter(bip)
                    if p is not None and p.HasValue and common.eid_int(p.AsElementId()) > 0:
                        lid = p.AsElementId()
                        break
                except Exception:
                    continue
            misses[0] += 1
            if lid is not None:
                misses[1] = True
    if lid is None:
        return u'(no level)'
    key = common.eid_int(lid)
    if key not in cache:
        lvl = el.Document.GetElement(lid)
        cache[key] = lvl.Name if lvl is not None else u'(no level)'
    return cache[key]


class TypeInfo(object):
    """What all elements of one type share: label, category, and whether
    Revit locks their workset (parts of railings, stairs, curtain walls)."""
    __slots__ = ('label', 'category', 'fixed')


def _type_info(doc, el, cache):
    try:
        tid = el.GetTypeId()
        key = common.eid_int(tid)
    except Exception:
        tid, key = None, -1
    info = cache.get(key) if key > 0 else None
    if info is None:
        info = TypeInfo()
        info.label = u''
        if key > 0:
            t = doc.GetElement(tid)
            if t is not None:
                family, name = core._type_names(t)
                info.label = u'{}: {}'.format(family, name) if family else name
        try:
            info.category = el.Category.Name
        except Exception:
            info.category = u''
        info.fixed = core.partition_param(el) is None
        if key > 0:
            cache[key] = info
    return info


def _label(doc, el, cache):
    try:
        tid = el.GetTypeId()
        key = common.eid_int(tid)
    except Exception:
        key = -1
    if key > 0:
        if key not in cache:
            t = doc.GetElement(tid)
            if t is not None:
                family, name = core._type_names(t)
                cache[key] = u'{}: {}'.format(family, name) if family else name
            else:
                cache[key] = u''
        if cache[key]:
            return cache[key]
    try:
        return el.Name or u'Element {}'.format(common.eid_int(el.Id))
    except Exception:
        return u'Element {}'.format(common.eid_int(el.Id))


class ReviewPage(object):
    """Everything for the Review page. Expects the ManagerWindow attributes
    doc, uiapp, modeless, status(), brush(), _safe(), _close_then(),
    _cached(), _forget_audit() and the rv* controls from the XAML."""

    # ------------------------------------------------------------------
    # setup
    # ------------------------------------------------------------------
    def _rv_init(self, ws_id=None):
        self.rv_ws = None             # the workset shown (ALL_WS for all of them)
        self.rv_target = ws_id        # the workset to show next
        self.rv_loaded = False
        self.rv_stale = False
        self.rv_rows = []
        self.rv_ws_ids = []
        self.rv_move_ids = []
        self.rv_group_keys = {}
        self.rv_closed_groups = {}    # {group by: names of collapsed groups}
        self.rv_filling = False
        settings = common.load_settings()
        self.rv_settings = settings
        self.rv_cfg_ver = common.shared_get('CFG_VER', 0)
        self.rv_timer = DispatcherTimer()
        self.rv_timer.Interval = TimeSpan.FromSeconds(AUTO_SECONDS)
        self.rv_timer.Tick += self._rv_on_auto_tick

        self.rvGroup.ItemsSource = [label for code, label in GROUPS]
        codes = [code for code, label in GROUPS]
        group = settings.get('review_group') or 'category'
        self.rvGroup.SelectedIndex = codes.index(group) if group in codes else 0
        self.rvItemize.IsChecked = bool(settings.get('review_itemize', True))

        self.rvWs.SelectionChanged += self._rv_on_ws_changed
        self.rvGroup.SelectionChanged += self._rv_on_group_changed
        self.rvItemize.Click += self._rv_on_itemize_changed
        self.rvApprove.Click += self._rv_on_approve
        self.rvUnapprove.Click += self._rv_on_unapprove
        self.rvSelect.Click += self._rv_on_select
        self.rvMoveTo.Click += self._rv_on_move
        self.rv_move_pick = None      # select this workset in the list on the next fill
        self.rvMoveToWs.SelectionChanged += self._rv_on_move_ws_changed
        self.rvNewWsOk.Click += lambda s, e: self._rv_new_ws_create()
        self.rvNewWsCancel.Click += lambda s, e: self._rv_new_ws_hide()
        self.rvNewWsName.KeyDown += self._rv_on_new_ws_key
        self._rv_tip_init()
        self.rvGrid.SelectionChanged += self._rv_on_selection
        self.rvGrid.AddHandler(Button.ClickEvent, RoutedEventHandler(self._rv_on_grid_button))
        self.navRev.Checked += lambda s, e: self.show_page(4)

        # right click: Expand all / Collapse all groups. A menu is a popup
        # outside the window's tree: give it the window's colours.
        menu = self.rvGrid.ContextMenu
        for key in ('Card', 'Line', 'Fg', 'Select'):
            menu.Resources[key] = self.FindResource(key)
        menu.Items[0].Click += lambda s, e: self._rv_open_all(True)
        menu.Items[1].Click += lambda s, e: self._rv_open_all(False)
        menu.Opened += self._rv_on_menu_opened

        # WPF leaves star-width columns at their minimum when rows are
        # grouped, so the page shares the free width out itself: each text
        # column gets its content's width (see FIT_COLS), the rest goes by
        # the columns' star weights
        heads = dict((c.Header, c) for c in self.rvGrid.Columns)
        self.rv_col_id = heads['Id']
        self.rv_col_count = heads['Count']
        self.rv_col_ws = heads['Workset']
        self.rv_star_cols = [(c, c.Width.Value) for c in self.rvGrid.Columns if c.Width.IsStar]
        self.rv_fits = {}
        self.rv_widened = False       # the window grows for the columns once, at most
        self.rvGrid.SizeChanged += lambda s, e: self._rv_fit_columns()
        self._rv_buttons()

    # ------------------------------------------------------------------
    # showing the page
    # ------------------------------------------------------------------
    def show_review(self, ws_id=None):
        """Open the Review page on a workset (ALL_WS: all of them)."""
        self.rv_target = ws_id
        if self._page() == 4:
            self._rv_page_shown()
        else:
            self.show_page(4)

    def _rv_page_shown(self):
        if not self.rv_loaded or self.rv_stale or self.rv_target is not None:
            ws = self.rv_target if self.rv_target is not None else self.rv_ws
            self.rv_target = None
            self._rv_request(ws)
        else:
            self._rv_fit_columns()
        self._rv_tip_on_page()

    def _rv_request(self, ws_id=None):
        self.rvLoading.Text = u'Reading the model...'
        self.rvLoading.Visibility = VISIBLE
        self._safe(self._rv_load, ws_id)

    def _rv_fit_columns(self, widen=False):
        width = self.rvGrid.ActualWidth
        if not width or not self.rv_star_cols:
            return
        fixed = sum(c.ActualWidth for c in self.rvGrid.Columns
                    if c.Visibility == VISIBLE and all(c is not sc for sc, w in self.rv_star_cols))
        free = max(0.0, width - fixed - 24)      # 24: vertical scrollbar and border
        shown = [(c, w) for c, w in self.rv_star_cols if c.Visibility == VISIBLE]
        fits = dict((c, self.rv_fits.get(c, FIT_MIN)) for c, w in shown)
        need = sum(fits.values())
        if need > free and widen and self._rv_widen(need - free):
            return      # the grid's new size runs this again
        if need > free:
            # still too narrow: trim the widest columns first, so Show stays in view
            limit = _trim_limit(fits.values(), free)
            for c, w in shown:
                c.Width = DataGridLength(min(fits[c], limit))
            return
        total = sum(w for c, w in shown) or 1.0
        for c, w in shown:
            c.Width = DataGridLength(fits[c] + (free - need) * w / total)

    def _rv_measure(self, rows):
        """Each text column's width for its longest value, header included."""
        try:
            dip = VisualTreeHelper.GetDpi(self.rvGrid).PixelsPerDip
        except Exception:
            dip = 1.0
        size = self.rvGrid.FontSize
        ui = self.rvGrid.FontFamily
        mono = self.FindResource('Mono')

        def text_width(text, family, weight):
            face = Typeface(family, FontStyles.Normal, weight, FontStretches.Normal)
            ft = FormattedText(text, CultureInfo.CurrentUICulture, FlowDirection.LeftToRight,
                               face, size, Brushes.Black, dip)
            return ft.WidthIncludingTrailingWhitespace

        fits = {}
        for col, weight in self.rv_star_cols:
            spec = FIT_COLS.get(col.Header)
            if spec is None:
                continue
            attr, cap, in_mono = spec
            values = set(unicode(getattr(r, attr, u'') or u'') for r in rows)
            # by characters first: measuring thousands of values is slow
            longest = sorted(values, key=len, reverse=True)[:40]
            family = mono if in_mono else ui
            widest = max([text_width(v, family, FontWeights.Normal) for v in longest] +
                         [text_width(col.Header, ui, FontWeights.SemiBold)])
            fits[col] = min(float(cap), max(FIT_MIN, widest + FIT_PAD))
        self.rv_fits = fits

    def _rv_work_area(self):
        """The work area (screen minus taskbar) of the screen the window is on."""
        try:
            clr.AddReference('System.Windows.Forms')
            from System.Windows.Forms import Screen
            area = Screen.FromHandle(WindowInteropHelper(self).Handle).WorkingArea
            to_dip = PresentationSource.FromVisual(self).CompositionTarget.TransformFromDevice
            return Rect(to_dip.Transform(Point(area.Left, area.Top)),
                        to_dip.Transform(Point(area.Right, area.Bottom)))
        except Exception:
            return SystemParameters.WorkArea

    def _rv_widen(self, extra):
        """Make the window wider by extra, once, as far as its screen allows;
        moved left if its right edge would leave the screen. True if it grew."""
        if self.rv_widened or self.WindowState != WindowState.Normal:
            return False
        self.rv_widened = True
        area = self._rv_work_area()
        now = self.ActualWidth
        width = min(now + extra + 8, area.Width)
        if width < now + 1:
            return False
        left = self.Left
        on_screen = not Double.IsNaN(left) and area.Left - 1 <= left < area.Right
        if on_screen and left + width > area.Right:
            self.Left = max(area.Left, area.Right - width)
        self.Width = width
        return True

    # ------------------------------------------------------------------
    # reading the model (API context)
    # ------------------------------------------------------------------
    def _rv_load(self, ws_id=None):
        doc = self.doc
        self.rvLoading.Visibility = HIDDEN
        records = store.read_all(doc)
        compiled = wsf.compile_all(wsf.merge_filters(records), doc=doc)
        # kept in the watcher until the model changes (a save or an approval
        # is a model change), so switching worksets does not scan again
        found = self._cached('rv_audit', lambda: audit.scan(doc, compiled, audit.merge_approvals(records)))
        worksets = core.user_worksets(doc)
        listable = core.listable_filter(doc)   # the same elements as the Worksets page counts
        names = dict((w.Id.IntegerValue, w.Name) for w in worksets)
        if ws_id is not None and int(ws_id) == ALL_WS:
            pass
        elif ws_id is None or int(ws_id) < 0 or int(ws_id) not in names:
            # the workset with the most wrong elements, else the active one
            bad = sorted(((found.counts(w.Id.IntegerValue)[0], w.Id.IntegerValue) for w in worksets),
                         reverse=True)
            ws_id = bad[0][1] if bad and bad[0][0] else core.active_workset_id(doc)
        self.rv_ws = int(ws_id)
        self.rv_names = names
        everything = self.rv_ws == ALL_WS

        # the workset lists
        all_bad = len(found.bad())
        all_ok = sum(1 for i in found.by_eid.values() if i.status == audit.OK)
        self.rv_filling = True
        try:
            self.rv_ws_ids = [ALL_WS] + [w.Id.IntegerValue for w in worksets]
            items = [WsItem(u'All worksets', 0, all_bad, all_ok, everything=True)]
            totals = self._cached('ws_counts', lambda: wsview.workset_counts(doc, listable))
            for w in worksets:
                wid = w.Id.IntegerValue
                bad, ok = found.counts(wid)
                items.append(WsItem(w.Name, totals.get(wid, 0), bad, ok))
            self.rvWs.ItemsSource = items
            self.rvWs.SelectedIndex = self.rv_ws_ids.index(self.rv_ws) if self.rv_ws in self.rv_ws_ids else -1
            self.rv_move_ids = [w for w in self.rv_ws_ids if w != self.rv_ws and w != ALL_WS]
            pick = self.rv_move_pick
            self.rv_move_pick = None
            self._rv_fill_move_list([names[w] for w in self.rv_move_ids], pick)
        finally:
            self.rv_filling = False

        # the rows
        colors = theme.palette()
        bgs = {audit.BAD: colors['DangerSoft'], audit.OK: colors['GoodSoft'], '': 'Transparent'}
        fgs = {audit.BAD: colors['Danger'], audit.OK: colors['Good'], '': colors['Fg2']}
        type_cache, level_cache = {}, {}
        self.rv_col_ws.Visibility = VISIBLE if everything else HIDDEN
        if everything:
            # all worksets: only what needs a look (wrong or approved)
            elements = []
            for item in found.by_eid.values():
                if item.status in (audit.BAD, audit.OK):
                    el = doc.GetElement(common.make_eid(item.eid))
                    if el is not None:
                        elements.append(el)
        else:
            elements = wsview.workset_element_ids(doc, self.rv_ws, listable)
        hits = self._rv_matches(doc, compiled, elements)
        bg_brushes = dict((k, self.brush(v)) for k, v in bgs.items())
        fg_brushes = dict((k, self.brush(v)) for k, v in fgs.items())
        rows = []
        for el in elements:
            eid = common.eid_int(el.Id)
            item = found.by_eid.get(eid)
            info = _type_info(doc, el, type_cache)
            if item is None and info.fixed:
                continue      # Revit decides its workset: nothing to review
            st = item.status if item is not None else u''
            r = Row()
            r.eid = eid
            r.eids = [eid]
            r.ws = item.ws if item is not None else self.rv_ws
            r.ws_name = names.get(r.ws, u'#{}'.format(r.ws))
            r.count = 1
            r.status = st
            r.rank = RANK[st]
            # Revit locks the workset of parts of other elements (balusters,
            # stair runs, curtain panels, nested families): they follow it
            r.fixed = item is None and info.fixed
            r.movable = (item.movable if item is not None else True) and not r.fixed
            r.target_id = item.target if item is not None else None
            hit = hits.get(eid) if item is None else None
            r.filter = item.filter_name if item is not None else (hit.name if hit else u'')
            if st == audit.BAD:
                r.status_text = S_WRONG if r.movable else S_LOCKED
                r.target = names.get(item.target, u'#{}'.format(item.target))
            elif st == audit.OK:
                r.status_text = S_APPROVED
                r.target = names.get(item.target, u'#{}'.format(item.target))
            elif r.fixed:
                r.status_text = S_HOSTED
                r.target = names.get(hit.ws, u'') if hit is not None else u''
            elif hit is None:
                # no workset filter covers it: nothing to check, not "correct"
                r.status_text = S_NONE
                r.target = u''
            elif hit.ws == self.rv_ws:
                r.status_text = S_RIGHT
                r.target = names.get(hit.ws, u'')
            else:
                # its filter says elsewhere, but Revit does not let anyone
                # change this element's workset (it follows its host)
                r.status_text = S_HOSTED
                r.target = names.get(hit.ws, u'')
            r.status_tip = STATUS_TIPS.get(r.status_text, u'')
            r.bg = bg_brushes[st]
            r.status_fg = fg_brushes[st]
            r.category = info.category
            r.label = info.label or _label(doc, el, {})
            r.level = _level_name(doc, el, level_cache, r.category)
            r.type = u'{}  ·  {}'.format(r.category, r.label)
            rows.append(r)
        self.rv_rows = rows
        self.rv_loaded = True
        self.rv_stale = False
        self._rv_show_rows()

        if everything:
            bad, ok = all_bad, all_ok
            self.rvTotal.Text = u'{} to review'.format(_plural(len(rows), 'element'))
        else:
            bad, ok = found.counts(self.rv_ws)
            self.rvTotal.Text = _plural(len(rows), 'element')
        self.rvBad.Text = u'   ·   {:,} wrong'.format(bad) if bad else u''
        self.rvOk.Text = u'   ·   {:,} approved'.format(ok) if ok else u''
        if not rows:
            self.rvLoading.Text = (u'Nothing on the wrong workset.' if everything
                                   else u'No elements on this workset.')
            self.rvLoading.Visibility = VISIBLE
        if not compiled:
            self.status(u'No workset filter has a workset yet, so nothing can be on the wrong workset.')
        self._rv_buttons()

    def _rv_matches(self, doc, compiled, elements):
        """{element id: the first filter that catches it}, with Revit running
        each filter over all the elements at once (much faster than asking
        element by element on a big workset)."""
        from System.Collections.Generic import List
        from Autodesk.Revit.DB import ElementId, FilteredElementCollector
        hits = {}
        if not compiled or not elements:
            return hits
        ids = List[ElementId]([el.Id for el in elements])
        for c in compiled:
            try:
                found = FilteredElementCollector(doc, ids).WherePasses(c.flt).ToElementIds()
            except Exception:
                continue
            for eid in found:
                key = common.eid_int(eid)
                if key not in hits:
                    hits[key] = c
        return hits

    def _rv_merged(self, attr=None):
        """One row per family and type, like a Revit schedule that is not
        itemized. Rows also split by status (the buttons act on it) and by the
        Group by value; any other column that differs inside a row shows
        "(varies)"."""
        out, by_key = [], {}
        for r in self.rv_rows:
            key = (r.status, r.status_text, r.movable, r.target_id, r.ws, r.category, r.label,
                   group_value(r, attr) if attr else None)
            m = by_key.get(key)
            if m is None:
                m = Row()
                m.__dict__.update(r.__dict__)
                m.eids = []
                by_key[key] = m
                out.append(m)
            else:
                for field in VARY_FIELDS:
                    if getattr(m, field) != getattr(r, field):
                        setattr(m, field, VARIES)
            m.eids.append(r.eid)
        for m in out:
            m.count = len(m.eids)
        return out

    def _rv_group_code(self):
        i = self.rvGroup.SelectedIndex
        return GROUPS[i][0] if 0 <= i < len(GROUPS) else 'category'

    def _rv_show_rows(self):
        attr = GROUP_ATTRS.get(self._rv_group_code())
        itemize = bool(self.rvItemize.IsChecked)
        rows = list(self.rv_rows) if itemize else self._rv_merged(attr)
        self.rv_col_id.Visibility = VISIBLE if itemize else HIDDEN
        self.rv_col_count.Visibility = HIDDEN if itemize else VISIBLE
        if attr:
            # a group with red rows comes first, then green, then the rest
            best = {}
            for r in rows:
                g = getattr(r, attr) or u''
                best[g] = min(best.get(g, 3), r.rank)
            rows.sort(key=lambda r: (best[getattr(r, attr) or u''], (getattr(r, attr) or u'').lower(),
                                     r.rank, r.label.lower(), r.eid))
        else:
            rows.sort(key=lambda r: (r.rank, r.category.lower(), r.label.lower(), r.eid))
        view = CollectionViewSource.GetDefaultView(rows)
        # group headers only while itemized: not itemized, each row already
        # stands for a group of elements, like a Revit schedule
        self.rv_group_keys = {}
        try:
            view.GroupDescriptions.Clear()
            if attr and itemize:
                totals = {}
                for r in rows:
                    g = group_value(r, attr)
                    totals[g] = totals.get(g, 0) + r.count
                shut = self.rv_closed_groups.setdefault(attr, set())

                def remember(name, is_open, shut=shut):
                    (shut.discard if is_open else shut.add)(name)
                self.rv_group_keys = dict((g, GroupKey(g, n, g not in shut, remember))
                                          for g, n in totals.items())
                view.GroupDescriptions.Add(ByAttr(attr, self.rv_group_keys))
        except Exception:
            pass
        self.rvGrid.ItemsSource = view
        self._rv_measure(rows)
        # columns shown or hidden above change the width the others share
        self.Dispatcher.BeginInvoke(Action(lambda: self._rv_fit_columns(widen=True)))

    # ------------------------------------------------------------------
    # events
    # ------------------------------------------------------------------
    def _rv_on_ws_changed(self, sender, args):
        if self.rv_filling:
            return
        i = self.rvWs.SelectedIndex
        if 0 <= i < len(self.rv_ws_ids):
            self._rv_request(self.rv_ws_ids[i])

    def _rv_save_setting(self, key, value):
        settings = common.load_settings()
        settings[key] = value
        common.save_settings(settings)

    def _rv_on_group_changed(self, sender, args):
        self._rv_save_setting('review_group', self._rv_group_code())
        if self.rv_rows:
            self._rv_show_rows()

    def _rv_on_itemize_changed(self, sender, args):
        self._rv_save_setting('review_itemize', bool(self.rvItemize.IsChecked))
        if self.rv_rows:
            self._rv_show_rows()
        self._rv_buttons()

    def _rv_open_all(self, is_open):
        for key in self.rv_group_keys.values():
            key.is_open = is_open

    def _rv_on_menu_opened(self, sender, args):
        keys = self.rv_group_keys.values()
        self.rvGrid.ContextMenu.Items[0].IsEnabled = any(not k.is_open for k in keys)
        self.rvGrid.ContextMenu.Items[1].IsEnabled = any(k.is_open for k in keys)

    def _rv_auto_view(self):
        """The Settings option "show the selected element", read again when
        the settings change."""
        ver = common.shared_get('CFG_VER', 0)
        if ver != self.rv_cfg_ver:
            self.rv_cfg_ver = ver
            self.rv_settings = common.load_settings()
        return bool(self.rv_settings.get('review_autoview')) and self.modeless

    def _rv_selected(self):
        return [r for r in self.rvGrid.SelectedItems if isinstance(r, Row)]

    def _rv_buttons(self):
        """Each button on or off for the selected rows. Its tooltip says what
        it does, or, while off, why (it shows on a disabled button too)."""
        rows = self._rv_selected()
        ws = self._rv_move_ws()
        naming = self.rvNewWs.Visibility == VISIBLE
        bad = any(r.status == audit.BAD for r in rows)

        def put(button, on, tip, why_off):
            button.IsEnabled = on
            button.ToolTip = tip if on else (why_off if rows else PICK_FIRST)

        if naming:
            self.rvMoveTo.IsEnabled = False
            self.rvMoveTo.ToolTip = u'Name the new workset first.'
        elif ws is None:
            put(self.rvMoveTo, any(r.status == audit.BAD and r.movable for r in rows),
                u'Move the selected red elements to their recommended workset.',
                u'None of the selected elements can move: they are on the right workset, '
                u'approved, or checked out by someone else.')
        else:
            put(self.rvMoveTo, bool(rows),
                u'Move the selected elements to {} and approve them there.'.format(self.ws_name(ws)), u'')
        put(self.rvApprove, bad,
            u'Approve the current workset and stop flagging these elements.',
            u'None of the selected elements are on a wrong workset.')
        put(self.rvUnapprove, any(r.status == audit.OK for r in rows),
            u'Revoke the approval and flag these elements again.',
            u'None of the selected elements are approved.')
        put(self.rvSelect, bool(rows),
            u"Select these elements in Revit to use Revit's own tools on them.", u'')

    def _rv_on_selection(self, sender, args):
        self._rv_buttons()
        self.rv_timer.Stop()
        rows = self._rv_selected()
        if len(rows) == 1 and len(rows[0].eids) == 1 and self._rv_auto_view():
            self.rv_timer.Start()     # wait: a quick browse through the list should not jump

    def _rv_on_auto_tick(self, sender, args):
        self.rv_timer.Stop()
        rows = self._rv_selected()
        if len(rows) == 1 and self._rv_auto_view() and self._page() == 4:
            self._rv_show_elements(rows[0].eids)

    def _rv_on_grid_button(self, sender, args):
        try:
            row = args.OriginalSource.DataContext
        except Exception:
            return
        if isinstance(row, Row):
            args.Handled = True
            self._rv_show_elements(row.eids)

    # ------------------------------------------------------------------
    # actions (API context, through _safe)
    # ------------------------------------------------------------------
    def _rv_show_elements(self, eids):
        def show(uiapp):
            view = wsview.show_elements(uiapp, eids)
            what = (u'element {}'.format(eids[0]) if len(eids) == 1 else _plural(len(eids), 'element'))
            return u'Showing {} in "{}". Press Show again for the next view.'.format(what, view)
        # in a modal window Revit cannot change views: close, then show
        self._close_then(show)

    def _rv_on_select(self, sender, args):
        eids = [e for r in self._rv_selected() for e in r.eids]

        def work():
            from System.Collections.Generic import List
            from Autodesk.Revit.DB import ElementId
            self.uiapp.ActiveUIDocument.Selection.SetElementIds(
                List[ElementId]([common.make_eid(e) for e in eids]))
            self.status(u'{} selected in Revit.'.format(_plural(len(eids), 'element')))
        self._safe(work)

    def _rv_changed(self, text):
        """After a change to the model: read the page again; the Worksets
        page counts are read again when it is shown."""
        self._forget_audit()
        self._rv_load(self.rv_ws)
        self.status(text)

    def _rv_move(self, pairs, approve_ws=None, label='Move', skipped=0):
        """skipped: selected elements left out because Revit decides their
        workset (they follow the element they belong to)."""
        def work():
            moved, failed = audit.move(self.doc, pairs, label) if pairs else (0, 0)
            if approve_ws is not None and moved:
                audit.write_approvals(self.doc, self.me, dict((e, approve_ws) for e, w in pairs))
            text = u'Moved {}.'.format(_plural(moved, 'element'))
            if failed:
                text += u' {} could not move: in a group or checked out by someone else.'.format(
                    _plural(failed, 'element'))
            if skipped:
                text += u' {} {} the workset of the element {} belong{} to.'.format(
                    _plural(skipped, 'element'), 'follows' if skipped == 1 else 'follow',
                    'it' if skipped == 1 else 'they', 's' if skipped == 1 else '')
            self._rv_changed(text)
        self._safe(work)

    # one move button: Recommended, or the workset picked in the list ---
    def _rv_fill_move_list(self, names, pick=None):
        """Recommended, then the worksets, then "+ New workset...".
        Recommended is picked unless a workset was just made (pick)."""
        mono = self.FindResource('Mono')
        items = []
        for i, text in enumerate([REC_LABEL] + names + [NEW_WS_LABEL]):
            item = ComboBoxItem()
            item.Content = text
            item.FontFamily = mono if 0 < i <= len(names) else UI_FONT
            items.append(item)
        self.rvMoveToWs.ItemsSource = items
        self.rvMoveToWs.SelectedIndex = names.index(pick) + 1 if pick in names else 0
        self.rv_move_last = self.rvMoveToWs.SelectedIndex
        self._rv_move_look()

    def _rv_move_ws(self):
        """The workset picked in the list; None for Recommended."""
        i = self.rvMoveToWs.SelectedIndex
        if 1 <= i <= len(self.rv_move_ids):
            return self.rv_move_ids[i - 1]
        return None

    def _rv_move_look(self):
        """The closed list shows a workset name in the workset font."""
        self.rvMoveToWs.FontFamily = (self.FindResource('Mono') if self._rv_move_ws() is not None
                                      else UI_FONT)

    def _rv_on_move(self, sender, args):
        ws = self._rv_move_ws()
        if ws is None:
            pairs = [(e, r.target_id) for r in self._rv_selected() for e in r.eids
                     if r.status == audit.BAD and r.movable and r.target_id is not None]
            if pairs:
                self._rv_move(pairs, label='Move to recommended worksets')
            return
        eids = [e for r in self._rv_selected() for e in r.eids]

        def work():
            # the lock is read per type for the list; check each selected element
            pairs, skipped = [], 0
            for e in eids:
                el = self.doc.GetElement(common.make_eid(e))
                if el is not None and core.partition_param(el) is None:
                    skipped += 1
                else:
                    pairs.append((e, ws))
            self._rv_move(pairs, approve_ws=ws, label='Move and approve', skipped=skipped)
        if eids:
            self._safe(work)

    # "+ New workset..." at the end of the list --------------------------
    def _rv_on_move_ws_changed(self, sender, args):
        if self.rv_filling:
            return
        i = self.rvMoveToWs.SelectedIndex
        if i != len(self.rv_move_ids) + 1:
            self.rv_move_last = i
            self._rv_move_look()
            self._rv_buttons()
            return
        # put the list back, then ask for the name
        self.rv_filling = True
        try:
            self.rvMoveToWs.SelectedIndex = getattr(self, 'rv_move_last', 0)
        finally:
            self.rv_filling = False
        self.Dispatcher.BeginInvoke(Action(self._rv_new_ws_show))

    def _rv_new_ws_show(self):
        self._rv_tip_hide()
        self.rvMoveToBox.Visibility = HIDDEN
        self.rvNewWs.Visibility = VISIBLE
        self.rvNewWsName.Text = u''
        self.rvNewWsName.Focus()
        self._rv_buttons()

    def _rv_new_ws_hide(self):
        self.rvNewWs.Visibility = HIDDEN
        self.rvMoveToBox.Visibility = VISIBLE
        self._rv_buttons()

    def _rv_on_new_ws_key(self, sender, args):
        key = str(args.Key)
        if key in ('Return', 'Enter'):
            args.Handled = True
            self._rv_new_ws_create()

    def _rv_new_ws_create(self):
        name = (self.rvNewWsName.Text or u'').strip()

        def work():
            core.create_workset(self.doc, name)     # visible by default, not active
            self._rv_new_ws_hide()
            self.rv_move_pick = name
            self._rv_load(self.rv_ws)
            self.fill_ws_grid()
            self.status(u'Workset "{}" created and picked in the list. Select elements and press '
                        u'Move to workset.'.format(name))
        self._safe(work)

    def _rv_approve(self, changes, text):
        def work():
            audit.write_approvals(self.doc, self.me, changes)
            self._rv_changed(text)
        self._safe(work)

    def _rv_on_approve(self, sender, args):
        rows = [r for r in self._rv_selected() if r.status == audit.BAD]
        if rows:
            n = sum(len(r.eids) for r in rows)
            self._rv_approve(dict((e, r.ws) for r in rows for e in r.eids),
                             u'Approved {}. Sync to share it with the team.'.format(_plural(n, 'element')))

    def _rv_on_unapprove(self, sender, args):
        rows = [r for r in self._rv_selected() if r.status == audit.OK]
        if rows:
            eids = [e for r in rows for e in r.eids]
            self._rv_approve(dict((e, None) for e in eids),
                             u'Approval revoked for {}.'.format(_plural(len(eids), 'element')))

    # ------------------------------------------------------------------
    # the tip: a card above the list, pointing at it. A small copy of the
    # list opens, its highlight steps down to a workset and picks it, and
    # the list goes back to Recommended. It plays TIP_PLAYS times, then the
    # card fades away. It takes no focus, never blocks the page (clicks
    # outside it go through), and the pointer over it pauses it.
    # ------------------------------------------------------------------
    def _rv_tip_init(self):
        self.rv_tip_due = True        # once per window, when the page first shows
        self.rv_tip_at = 0            # the step of TIP_SCRIPT, counted over all plays
        self.rv_tip_leaving = False
        self.rv_tip_stepper = DispatcherTimer()
        self.rv_tip_stepper.Tick += lambda s, e: self._rv_tip_tick()
        self.rvTipShow.Click += lambda s, e: self._rv_tip_show()
        self.rvTipSkip.Click += lambda s, e: self._rv_tip_hide()
        self.rvTipNever.Click += lambda s, e: self._rv_tip_never()
        self.rvTip.MouseEnter += lambda s, e: self.rv_tip_stepper.Stop()
        self.rvTip.MouseLeave += lambda s, e: self._rv_tip_resume()
        self.pageRev.SizeChanged += lambda s, e: self._rv_tip_place()

    def _rv_tip_on_page(self):
        """The page is showing: the tip comes up on its own the first
        TIP_AUTO_TIMES times, unless turned off."""
        if not self.rv_tip_due:
            return
        self.rv_tip_due = False
        seen = common.load_settings().get('review_tip') or {}
        shown = int(seen.get('shown') or 0)
        if seen.get('off') or shown >= TIP_AUTO_TIMES:
            return
        self._rv_tip_save(shown=shown + 1)
        # after the page is laid out, so the card can find the list
        self.Dispatcher.BeginInvoke(DispatcherPriority.ApplicationIdle, Action(self._rv_tip_show))

    def _rv_tip_save(self, **values):
        settings = common.load_settings()
        tip = dict(settings.get('review_tip') or {})
        tip.update(values)
        settings['review_tip'] = tip
        common.save_settings(settings)

    def _rv_tip_animate(self):
        return bool(SystemParameters.ClientAreaAnimation)

    def _rv_tip_ease(self, mode=EasingMode.EaseOut):
        ease = QuadraticEase()
        ease.EasingMode = mode
        return ease

    def _rv_tip_place(self):
        """Above the list, the point at its middle, on whole pixels so the
        text stays sharp."""
        tip = self.rvTip
        if tip.Visibility != VISIBLE:
            return
        layer = self.rvTipLayer
        combo = self.rvMoveToWs
        self.UpdateLayout()
        at = combo.TranslatePoint(Point(0, 0), layer)
        middle = at.X + combo.ActualWidth / 2.0
        left = round(max(0.0, min(middle - 32.0, layer.ActualWidth - tip.Width)))
        Canvas.SetLeft(tip, left)
        Canvas.SetTop(tip, round(at.Y - tip.ActualHeight - 8))
        point = self.rvTipPoint.Margin
        point.Left = round(middle - left - 8)
        self.rvTipPoint.Margin = point

    def _rv_tip_show(self):
        if self._page() != 4 or self.rvMoveToBox.Visibility != VISIBLE:
            return
        self.rv_tip_leaving = False
        self.rv_tip_stepper.Stop()
        tip = self.rvTip
        tip.Visibility = VISIBLE
        self._rv_tip_place()
        drop = self.rvTipDrop
        drop.BeginAnimation(UIElement.OpacityProperty, None)
        if not self._rv_tip_animate():
            # Windows animations off: a still card, the list open on
            # Recommended, gone after a while
            tip.BeginAnimation(UIElement.OpacityProperty, None)
            tip.Opacity = 1.0
            drop.Opacity = 1.0
            self._rv_tip_chip(REC_LABEL, True)
            self._rv_tip_row(0, False)
            self.rv_tip_at = len(TIP_SCRIPT) * TIP_PLAYS - 1    # the next tick ends it
            self.rv_tip_stepper.Interval = TimeSpan.FromSeconds(TIP_STILL_SECONDS)
            self.rv_tip_stepper.Start()
            return
        drop.Opacity = 0.0
        fade = DoubleAnimation(0.0, 1.0, Duration(TimeSpan.FromMilliseconds(300)))
        rise = DoubleAnimation(10.0, 0.0, Duration(TimeSpan.FromMilliseconds(360)))
        rise.EasingFunction = self._rv_tip_ease()
        rise.Completed += lambda s, e: self._rv_tip_settle()
        tip.BeginAnimation(UIElement.OpacityProperty, fade)
        tip.RenderTransform.BeginAnimation(TranslateTransform.YProperty, rise)
        self.rv_tip_at = 0
        self._rv_tip_run()

    def _rv_tip_settle(self):
        """In place: plain values, no animation left on the card, so WPF
        draws its text as sharp as the rest of the window."""
        if self.rv_tip_leaving:
            return
        tip = self.rvTip
        tip.BeginAnimation(UIElement.OpacityProperty, None)
        tip.Opacity = 1.0
        tip.RenderTransform.BeginAnimation(TranslateTransform.YProperty, None)
        tip.RenderTransform.Y = 0.0

    def _rv_tip_resume(self):
        if self.rvTip.Visibility == VISIBLE and not self.rv_tip_leaving:
            self.rv_tip_stepper.Start()

    def _rv_tip_tick(self):
        self.rv_tip_stepper.Stop()
        self.rv_tip_at += 1
        if self.rv_tip_at >= len(TIP_SCRIPT) * TIP_PLAYS:
            self._rv_tip_hide(slow=True)
            return
        self._rv_tip_run()

    def _rv_tip_run(self):
        """This step of the small list, then time the next one."""
        name, ms = TIP_SCRIPT[self.rv_tip_at % len(TIP_SCRIPT)]
        if name == 'reset':                 # closed, on Recommended; the real list pulses
            self._rv_tip_chip(REC_LABEL, False)
            self._rv_tip_drop(False)
            self._rv_tip_row(0, False)
            self._rv_tip_pulse()
        elif name == 'open':
            self._rv_tip_chip(REC_LABEL, True)
            self._rv_tip_drop(True)
        elif name == 'row1':
            self._rv_tip_row(1, True)
        elif name == 'row2':
            self._rv_tip_row(2, True)
        elif name == 'pick':
            self._rv_tip_chip(self.rvTipPick.Text, False)
            self._rv_tip_drop(False)
        self.rv_tip_stepper.Interval = TimeSpan.FromMilliseconds(ms)
        self.rv_tip_stepper.Start()

    def _rv_tip_chip(self, text, open_):
        """The small list's closed box: its text, and an accent edge while open."""
        chip_text = self.rvTipChipText
        changed = chip_text.Text != text
        chip_text.Text = text
        chip_text.FontFamily = UI_FONT if text == REC_LABEL else self.FindResource('Mono')
        self.rvTipChip.BorderBrush = self.FindResource('Accent' if open_ else 'Line')
        if changed and self._rv_tip_animate():
            chip_text.BeginAnimation(UIElement.OpacityProperty,
                                     DoubleAnimation(0.2, 1.0, Duration(TimeSpan.FromMilliseconds(320))))

    def _rv_tip_drop(self, open_):
        drop = self.rvTipDrop
        ms = 240 if open_ else 280
        drop.BeginAnimation(UIElement.OpacityProperty,
                            DoubleAnimation(1.0 if open_ else 0.0, Duration(TimeSpan.FromMilliseconds(ms))))
        if open_:
            slide = DoubleAnimation(-6.0, 0.0, Duration(TimeSpan.FromMilliseconds(ms)))
            slide.EasingFunction = self._rv_tip_ease()
            drop.RenderTransform.BeginAnimation(TranslateTransform.YProperty, slide)

    def _rv_tip_row(self, row, slide):
        """Move the highlight to this row of the small list."""
        move = self.rvTipHi.RenderTransform
        y = row * TIP_ROW
        if slide and self._rv_tip_animate():
            step = DoubleAnimation(y, Duration(TimeSpan.FromMilliseconds(420)))
            step.EasingFunction = self._rv_tip_ease(EasingMode.EaseInOut)
            move.BeginAnimation(TranslateTransform.YProperty, step)
        else:
            move.BeginAnimation(TranslateTransform.YProperty, None)
            move.Y = y

    def _rv_tip_pulse(self):
        """The real list glows once."""
        pulse = DoubleAnimation(0.0, 0.9, Duration(TimeSpan.FromMilliseconds(700)))
        pulse.AutoReverse = True
        self.rvTipRing.BeginAnimation(UIElement.OpacityProperty, pulse)

    def _rv_tip_hide(self, slow=False):
        self.rv_tip_stepper.Stop()
        self.rv_tip_leaving = True
        ring = self.rvTipRing
        ring.BeginAnimation(UIElement.OpacityProperty, None)
        ring.Opacity = 0.0
        tip = self.rvTip
        if tip.Visibility != VISIBLE:
            return
        if not self._rv_tip_animate():
            tip.Visibility = HIDDEN
            return
        # at the end of its plays it fades slowly; Skip and Esc are quick
        ms = 700 if slow else 180
        fade = DoubleAnimation(tip.Opacity, 0.0, Duration(TimeSpan.FromMilliseconds(ms)))
        fade.Completed += lambda s, e: self._rv_tip_gone()
        tip.BeginAnimation(UIElement.OpacityProperty, fade)

    def _rv_tip_gone(self):
        if self.rv_tip_leaving and self.rvTip.Opacity < 0.05:
            self.rvTip.Visibility = HIDDEN

    def _rv_tip_never(self):
        self._rv_tip_save(off=True)
        self._rv_tip_hide()
        self.status(u'The tip will not come up on its own again. The ? beside the list shows it.')
