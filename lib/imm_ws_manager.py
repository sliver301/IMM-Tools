# -*- coding: utf-8 -*-
"""IMM Worksets: the Workset Manager window.

It lives in the watcher (opened through OPEN_WS_MANAGER) and stays open
while you work in Revit: every model change is handed to the watcher, which
runs it in Revit's API context. Without the watcher it opens modal.

Layout: a sidebar with the pages (Worksets, Review, Workset filters,
Activity) and the model status; each page has its title and own tools in
the header, one message bar, and one status line at the bottom. The look
comes from imm_ws_theme.xaml, shared with Settings and the notices.
"""
import os
import copy
import json
import re

import clr
clr.AddReference('PresentationFramework')
clr.AddReference('PresentationCore')
clr.AddReference('WindowsBase')
from System import Action
from System.Windows import Thickness, Visibility
from System.Windows.Input import Cursors, Key, Mouse
from System.Windows.Media import BrushConverter, VisualTreeHelper
from System.Windows.Controls.Primitives import Popup, ScrollBar

from Autodesk.Revit.DB import FilteredElementCollector, ElementWorksetFilter, WorksetId
from Autodesk.Revit.DB import WorksharingUtils, FilteredWorksetCollector, WorksetKind

from pyrevit import forms

import imm_ws_audit as audit
import imm_ws_common as common
import imm_ws_core as core
import imm_ws_filters as wsf
import imm_ws_store as store
import imm_ws_theme as theme
import imm_ws_view
from imm_ws_bycat import ByCatPage
from imm_ws_filters_ui import FiltersPage
from imm_ws_review import ALL_WS, ReviewPage

XAML = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'imm_ws_manager.xaml')

VISIBLE = Visibility.Visible
HIDDEN = Visibility.Collapsed

# claim chip colours: (background, text) theme roles
CHIPS = {
    store.STATUS_MINE: ('GoodSoft', 'Good'),
    store.STATUS_SHARED: ('AccentSoft', 'AccentText'),
    store.STATUS_OTHERS: ('DangerSoft', 'Danger'),
    store.STATUS_FREE: ('Hover', 'Muted'),
}
# page index -> title (1 was the old Category mapping page)
PAGES = {0: 'Worksets', 2: 'Activity', 3: 'Workset filters', 4: 'Review', 5: 'By category'}

TEMPLATE_FORMAT = 'IMM worksets mapping'


class Row(object):
    pass


def plural(n, word):
    """'1 workset', '3 worksets' (never 'workset(s)')."""
    try:
        n = int(n)
    except Exception:
        return u'{} {}s'.format(n, word)
    return u'{} {}{}'.format(n, word, '' if n == 1 else 's')


def n_elements(n):
    return plural(n, 'element')


_ELEMENTS_RE = re.compile(r'(\d+) element\(s\)')


def fix_plurals(text):
    """Older log lines were written as 'N element(s)'."""
    return _ELEMENTS_RE.sub(lambda m: n_elements(m.group(1)), text or '')


def _sentence(ex):
    """A Revit exception as one readable sentence."""
    text = u' '.join((u'{}'.format(ex) or '').split()).strip()
    if not text:
        return u'Revit gave no reason.'
    return text if text.endswith('.') else text + u'.'


class ManagerWindow(FiltersPage, ReviewPage, ByCatPage, forms.WPFWindow):
    def __init__(self, uiapp, start_tab=0, watcher=None, review_ws=None):
        # our own Esc handling: clear the selection first, close last
        forms.WPFWindow.__init__(self, theme.load(XAML), literal_string=True, handle_esc=False)
        self.uiapp = uiapp
        self.doc = uiapp.ActiveUIDocument.Document
        self.me = common.username(self.doc)
        self.dark = common.is_dark_theme()
        self.conv = BrushConverter()
        self._brushes = {}
        self.colors = theme.palette()
        self.dirty = False
        self.allow_close = False
        self.filling = False
        self.types_by_cat, self.types = {}, {}
        self._types_loaded = False
        self.bar_actions = {}
        self.categories = {}
        self.counts = {}
        self.ws_rows = []
        self.all_ws_rows = []
        self.effective, self.sources, self.conflicts, self.claims = {}, {}, {}, {}
        self.work = store.empty_record(self.me)
        self.after_close = None     # something to do in Revit once the window is closed
        self._audit = None          # elements on the wrong workset (imm_ws_audit.Audit)
        self._audit_sig = None
        # modeless: the window lives in the watcher and you keep working in Revit
        self.watcher = watcher
        self.modeless = watcher is not None
        self.doc_key = common.doc_key(self.doc)
        self._in_api = False
        self._closed = False
        self._away = False
        self._loaded = not self.modeless
        self._pending_tab = start_tab
        self._seen_change = getattr(watcher, 'change_count', 0)

        self._wire()
        self._flt_init()
        self._rv_init(review_ws)
        self._cat_init()

        if not common.eligible(self.doc):
            self._loaded = True
            self._header()
            self.show_page(0)
            self._disable_all()
            self.bar('This model is not workshared. Open a central model or a local copy of one.',
                     kind='info')
            return

        if self.modeless:
            # the window shows now; the model is read right after, in Revit's API context
            self.status('Reading the model...')
            self._safe(self._first_load, start_tab)
        else:
            self._first_load(start_tab)

    def _first_load(self, start_tab):
        self._busy(True)
        try:
            self.categories = core.mappable_categories(self.doc)
            self.counts = self._cached('counts', lambda: core.category_counts(self.doc, self.categories))
            self.reload_model_data()
            self._auto_filters()
            self._loaded = True
            self.refresh_all()
        finally:
            self._busy(False)
        self.status('')
        self.show_page(self._pending_tab if self.modeless else start_tab)
        self._startup_bars()
        if getattr(self, '_startup_note', None):
            self.status(self._startup_note)

    def _cached(self, name, compute, extra=None):
        """A slow reading of the model, kept in the watcher until the model
        changes: opening the Manager again is then quick."""
        w = self.watcher
        if w is None:
            return compute()
        cache = getattr(w, 'ui_cache', None)
        if cache is None:
            cache = w.ui_cache = {}
        key = (self.doc_key, name, extra)
        hit = cache.get(key)
        now = getattr(w, 'change_count', None)
        if hit is not None and now is not None and hit[0] == now:
            return hit[1]
        value = compute()
        if len(cache) > 40:
            cache.clear()
        cache[key] = (now, value)
        return value

    # ------------------------------------------------------------------
    # setup
    # ------------------------------------------------------------------
    def brush(self, hex_color):
        b = self._brushes.get(hex_color)
        if b is None:
            b = self.conv.ConvertFromString(hex_color)
            try:
                b.Freeze()
            except Exception:
                pass
            self._brushes[hex_color] = b
        return b

    def _wire(self):
        pairs = [
            ('btnNew', self.on_new), ('btnRename', self.on_rename), ('btnDelete', self.on_delete),
            ('btnActive', self.on_set_active), ('btnEditable', self.on_editable),
            ('btnSync', self.on_sync), ('btnRelinquish', self.on_relinquish),
            ('btnClaim', self.on_claim), ('btnShare', self.on_share), ('btnUnclaim', self.on_unclaim),
            ('btnRefresh', self.on_refresh), ('btnNameOk', self.on_name_ok),
            ('btnNameCancel', self.on_name_cancel),
            ('btnImport', self.on_import), ('btnExport', self.on_export),
            ('btnScan', self.on_scan),
            ('btnActClear', self.on_act_clear),
            ('btnWarnYes', self.on_bar_yes), ('btnWarnAlt', self.on_bar_alt),
            ('btnWarnNo', self.on_bar_no),
            ('btnShow3D', self.on_show_3d), ('btnReview', self.on_review),
        ]
        for name, handler in pairs:
            getattr(self, name).Click += handler
        self.navWs.Checked += lambda s, e: self.show_page(0)
        self.Activated += self.on_back
        self.Deactivated += self.on_away
        self.Closed += self.on_closed
        self.navAct.Checked += lambda s, e: self.show_page(2)
        self.tbWsSearch.TextChanged += self.on_ws_search
        self.btnWsClear.Click += lambda s, e: self._clear_box(self.tbWsSearch)
        self.PreviewKeyDown += self.on_key
        self.Loaded += lambda s, e: self._theme_scrollbars()
        self.gridWs.SelectionChanged += lambda s, e: self.update_ws_detail()
        self.chkDeleteElements.Checked += lambda s, e: self._move_enabled(False)
        self.chkDeleteElements.Unchecked += lambda s, e: self._move_enabled(True)
        self.tbName.KeyDown += self.on_name_key
        self.Closing += self.on_closing

    def _disable_all(self):
        for name in ('btnNew', 'btnSync', 'btnRelinquish', 'btnImport',
                     'btnExport', 'btnSaveFlt', 'btnRevertFlt', 'btnScan', 'navFlt',
                     'navRev', 'navCat', 'btnShow3D', 'btnReview'):
            getattr(self, name).IsEnabled = False

    def _busy(self, on):
        Mouse.OverrideCursor = Cursors.Wait if on else None

    def status(self, text):
        self.txtStatus.Text = text or ''

    def _progress(self, text):
        """Status for a long Revit call: paint it now, before Revit blocks
        the window (a sync can take a minute)."""
        self.status(text)
        try:
            from System import Action
            from System.Windows.Threading import DispatcherPriority
            self.Dispatcher.Invoke(DispatcherPriority.Background, Action(lambda: None))
        except Exception:
            pass

    def _to_front(self):
        """Revit's sync progress dialog pushes this window behind Revit."""
        try:
            self.Activate()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # search boxes and keyboard
    # ------------------------------------------------------------------
    def _search_chrome(self, box, placeholder, clear):
        empty = not (box.Text or '')
        placeholder.Visibility = VISIBLE if empty else HIDDEN
        clear.Visibility = HIDDEN if empty else VISIBLE

    def on_ws_search(self, sender, args):
        self._search_chrome(self.tbWsSearch, self.phWs, self.btnWsClear)
        self.fill_ws_grid()

    def _clear_box(self, box):
        box.Text = ''
        box.Focus()

    def _theme_scrollbars(self):
        """pyRevit's own theme restyles scroll bars inside lists; put ours back."""
        try:
            style = self.Resources[clr.GetClrType(ScrollBar)]
        except Exception:
            return
        stack = [self]
        while stack:
            node = stack.pop()
            if isinstance(node, ScrollBar) and node.Style is not style:
                node.Style = style
            try:
                for i in range(VisualTreeHelper.GetChildrenCount(node)):
                    stack.append(VisualTreeHelper.GetChild(node, i))
            except Exception:
                pass

    def _page(self):
        if self.pageCat.Visibility == VISIBLE:
            return 5
        if self.pageRev.Visibility == VISIBLE:
            return 4
        if self.pageAct.Visibility == VISIBLE:
            return 2
        if self.pageFlt.Visibility == VISIBLE:
            return 3
        return 0

    def on_key(self, sender, args):
        """Esc: the first press unselects whatever is selected, the next
        press closes the window. With nothing selected, Esc closes.
        F5 reads the model again."""
        if args.Key == Key.F5:
            args.Handled = True
            self.on_refresh(None, None)
            return
        if args.Key != Key.Escape:
            return
        if self.rvTip.Visibility == VISIBLE and self._page() == 4:
            args.Handled = True
            self._rv_tip_hide()
            return
        if self.rvNewWs.Visibility == VISIBLE:
            args.Handled = True
            self._rv_new_ws_hide()
            return
        if self.catNewWs.Visibility == VISIBLE:
            args.Handled = True
            self._cat_new_hide()
            return
        if self.popCats.IsOpen:
            args.Handled = True
            self.popCats.IsOpen = False
            return
        if self._flt_renaming or self.pnlNewWs.Visibility == VISIBLE:
            # Esc inside a name box cancels just that box
            args.Handled = True
            if self._flt_renaming:
                self._flt_end_rename(False)
            else:
                self._new_ws_hide()
            return
        for combo in (self.cbMoveTo, self.cbFltDisc, self.cbFltWs, self.rvWs, self.rvGroup, self.rvMoveToWs):
            if combo.IsDropDownOpen:
                return
        if isinstance(args.OriginalSource, Popup) or self._open_combo_in(self.pnlRules):
            return
        args.Handled = True
        page = self._page()
        if self.pnlName.Visibility == VISIBLE:
            self.pnlName.Visibility = HIDDEN
            return
        if page == 3:
            if self._flt_renaming:
                self._flt_end_rename(False)
                return
            if self.pnlNewWs.Visibility == VISIBLE:
                self._new_ws_hide()
                return
            if self.lstFltCats.SelectedItems.Count:
                self.lstFltCats.UnselectAll()
                return
            if self._flt_edit_id is not None:
                self._flt_toggle_edit(self._flt_edit_id)   # leave edit mode first
                return
            if self.lstFlt.SelectedItem is not None:
                self.lstFlt.SelectedItem = None
                return
            self.Close()
            return
        grid = {2: self.gridAct, 4: self.rvGrid, 5: self.catGrid}.get(page, self.gridWs)
        if grid.SelectedItems.Count:
            grid.UnselectAll()
            return
        self.Close()

    # ------------------------------------------------------------------
    # pages
    # ------------------------------------------------------------------
    def _open_combo_in(self, root):
        from System.Windows.Controls import ComboBox
        stack = [root]
        while stack:
            el = stack.pop()
            if isinstance(el, ComboBox) and el.IsDropDownOpen:
                return True
            try:
                n = VisualTreeHelper.GetChildrenCount(el)
            except Exception:
                n = 0
            for i in range(n):
                stack.append(VisualTreeHelper.GetChild(el, i))
        return False

    def show_page(self, index):
        # checking a nav button below fires its Checked event, which calls
        # show_page again: once is enough
        if getattr(self, '_in_show_page', False):
            return
        self._in_show_page = True
        try:
            self._show_page(index)
        finally:
            self._in_show_page = False

    def _show_page(self, index):
        index = max(0, min(5, int(index or 0)))
        if index == 1:
            index = 3   # the old Category mapping page: its job is done by the category filters
        if not self._loaded:
            self._pending_tab = index     # shown once the model is read
            return
        pages = (self.pageWs, None, self.pageAct, self.pageFlt, self.pageRev, self.pageCat)
        navs = (self.navWs, None, self.navAct, self.navFlt, self.navRev, self.navCat)
        for i, page in enumerate(pages):
            if page is not None:
                page.Visibility = VISIBLE if i == index else HIDDEN
        if not navs[index].IsChecked:
            navs[index].IsChecked = True
        try:
            self.UpdateLayout()
            self._theme_scrollbars()
        except Exception:
            pass
        if getattr(self, '_page_shown', None) != index:
            self.status('')
        self._page_shown = index
        if index == 0 and common.eligible(self.doc) and self._audit_key() != self._audit_sig:
            self.fill_ws_grid()
        self.txtPageTitle.Text = PAGES[index]
        # each page's own tools sit in the header
        self.pnlTbWs.Visibility = VISIBLE if index == 0 else HIDDEN
        self.pnlTemplate.Visibility = VISIBLE if index == 3 else HIDDEN
        self.pnlTbAct.Visibility = VISIBLE if index == 2 else HIDDEN
        self.pnlTbCat.Visibility = VISIBLE if index == 5 else HIDDEN
        if index == 5:
            self._cat_page_shown()
        if index == 3:
            self._flt_page_shown()
        if index == 4:
            self._rv_page_shown()

    # ------------------------------------------------------------------
    # message bar
    # ------------------------------------------------------------------
    # message bar looks: (background, border, text) theme roles
    BAR_KINDS = {
        'info': ('AccentSoft', 'Accent', 'Fg'),
        'warn': ('WarnBg', 'WarnLine', 'WarnFg'),
        'danger': ('DangerSoft', 'Danger', 'Fg'),
    }

    def bar(self, text, yes=None, yes_text='OK', alt=None, alt_text=None,
            no_text='Dismiss', extra=False, kind='warn', destructive=False):
        """One message at a time above the page. kind: info, warn or danger
        (an error). destructive: the main button deletes something."""
        bg, line, fg = self.BAR_KINDS.get(kind, self.BAR_KINDS['warn'])
        self.barWarn.SetResourceReference(self.barWarn.BackgroundProperty, bg)
        self.barWarn.SetResourceReference(self.barWarn.BorderBrushProperty, line)
        self.txtWarn.SetResourceReference(self.txtWarn.ForegroundProperty, fg)
        self.btnWarnYes.Style = self.FindResource('BtnDanger' if destructive else 'BtnPrimary')
        self.txtWarn.Text = text
        self.bar_actions = {'yes': yes, 'alt': alt}
        self.btnWarnYes.Content = yes_text
        self.btnWarnYes.Visibility = VISIBLE if yes else HIDDEN
        self.btnWarnAlt.Content = alt_text or ''
        self.btnWarnAlt.Visibility = VISIBLE if alt else HIDDEN
        self.btnWarnNo.Content = no_text
        self.pnlWarnExtra.Visibility = VISIBLE if extra else HIDDEN
        self.barWarn.Visibility = VISIBLE

    def hide_bar(self):
        self.barWarn.Visibility = HIDDEN
        self.pnlWarnExtra.Visibility = HIDDEN
        self.bar_actions = {}

    def on_bar_yes(self, sender, args):
        action = self.bar_actions.get('yes')
        self.hide_bar()
        if action:
            self._safe(action)

    def on_bar_alt(self, sender, args):
        action = self.bar_actions.get('alt')
        self.hide_bar()
        if action:
            self._safe(action)

    def on_bar_no(self, sender, args):
        self.hide_bar()

    def _safe(self, func, *a):
        """Run func, showing any error in the message bar. Modeless, it runs
        in Revit's API context (through the watcher), a moment later."""
        if self.modeless and not self._in_api:
            self._busy(True)
            self.watcher.queue_api(lambda uiapp: self._run_api(func, a))
            return None
        return self._run(func, a)

    def _run(self, func, a):
        self._busy(True)
        try:
            return func(*a)
        except Exception as ex:
            self.bar(_sentence(ex), kind='danger')
        finally:
            self._busy(False)

    def _run_api(self, func, a):
        if self._closed:
            self._busy(False)
            return
        self._in_api = True
        try:
            self._run(func, a)
        finally:
            self._in_api = False
            # our own changes: no need to read the model again when you come back
            self._seen_change = getattr(self.watcher, 'change_count', 0)

    # ------------------------------------------------------------------
    # modeless: keep up with what you do in Revit
    # ------------------------------------------------------------------
    def on_away(self, sender, args):
        self._away = True

    def on_back(self, sender, args):
        """Back from Revit: read again what changed there."""
        if not self._away:
            return
        self._away = False
        if not (self.modeless and self._loaded) or self._closed:
            return
        if getattr(self.watcher, 'change_count', 0) == self._seen_change:
            self._safe(self._header)      # the active workset can change without a model change
            return
        self._safe(self._auto_refresh)

    def _auto_refresh(self):
        self._seen_change = getattr(self.watcher, 'change_count', 0)
        if self.dirty:
            # unsaved filter edits stay as they are; the rest is read again
            self.records = store.read_all(self.doc)
            self._forget_audit()
            self.recompute()
            self._header()
            self.fill_ws_grid()
            self.fill_activity()
        else:
            self.reload_model_data()
            self.refresh_all()
            if self._page() == 3:
                self._flt_page_shown()
        if self._page() == 4:
            self._rv_load(self.rv_ws)
        else:
            self.rv_stale = True
        if self._page() == 5:
            self._cat_load()          # changes waiting for Apply stay
        else:
            self.cat_stale = True
        self.status('Updated with the changes made in Revit.')

    def on_closed(self, sender, args):
        self._closed = True
        try:
            self.rv_timer.Stop()
        except Exception:
            pass
        try:
            if self.watcher is not None and getattr(self.watcher, 'manager', None) is self:
                self.watcher.manager = None
        except Exception:
            pass

    def _startup_bars(self):
        if not common.watcher_running():
            error = common.watcher_error().strip().splitlines()
            reason = error[-1] if error else 'it did not start in this Revit session'
            self.bar(u'The live watcher is not running ({}). Restart Revit to start it; '
                     u'this window works without it.'.format(reason))
            return
        if not [f for f in self.filters if f.get('ws') is not None]:
            self.bar('No workset filter has a workset yet, so new elements are not sorted.',
                     yes=lambda: self.show_page(3), yes_text='Open filters', kind='info')

    # ------------------------------------------------------------------
    # data
    # ------------------------------------------------------------------
    def reload_model_data(self):
        self._forget_audit()
        self.records = store.read_all(self.doc)
        mine = self.records.get(self.me) or store.empty_record(self.me)
        self.saved = copy.deepcopy(mine)
        self.work = copy.deepcopy(mine)
        self.dirty = False
        self.recompute()
        self._flt_load()

    def _auto_filters(self):
        """Add a filter for each category new to the model and save them
        right away (they are the default, so they should not nag)."""
        first_merge = not self.work.get('merged_map') and bool(self.effective)
        try:
            merged = self._flt_merge_mapping()
            added = self._flt_auto_add()
        except Exception:
            return
        if not (added or merged or first_merge):
            return
        notes = []
        if merged:
            notes.append(u'Turned your category mapping into workset filters ({} changed).'.format(
                plural(merged, 'filter')))
        if added:
            notes.append(u'Added {} for the categories used in this model.'.format(
                plural(added, 'workset filter')))
        note = u' '.join(notes)
        try:
            self._write_work('Add category filters')
            self.reload_model_data()
        except Exception:
            self.dirty = True
            note += u' Not saved yet.'
        self._startup_note = note

    def recompute(self):
        records = dict(self.records)
        records[self.me] = self.work
        effective, sources, conflicts = store.merge_mappings(records, self.me)
        self.effective = effective
        self.sources = sources
        self.conflicts = conflicts
        self.claims = store.claim_table(records)

    def refresh_all(self):
        self._header()
        self.fill_ws_grid()
        self._flt_buttons()
        self.fill_activity()

    def _header(self):
        doc = self.doc
        if common.is_cloud(doc):
            kind = 'Cloud model'
        elif not doc.IsWorkshared:
            kind = 'Not workshared'
        else:
            kind = 'Local copy'
            try:
                from Autodesk.Revit.DB import ModelPathUtils
                central = ModelPathUtils.ConvertModelPathToUserVisiblePath(
                    doc.GetWorksharingCentralModelPath())
                if central and doc.PathName and \
                        central.lower().replace('/', '\\') == doc.PathName.lower().replace('/', '\\'):
                    kind = 'Central model (open a local copy to work)'
            except Exception:
                pass
        # two lines so the sidebar never cuts the kind off
        self.txtModel.Text = u'{}\n{}'.format(doc.Title, kind)
        self.txtModel.ToolTip = u'{}  ·  {}'.format(doc.PathName or doc.Title, kind)
        self.txtUser.Text = self.me or '?'
        running = common.watcher_running()
        live = common.is_live() and running
        if live:
            self.txtLive.Text = 'Live'
            self.txtLiveHint.Text = 'Sorting new elements'
        elif running:
            self.txtLive.Text = 'Paused'
            self.txtLiveHint.Text = 'Turned off on the ribbon'
        else:
            self.txtLive.Text = 'Not running'
            self.txtLiveHint.Text = 'Restart Revit to start it'
        self.dotLive.SetResourceReference(self.dotLive.FillProperty,
                                          'Good' if live else ('Muted' if running else 'Danger'))
        name = '-'
        if doc.IsWorkshared:
            ws = core.workset_by_id(doc, core.active_workset_id(doc))
            if ws is not None:
                name = ws.Name
        self.txtActive.Text = name

    def ws_name(self, ws_id):
        ws = core.workset_by_id(self.doc, ws_id)
        return ws.Name if ws is not None else 'workset #{} (deleted)'.format(ws_id)

    def _my_claim(self, ws_id):
        return (self.work.get('claims') or {}).get(str(ws_id))

    # ------------------------------------------------------------------
    # Worksets page
    # ------------------------------------------------------------------
    def fill_ws_grid(self):
        if not common.eligible(self.doc):
            return
        keep = set(r.id for r in self.gridWs.SelectedItems)
        chips = dict((k, (self.colors[b], self.colors[f])) for k, (b, f) in CHIPS.items())
        active = core.active_workset_id(self.doc)
        # the active workset can change outside this window: keep the sidebar in step
        try:
            self.txtActive.Text = self.ws_name(active)
        except Exception:
            pass
        mapped = {}
        for cat, ws in self.effective.items():
            mapped[ws] = mapped.get(ws, 0) + 1
        found = self._get_audit()
        # the same count the Review window shows: elements a person works
        # with, not sketch lines or other Revit internals
        if getattr(self, '_listable', None) is None:
            self._listable = core.listable_filter(self.doc)
        totals = self._cached('ws_counts', lambda: imm_ws_view.workset_counts(self.doc, self._listable))
        rows = []
        for ws in core.user_worksets(self.doc):
            wid = ws.Id.IntegerValue
            status, claimers, open_share = store.ws_status(self.claims, wid, self.me)
            row = Row()
            row.id = wid
            row.ws = ws
            row.name = ws.Name
            row.is_active = wid == active
            row.active_vis = VISIBLE if row.is_active else HIDDEN
            row.status = status
            row.claimers = claimers
            row.open_share = open_share
            names = ['You' if c == self.me else c for c in claimers]
            if not names:
                row.claim_text = ''
            else:
                row.claim_text = ', '.join(names)
                if open_share and status != store.STATUS_MINE:
                    row.claim_text += u'  \u00b7  shared'
            bg, fg = chips[status]
            if not names:
                bg = 'Transparent'
            row.claim_bg = self.brush(bg)
            row.claim_fg = self.brush(fg)
            if not ws.Owner:
                row.owner = ''
            elif ws.Owner == self.me:
                row.owner = 'You'
            else:
                row.owner = ws.Owner
            row.elements_n = totals.get(wid, 0)
            row.elements = str(row.elements_n)
            bad, ok = found.counts(wid) if found is not None else (0, 0)
            row.bad_n, row.ok_n = bad, ok
            row.bad_text = u' ({})'.format(bad) if bad else u''
            row.ok_text = u' ({})'.format(ok) if ok else u''
            tips = [u'{} on this workset.'.format(n_elements(row.elements_n))]
            if bad:
                tips.append(u'{} {} elsewhere by a workset filter (red).'.format(
                    n_elements(bad), 'is sent' if bad == 1 else 'are sent'))
            if ok:
                tips.append(u'{} approved to stay here (green).'.format(n_elements(ok)))
            if bad or ok:
                tips.append(u'Review shows them.')
            row.count_tip = u'\n'.join(tips)
            row.mapped_n = mapped.get(wid, 0)
            row.tip = self._ws_tip(row)
            rows.append(row)
        rows.sort(key=lambda r: r.name.lower())
        self.all_ws_rows = rows
        search = (self.tbWsSearch.Text or '').strip().lower()
        shown = [r for r in rows if not search or search in r.name.lower()]
        self.ws_rows = shown
        self.filling = True
        try:
            self.gridWs.ItemsSource = shown
            for r in shown:
                if r.id in keep:
                    self.gridWs.SelectedItems.Add(r)
        finally:
            self.filling = False
        self.update_ws_detail()

    def selected_ws(self):
        return [r for r in self.gridWs.SelectedItems]

    def update_ws_detail(self):
        """Enable the buttons in the action column (like Revit's Worksets
        dialog: every button is always there, greyed when it does not apply)."""
        if self.filling:
            return
        rows = self.selected_ws()
        single = len(rows) == 1
        some = bool(rows)
        row = rows[0] if single else None
        mine = [self._my_claim(r.id) for r in rows]
        self.btnClaim.IsEnabled = some and any(m != store.CLAIM_PRIVATE for m in mine)
        self.btnShare.IsEnabled = some and any(m != store.CLAIM_SHARED for m in mine)
        self.btnUnclaim.IsEnabled = some and any(mine)
        self.btnRename.IsEnabled = single
        self.btnShow3D.IsEnabled = single and row.elements_n > 0
        self.btnDelete.IsEnabled = single
        self.btnActive.IsEnabled = single and not row.is_active and not core.owned_by_other(row.ws, self.me)
        free = [r for r in rows if not core.owned_by_other(r.ws, self.me) and r.ws.Owner != self.me]
        self.btnEditable.IsEnabled = bool(free)
        # what a greyed button means, on hover
        if single and row.is_active:
            self.btnActive.ToolTip = 'It is already your active workset.'
        elif single and core.owned_by_other(row.ws, self.me):
            self.btnActive.ToolTip = u'{} has it checked out.'.format(row.ws.Owner)
        else:
            self.btnActive.ToolTip = 'New elements are created on the active workset.'
        if some and not free:
            self.btnEditable.ToolTip = ('You already have it checked out.' if all(
                r.ws.Owner == self.me for r in rows) else 'Someone else has it checked out.')
        else:
            self.btnEditable.ToolTip = ('Check it out to you, so nobody else can change it '
                                        'until you relinquish it.')

    # elements on the wrong workset ------------------------------------
    def _audit_key(self):
        try:
            return json.dumps([[wsf.signature(f), f.get('ws')] for f in self.filters
                               if f.get('ws') is not None])
        except Exception:
            return None

    def _get_audit(self):
        key = self._audit_key()
        if self._audit is not None and key == self._audit_sig:
            return self._audit
        try:
            self._audit = self._cached('audit', lambda: audit.scan(
                self.doc, wsf.compile_all(self.filters, doc=self.doc), audit.merge_approvals(self.records)), key)
        except Exception:
            self._audit = None
        self._audit_sig = key
        return self._audit

    def _forget_audit(self):
        self._audit = None
        self._audit_sig = None
        # our own change: read again, whether or not the watcher counted it yet
        cache = getattr(self.watcher, 'ui_cache', None)
        if cache:
            for key in list(cache.keys()):
                if key[0] == self.doc_key and key[1] in ('rv_audit', 'ws_counts'):
                    cache.pop(key, None)

    # actions that happen in Revit after this window closes -------------
    def _close_then(self, action):
        if self.modeless:
            # nothing to close for: Revit is usable with the window open
            def run():
                text = action(self.uiapp)
                if text:
                    self.status(text)
            self._safe(run)
            return

        def go():
            self.after_close = action
            # changes waiting on By category: closing asks about them first
            self.allow_close = not self.cat_has_edits()
            self.Close()
        if self.dirty:
            def save_go():
                self._write_work('Save workset filters')
                go()
            self.bar('Your filter changes are not saved.', yes=save_go, yes_text='Save and continue',
                     alt=go, alt_text='Discard', no_text='Cancel')
            return
        go()

    def on_show_3d(self, sender, args):
        row = self._one_ws()
        if row is None:
            return
        wid = row.id

        def action(uiapp):
            import imm_ws_view
            return imm_ws_view.show_workset_in_3d(uiapp, wid)
        self._close_then(action)

    def on_review(self, sender, args):
        rows = self.selected_ws()
        self.show_review(rows[0].id if len(rows) == 1 else ALL_WS)

    def _ws_tip(self, row):
        ws = row.ws
        bits = [n_elements(row.elements_n)]
        n_flt = len([f for f in self.filters if f.get('ws') == row.id])
        if n_flt:
            bits.append('{} {} elements here'.format(plural(n_flt, 'filter'),
                                                     'sends' if n_flt == 1 else 'send'))
        lines = [row.name, u'  \u00b7  '.join(bits)]
        if not ws.Owner:
            lines.append('Nobody has it checked out.')
        elif ws.Owner == self.me:
            lines.append('You have it checked out (editable).')
        else:
            lines.append(u'{} has it checked out.'.format(ws.Owner))
        lines.append('{} in new views by default.'.format(
            'Visible' if ws.IsVisibleByDefault else 'Hidden'))
        lines.append(self._claim_sentence(row))
        return '\n'.join(lines)

    def _claim_sentence(self, row):
        mine = self._my_claim(row.id)
        others = [c for c in row.claimers if c != self.me]
        if not row.claimers:
            return 'Nobody has claimed it.'
        if mine == store.CLAIM_PRIVATE and not others:
            return 'Claimed by you. Teammates get a notice if they place elements on it.'
        if mine == store.CLAIM_SHARED and not others:
            return 'Claimed by you as shared: teammates may work on it without a warning.'
        if mine and others:
            return 'Shared between you and {}.'.format(', '.join(others))
        if row.open_share:
            return 'Claimed by {} and open to share.'.format(', '.join(others))
        return 'Claimed by {}. You get a notice if you place elements on it.'.format(', '.join(others))

    def _one_ws(self):
        rows = self.selected_ws()
        if len(rows) != 1:
            self.bar('Select one workset first.', kind='info')
            return None
        return rows[0]

    def on_refresh(self, sender, args):
        if self.dirty:
            self.bar('Refreshing drops your unsaved filter changes.',
                     yes=self._do_refresh, yes_text='Refresh', no_text='Cancel')
            return
        self._safe(self._do_refresh)

    def _do_refresh(self):
        if getattr(self.watcher, 'ui_cache', None):
            self.watcher.ui_cache.clear()     # read everything again, not from the cache
        self.counts = core.category_counts(self.doc, self.categories)
        self._types_loaded = False
        self.reload_model_data()
        self.refresh_all()
        if self._page() == 3:
            self._flt_page_shown()
        if self._page() == 4:
            self._rv_load(self.rv_ws)
        else:
            self.rv_stale = True
        if self._page() == 5:
            self._cat_load()          # changes waiting for Apply stay
        else:
            self.cat_stale = True
        self.status('Refreshed.')

    # name panel (new / rename)
    def on_new(self, sender, args):
        self.show_page(0)
        self.name_mode = 'new'
        self.txtNameLabel.Text = 'New workset'
        self.btnNameOk.Content = 'Create'
        self.pnlNewOpts.Visibility = VISIBLE
        opts = self._new_ws_opts()
        self.chkVisibleNew.IsChecked = opts['visible']
        self.chkActiveNew.IsChecked = opts['active']
        self.chkClaimNew.IsChecked = opts['claim']
        self.chkRelinquishNew.IsChecked = opts['relinquish']
        self.tbName.Text = ''
        self.pnlName.Visibility = VISIBLE
        self.tbName.Focus()

    def _new_ws_opts(self):
        opts = dict(common.DEFAULT_SETTINGS['new_ws'])
        saved = common.load_settings().get('new_ws')
        if isinstance(saved, dict):
            opts.update(dict((k, bool(v)) for k, v in saved.items() if k in opts))
        return opts

    def _save_new_ws_opts(self, opts):
        settings = common.load_settings()
        settings['new_ws'] = opts
        common.save_settings(settings)

    def on_rename(self, sender, args):
        row = self._one_ws()
        if row is None:
            return
        self.name_mode = 'rename'
        self.name_target = row
        self.txtNameLabel.Text = 'Rename to'
        self.btnNameOk.Content = 'Rename'
        self.pnlNewOpts.Visibility = HIDDEN
        self.tbName.Text = row.name
        self.pnlName.Visibility = VISIBLE
        self.tbName.Focus()
        self.tbName.SelectAll()

    def on_name_cancel(self, sender, args):
        self.pnlName.Visibility = HIDDEN

    def on_name_key(self, sender, args):
        key = str(args.Key)
        if key in ('Return', 'Enter'):
            args.Handled = True
            self.on_name_ok(None, None)
        elif key == 'Escape':
            args.Handled = True
            self.on_name_cancel(None, None)

    def on_name_ok(self, sender, args):
        name = (self.tbName.Text or '').strip()

        def work():
            if self.name_mode == 'new':
                opts = {'visible': bool(self.chkVisibleNew.IsChecked),
                        'active': bool(self.chkActiveNew.IsChecked),
                        'claim': bool(self.chkClaimNew.IsChecked),
                        'relinquish': bool(self.chkRelinquishNew.IsChecked)}
                self._save_new_ws_opts(opts)
                ws = core.create_workset(self.doc, name, visible=opts['visible'])
                wid = ws.Id.IntegerValue
                done = [u'Created "{}"'.format(name)]
                if opts['claim']:
                    self._write_claims({str(wid): store.CLAIM_PRIVATE})
                if opts['active']:
                    core.set_active(self.doc, wid)
                    done.append('made active')
                note = u' Sync so the team gets it.'
                if opts['relinquish']:
                    try:
                        core.relinquish_worksets(self.doc, [wid], self.me)
                        done.append('relinquished')
                    except Exception as ex:
                        note = u' Not relinquished: {} Sync, then use Relinquish all.'.format(_sentence(ex))
                self.status(u', '.join(done) + u'.' + note)
                self._header()
            else:
                old = self.name_target.name
                core.rename_workset(self.doc, self.name_target.id, name)
                self.status('Renamed "{}" to "{}".'.format(old, name))
            self.pnlName.Visibility = HIDDEN
            self._reload_keep_work()
        self._safe(work)

    def _reload_keep_work(self):
        """Re-read the model but keep unsaved mapping edits."""
        work, dirty = self.work, self.dirty
        self.reload_model_data()
        if dirty:
            self.work, self.dirty = work, True
            self.recompute()
        self.refresh_all()

    # delete
    def _move_enabled(self, enabled):
        self.cbMoveTo.IsEnabled = enabled

    def on_delete(self, sender, args):
        row = self._one_ws()
        if row is None:
            return
        others = [r for r in self.all_ws_rows if r.id != row.id]
        if not others:
            self.bar('A model needs at least one user workset.', kind='info')
            return
        self.cbMoveTo.ItemsSource = [r.name for r in others]
        self.cbMoveTo.SelectedIndex = 0
        self.chkDeleteElements.IsChecked = False
        self._move_enabled(True)
        self.delete_target = row
        self.delete_others = others
        text = u'Delete "{}"? It holds {}.'.format(row.name, n_elements(row.elements_n))
        self.bar(text, yes=self._do_delete, yes_text='Delete', no_text='Cancel', extra=True,
                 kind='danger', destructive=True)

    def _do_delete(self):
        row = self.delete_target
        move_to = None
        if not self.chkDeleteElements.IsChecked:
            index = self.cbMoveTo.SelectedIndex
            if index < 0:
                raise Exception('Pick the workset that receives the elements.')
            move_to = self.delete_others[index].id
        core.delete_workset(self.doc, row.id, move_to)
        changed = False
        for cat, ws in list(self.work['mapping'].items()):
            if ws == row.id:
                if move_to is not None:
                    self.work['mapping'][cat] = move_to
                else:
                    del self.work['mapping'][cat]
                changed = True
        for f in self.filters:
            if f.get('ws') == row.id:
                f['ws'] = move_to   # follow the elements, or wait for a new workset
                self._flt_stamp(f)
                changed = True
        self.work['filters'] = self.filters
        # claims live outside _write_work: drop ours on the deleted workset
        if str(row.id) in (store.read_user(self.doc, self.me).get('claims') or {}):
            self._write_claims({str(row.id): None})
        if changed:
            self._write_work('Update after delete')
        self.status('Deleted "{}".'.format(row.name))
        self.reload_model_data()
        self.refresh_all()

    # active / editable
    def on_set_active(self, sender, args):
        row = self._one_ws()
        if row is None:
            return

        def work():
            if core.owned_by_other(row.ws, self.me):
                raise Exception('"{}" is checked out by {}. Ask them to relinquish it first.'
                                .format(row.name, row.ws.Owner))
            core.set_active(self.doc, row.id)
            self.status('Your active workset is now "{}".'.format(row.name))
            self._header()
            self.fill_ws_grid()
        self._safe(work)

    def on_editable(self, sender, args):
        rows = self.selected_ws()
        if not rows:
            return

        def work():
            try:
                got = core.checkout(self.doc, [r.id for r in rows])
            except Exception as ex:
                raise Exception(u'Nothing was checked out. {}'.format(_sentence(ex)))
            missed = [r.name for r in rows if r.id not in got]
            if missed:
                self.bar(u'Not checked out: {}. Someone else has it, or the central model '
                         u'could not be reached.'.format(', '.join(missed)), kind='danger')
            self.status(u'{} now editable by you.'.format(plural(len(got), 'workset') + (' is' if len(got) == 1 else ' are')))
            self.fill_ws_grid()
        self._safe(work)

    # sync / relinquish (sidebar)
    def on_sync(self, sender, args):
        def work():
            self._progress('Synchronizing with central...')
            if self.dirty:
                self._write_work('Save workset filters')
            try:
                core.sync(self.doc, 'IMM Workset Manager')
            except Exception as ex:
                self.status('Not synchronized.')
                self._to_front()
                reason = _sentence(ex)
                check = u'Try again' if 'reach the central' in reason else \
                    u'Check that the central model is reachable, then try again'
                raise Exception(u'Sync did not finish: {} {}, or use Revit\'s own Synchronize '
                                u'with Central.'.format(reason, check))
            self.reload_model_data()
            self.refresh_all()
            self.status('Synchronized. Your worksets stay checked out to you.')
            self._to_front()
        self._safe(work)

    def on_relinquish(self, sender, args):
        owned = core.owned_by_me(self.doc, self.me)
        if owned:
            names = ', '.join(w.Name for w in owned[:6]) + (' ...' if len(owned) > 6 else '')
            text = u'Relinquish {} you have checked out ({})?'.format(plural(len(owned), 'workset'), names)
        else:
            text = u'Relinquish everything you have checked out in this model?'
        text += u' Syncing first keeps your changes.'
        self.bar(text, yes=self._sync_relinquish_sync, yes_text=u'Sync, relinquish, sync',
                 alt=self._relinquish_only, alt_text='Relinquish only', no_text='Cancel', kind='info')

    def _sync_relinquish_sync(self):
        if self.dirty:
            self._write_work('Save workset filters')
        self._progress('Step 1 of 3: synchronizing...')
        try:
            core.sync(self.doc, 'IMM: before relinquish')
        except Exception as ex:
            self.status('Not synchronized.')
            self._to_front()
            raise Exception(u'The first sync failed, so nothing was relinquished. {}'.format(_sentence(ex)))
        self._progress('Step 2 of 3: relinquishing...')
        core.relinquish_all(self.doc)
        self._progress('Step 3 of 3: synchronizing...')
        core.sync(self.doc, 'IMM: after relinquish')
        self.reload_model_data()
        self.refresh_all()
        self.status('Synchronized and relinquished everything you had.')
        self._to_front()

    def _relinquish_only(self):
        try:
            core.relinquish_all(self.doc)
        except Exception as ex:
            raise Exception(u'Nothing was relinquished. {}'.format(_sentence(ex)))
        self._reload_keep_work()
        self.status('Relinquished everything you had checked out.')

    # claims
    def _write_claims(self, changes):
        record = store.read_user(self.doc, self.me)
        for ws, kind in changes.items():
            if kind is None:
                record['claims'].pop(str(ws), None)
            else:
                record['claims'][str(ws)] = kind
        core.run_in_transaction(self.doc, 'Claim worksets',
                                lambda: store.write_user(self.doc, self.me, record))
        common.mapping_changed()
        # keep the working copy in step without losing unsaved mapping edits
        self.work['claims'] = copy.deepcopy(record['claims'])
        self.saved['claims'] = copy.deepcopy(record['claims'])

    def _claim(self, kind):
        rows = self.selected_ws()
        if not rows:
            return

        def work():
            taken = [r.name for r in rows if r.status == store.STATUS_OTHERS]
            self._write_claims(dict((str(r.id), kind) for r in rows))
            note = ''
            if kind == store.CLAIM_PRIVATE and common.load_settings().get('checkout_on_claim'):
                try:
                    got = core.checkout(self.doc, [r.id for r in rows])
                    note = ' {} checked out to you.'.format(len(got))
                except Exception as ex:
                    note = u' Not checked out: {}'.format(_sentence(ex))
            self._reload_keep_work()
            label = 'mine' if kind == store.CLAIM_PRIVATE else 'shared'
            self.status(u'{} claimed as {}.{} Sync so the team sees it.'
                        .format(plural(len(rows), 'workset'), label, note))
            if taken:
                self.bar(u'Also claimed by someone else: {}. Both claims show as shared.'.format(
                    ', '.join(taken)), kind='info')
        self._safe(work)

    def on_claim(self, sender, args):
        self._claim(store.CLAIM_PRIVATE)

    def on_share(self, sender, args):
        self._claim(store.CLAIM_SHARED)

    def on_unclaim(self, sender, args):
        rows = self.selected_ws()
        if not rows:
            return

        def work():
            self._write_claims(dict((str(r.id), None) for r in rows))
            self._reload_keep_work()
            self.status(u'Removed your claim on {}.'.format(plural(len(rows), 'workset')))
        self._safe(work)

    # ------------------------------------------------------------------
    # filters and templates
    # ------------------------------------------------------------------
    def _ensure_types(self):
        """Family types, read only when an old category mapping or template
        names one (slow on big models, so not on every open)."""
        if not self._types_loaded:
            self.types_by_cat, self.types = core.type_inventory(self.doc, self.categories, self.counts)
            self._types_loaded = True

    def _changed(self, message=None):
        self.dirty = True
        self.recompute()
        self.fill_ws_grid()
        self._flt_buttons()
        if message:
            self.status(message + ' Not saved yet.')

    def _write_work(self, name):
        work = copy.deepcopy(self.work)

        def write():
            latest = store.read_user(self.doc, self.me)
            latest['mapping'] = work['mapping']
            latest['never'] = work['never']
            latest['acked'] = work['acked']
            latest['filters'] = work.get('filters') or []
            latest['gone'] = work.get('gone') or {}
            latest['auto_seen'] = work.get('auto_seen') or []
            latest['merged_map'] = work.get('merged_map') or latest.get('merged_map') or ''
            store.write_user(self.doc, self.me, latest)
        core.run_in_transaction(self.doc, name, write)
        common.mapping_changed()
        self.dirty = False

    def on_save_map(self, sender, args):
        def work():
            self._write_work('Save workset filters')
            self.reload_model_data()
            self.refresh_all()
            if self._page() == 3:
                self._flt_page_shown()
            self.rv_stale = True
            self.status('Filters saved. Sync to share them with the team.')
        self._safe(work)

    def on_revert_map(self, sender, args):
        self.reload_model_data()
        self.fill_ws_grid()
        if self._page() == 3:
            self._flt_page_shown()
        self._flt_buttons()
        self.status('Changes reverted.')

    # templates
    def on_export(self, sender, args):
        path = forms.save_file(file_ext='json', default_name='IMM workset filters')
        if not path:
            return
        data = {'format': TEMPLATE_FORMAT, 'v': 3, 'mapping': [], 'never': [],
                'filters': self._flt_export_items()}
        with open(path, 'w') as f:
            json.dump(data, f, indent=1)
        self.status(u'Exported {} to {}'.format(plural(len(data['filters']), 'filter'), path))

    def on_import(self, sender, args):
        path = forms.pick_file(file_ext='json')
        if not path:
            return
        try:
            with open(path, 'r') as f:
                data = json.load(f)
            items = data.get('mapping') or []
            flt_items = data.get('filters') or []
        except Exception:
            self.bar('That file is not an IMM workset template.', kind='danger')
            return
        self._ensure_types()
        by_bic = dict((info.bic, key) for key, info in self.categories.items())
        by_name = dict((info.name.lower(), key) for key, info in self.categories.items())
        plan = []
        missing = set()
        for item in items:
            key = by_bic.get(item.get('bic')) or by_name.get((item.get('category') or '').lower())
            if key is None:
                continue
            type_label = (item.get('type') or '').strip().lower()
            if type_label:
                # a type rule: find the type with the same label in this model
                match = [t.key for t in self.types_by_cat.get(key, [])
                         if t.label.strip().lower() == type_label]
                if not match:
                    continue
                key = match[0]
            name = (item.get('workset') or '').strip()
            if not name:
                continue
            plan.append((key, name))
            if core.workset_by_name(self.doc, name) is None:
                missing.add(name)
        never = [by_bic[b] for b in data.get('never') or [] if b in by_bic]
        for name in self._flt_import_worksets(flt_items):
            if core.workset_by_name(self.doc, name) is None:
                missing.add(name)
        self.import_plan = (plan, never, flt_items)
        if missing:
            names = sorted(missing)
            self.bar(u'The template uses {} that this model does not have: {}.'.format(
                plural(len(names), 'workset'), ', '.join(names[:8]) + (' ...' if len(names) > 8 else '')),
                yes=lambda: self._apply_import(True), yes_text='Create them',
                alt=lambda: self._apply_import(False), alt_text='Skip them', no_text='Cancel', kind='info')
        else:
            self._safe(self._apply_import, False)

    def _apply_import(self, create_missing):
        plan, never, flt_items = self.import_plan
        created = 0
        if create_missing:
            for name in sorted(set(n for k, n in plan) | self._flt_import_worksets(flt_items)):
                if core.workset_by_name(self.doc, name) is None:
                    core.create_workset(self.doc, name)
                    created += 1
        # filters first, then an older template's category mapping becomes filters too
        n_flt = self._flt_import(flt_items)
        pairs = []
        for key, name in plan:
            ws = core.workset_by_name(self.doc, name)
            if ws is not None:
                pairs.append((key, ws.Id.IntegerValue))
        n_map = self._flt_from_mapping(pairs, overwrite=True) if pairs else 0
        self._flt_renumber()
        self._flt_dirty()
        self._changed(u'Template: {} added or updated, {} created.'.format(
            plural(n_flt + n_map, 'filter'), plural(created, 'workset')))
        if self._page() == 3:
            self._flt_page_shown()

    # ------------------------------------------------------------------
    # Activity page
    # ------------------------------------------------------------------
    def fill_activity(self, extra=None):
        rows = []
        for item in common.read_activity():
            row = Row()
            row.t = item.get('t') or ''
            row.when = common.local_time_text(row.t)
            row.who = 'You' if item.get('kind') in ('moved', 'blocked') else ''
            row.what = fix_plurals(item.get('text') or '')
            row.model = item.get('model') or ''
            rows.append(row)
        mine_ws = set(store.my_worksets(self.claims, self.me))
        for user, rec in self.records.items():
            for item in rec.get('activity') or []:
                try:
                    ws = int(item.get('ws'))
                except Exception:
                    continue
                if user != self.me and ws not in mine_ws:
                    continue
                row = Row()
                row.t = item.get('t') or ''
                row.when = common.local_time_text(row.t)
                row.who = 'You' if user == self.me else user
                verb = 'placed' if item.get('k') == 'add' else 'changed'
                row.what = u'{} {} on "{}"'.format(verb, n_elements(item.get('n')), self.ws_name(ws))
                row.model = self.doc.Title
                rows.append(row)
        rows.extend(extra or [])
        rows.sort(key=lambda r: r.t, reverse=True)
        self.gridAct.ItemsSource = rows

    def on_act_clear(self, sender, args):
        common.clear_activity()
        self.fill_activity()
        self.status('Log cleared.')

    def on_scan(self, sender, args):
        """Who else last saved elements on my worksets. Revit keeps only the
        name of the last person to sync a change, with no date, and a copied
        or detached model keeps the names from the model it came from; so the
        rows say so, and only someone who has something borrowed right now is
        known to be in the model."""
        def work():
            mine = store.my_worksets(self.claims, self.me)
            if not mine:
                raise Exception('You have not claimed any worksets yet. Claim them on the '
                                'Worksets page first.')
            found = {}
            here = set()          # people with something checked out now
            looked = 0
            for ws in FilteredWorksetCollector(self.doc).OfKind(WorksetKind.UserWorkset):
                if ws.Owner:
                    here.add(ws.Owner)
            for wid in mine:
                flt = ElementWorksetFilter(WorksetId(int(wid)), False)
                collector = FilteredElementCollector(self.doc).WherePasses(flt) \
                    .WhereElementIsNotElementType()
                for index, el in enumerate(collector):
                    if index >= 5000:
                        break
                    looked += 1
                    try:
                        info = WorksharingUtils.GetWorksharingTooltipInfo(self.doc, el.Id)
                    except Exception:
                        continue
                    if info.Owner:
                        here.add(info.Owner)
                    who = info.LastChangedBy
                    if who and who != self.me:
                        found[(who, wid)] = found.get((who, wid), 0) + 1
            extra = []
            for (who, wid), n in found.items():
                row = Row()
                row.t = '9999'
                row.when = 'No date'
                row.who = who
                row.what = u'last saved {} on "{}"'.format(n_elements(n), self.ws_name(wid))
                if who in here:
                    row.what += u' · has items checked out now'
                row.model = self.doc.Title
                extra.append(row)
            self.fill_activity(extra)
            if found:
                self.status('Checked {} on your worksets. {} were last saved by someone else. '
                            'Revit keeps the name, not the date; a copied or detached model '
                            'keeps the names from before.'.format(
                                n_elements(looked), sum(found.values())))
            else:
                self.status('Checked {} on your worksets. Nobody else last saved any of '
                            'them.'.format(n_elements(looked)))
        self._safe(work)

    # ------------------------------------------------------------------
    # closing
    # ------------------------------------------------------------------
    def on_closing(self, sender, args):
        if self.allow_close:
            return
        if self.dirty:
            args.Cancel = True
            if self._page() != 3:
                self.show_page(3)
            self.bar('Your filter changes are not saved.',
                     yes=self._save_and_close, yes_text='Save and close',
                     alt=self._discard_and_close, alt_text='Discard', no_text='Cancel')
        elif self.cat_has_edits():
            args.Cancel = True
            if self._page() != 5:
                self.show_page(5)
            self.bar('Your workset changes are not applied.',
                     yes=self._apply_and_close, yes_text='Apply and close',
                     alt=self._drop_and_close, alt_text='Discard', no_text='Cancel')

    def _save_and_close(self):
        self._write_work('Save workset filters')
        self.Close()        # asks next about changes not applied on By category

    def _discard_and_close(self):
        self.dirty = False
        self.Close()

    def _apply_and_close(self):
        self._cat_apply()
        self.allow_close = True
        self.Close()

    def _drop_and_close(self):
        self.cat_pending = {}
        self.allow_close = True
        self.Close()


def open_manager(uiapp, start_tab=0, review_ws=None):
    """The ribbon buttons: open the Manager in the watcher (it stays open
    while you work in Revit), or modal when the watcher is not running.
    start_tab 4 is the Review page, on review_ws (None: the worst workset)."""
    action = common.shared_get('OPEN_WS_MANAGER')
    if action is not None and common.watcher_running():
        action.Invoke(int(start_tab), -1 if review_ws is None else int(review_ws))
        return
    show(uiapp, start_tab, review_ws)


def show(uiapp, start_tab=0, review_ws=None):
    window = ManagerWindow(uiapp, start_tab, review_ws=review_ws)
    window.ShowDialog()
    action = window.after_close
    if action is not None:
        try:
            action(uiapp)
        except Exception as ex:
            forms.alert(_sentence(ex), title='IMM Workset Manager')
