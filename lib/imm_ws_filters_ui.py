# -*- coding: utf-8 -*-
"""IMM Worksets: the "Workset filters" page of the Manager.

Laid out and behaving like Revit's Filters dialog: the filter list with
New / Duplicate / Rename / Delete under it, the Categories pane with
"Filter list", "Hide unchecked categories", Check all / Check none, and the
Filter rules pane with AND / OR sets, Add rule, Add set and the same
operators Revit offers for each kind of parameter. On top of that each
filter has a workset, and the list order decides which filter wins.

Mixed into ManagerWindow (imm_ws_manager.py).
"""
import copy

import clr
clr.AddReference('PresentationFramework')
clr.AddReference('PresentationCore')
clr.AddReference('WindowsBase')
from System.Windows import (FontStyles, FontWeights, GridLength, GridUnitType, HorizontalAlignment,
                            TextTrimming, TextWrapping, Thickness, VerticalAlignment,
                            Visibility, CornerRadius)
from System.Windows.Documents import Run
from System.Windows.Controls import (Border, Button, CheckBox, ColumnDefinition, ComboBox,
                                     Dock, DockPanel, Grid, ListBoxItem, Orientation,
                                     StackPanel, TextBlock, TextBox)
from System import Action, Environment
from System.Windows.Input import Key, Keyboard

import imm_ws_audit as audit
import imm_ws_common as common
import imm_ws_core as core
import imm_ws_filters as wsf
import imm_ws_store as store

VISIBLE = Visibility.Visible
HIDDEN = Visibility.Collapsed

NONE_PARAM = '(none)'
ALL_DISCIPLINES = 'All disciplines'


def _plural(n, word):
    return u'{} {}{}'.format(n, word, '' if n == 1 else 's')


class FiltersPage(object):
    """Everything for the Workset filters page. Expects the ManagerWindow
    attributes doc, me, work, records, categories, dirty, status(), bar(),
    _safe(), _write_work() and the named controls from the XAML."""

    # ------------------------------------------------------------------
    # setup
    # ------------------------------------------------------------------
    def _flt_init(self):
        self.filters = []
        self.flt_sel = None
        self._flt_params = {}
        self._flt_values = {}
        self._flt_boxes = []
        self._flt_built = False
        self._flt_filling = False
        self._flt_name_mode = None
        self._flt_ws_ids = [None]
        self._flt_sugg = {}
        self._flt_count_cache = {}
        self._flt_profiles = None
        self._flt_edit_id = None     # the filter open for editing; the others are previews
        self._flt_edit_btns = {}
        self._flt_name_cells = {}    # {filter id: (row, name TextBlock)} for renaming in place
        self._flt_renaming = None    # (filter id, TextBox) while a name is being edited
        self._flt_type_cache = {}    # {category id: [TypeRow]}
        self._flt_type_rows = []     # (ListBoxItem, CheckBox or None) in the Types list
        pairs = [
            ('btnFltNew', self.on_flt_new), ('btnFltDup', self.on_flt_dup),
            ('btnFltRename', self.on_flt_rename), ('btnFltDelete', self.on_flt_delete),
            ('btnFltUp', lambda s, e: self._flt_move(-1)),
            ('btnFltDown', lambda s, e: self._flt_move(1)),
            ('btnNewWsOk', lambda s, e: self._new_ws_create()),
            ('btnNewWsCancel', lambda s, e: self._new_ws_hide()),
            ('btnTypesOk', self.on_types_ok),
            ('btnTypeAll', lambda s, e: self._types_check_visible(True)),
            ('btnTypeNone', lambda s, e: self._types_check_visible(False)),
            ('btnTypeClear', lambda s, e: self._clear_box(self.tbTypeSearch)),
            ('btnFltAll', lambda s, e: self._flt_check_visible(True)),
            ('btnFltNone', lambda s, e: self._flt_check_visible(False)),
            ('btnSaveFlt', self.on_save_map), ('btnRevertFlt', self.on_revert_map),
            ('btnFltApplyAll', self.on_flt_apply_all),
            ('btnFltUseSuggest', lambda s, e: self._flt_use_suggestion(self.flt_sel)),
            ('btnFltUseAll', self.on_flt_use_all),
            ('btnFltMoveThis', lambda s, e: self.on_flt_apply_all(s, e, only=self.flt_sel)),
        ]
        for name, handler in pairs:
            getattr(self, name).Click += handler
        self.navFlt.Checked += lambda s, e: self.show_page(3)
        self.lstFlt.SelectionChanged += lambda s, e: self._flt_on_select()
        self.cbFltDisc.ItemsSource = [ALL_DISCIPLINES] + core.DISCIPLINES
        self.cbFltDisc.SelectedIndex = 0
        self.cbFltDisc.SelectionChanged += lambda s, e: self._flt_show_cats()
        self.chkFltHide.Click += lambda s, e: self._flt_show_cats()
        self.chkFltUsed.IsChecked = bool(common.load_settings().get('flt_used_only', True))
        self.chkFltUsed.Click += self.on_flt_used_click
        self.tbFltCatSearch.TextChanged += self.on_flt_cat_search
        self.btnFltCatClear.Click += lambda s, e: self._clear_box(self.tbFltCatSearch)
        self.lstFltCats.PreviewKeyDown += self.on_flt_cats_key
        self.lstFltCats.PreviewTextInput += self.on_flt_cats_letter
        self._flt_jump = (u'', 0)
        self._flt_list_jump = (u'', 0)
        self.tbFltSearch.TextChanged += self.on_flt_search
        self.btnFltClear.Click += lambda s, e: self._clear_box(self.tbFltSearch)
        self.lstFlt.PreviewTextInput += self.on_flt_list_letter
        self.cbFltWs.SelectionChanged += self.on_flt_ws_changed
        self.tbNewWs.KeyDown += self.on_new_ws_key
        self.tabFltRules.Click += lambda s, e: self._flt_set_mode(wsf.MODE_RULES)
        self.tabFltTypes.Click += lambda s, e: self._flt_set_mode(wsf.MODE_TYPES)
        self.tbTypeSearch.TextChanged += self.on_type_search
        self.chkTypeUsed.Click += lambda s, e: self._types_show()

    def _flt_load(self):
        """Filters as everybody's records say, with my unsaved work on top."""
        records = dict(self.records)
        records[self.me] = self.work
        filters = copy.deepcopy(wsf.merge_filters(records))
        # categories whose workset Revit locks (balusters, curtain panels...)
        # cannot be sorted: leave them out, and drop a filter left empty by that
        locked = core.locked_category_ids()
        kept = []
        for f in filters:
            cats = [c for c in f.get('cats') or [] if int(c) not in locked]
            if f.get('cats') and not cats:
                continue
            f['cats'] = cats
            kept.append(f)
        self.filters = kept
        self.work['filters'] = self.filters
        if not isinstance(self.work.get('gone'), dict):
            self.work['gone'] = {}
        self._flt_values = {}

    def _flt_page_shown(self):
        if not self._flt_built:
            self._flt_build_cats()
            self._flt_built = True
        self._flt_fill_ws()
        keep = self.flt_sel['id'] if self.flt_sel else None
        self.fill_flt_list(keep)

    # ------------------------------------------------------------------
    # brushes and small builders
    # ------------------------------------------------------------------
    def _res(self, el, prop, key):
        el.SetResourceReference(prop, key)
        return el

    def _text(self, text, hint=False, bold=False, size=None, mono=False):
        tb = TextBlock()
        tb.Text = text
        tb.VerticalAlignment = VerticalAlignment.Center
        tb.TextTrimming = TextTrimming.CharacterEllipsis
        self._res(tb, TextBlock.ForegroundProperty, 'Fg2' if hint else 'Fg')
        if bold:
            tb.FontWeight = FontWeights.SemiBold
        if size:
            tb.FontSize = size
        if mono:
            tb.FontFamily = self.FindResource('Mono')
        return tb

    def _button(self, text, handler, tip=None, icon=False):
        b = Button()
        b.Style = self.FindResource('BtnIcon' if icon else 'Btn')
        b.Content = text
        if not icon:
            b.Margin = Thickness(8, 0, 0, 0)
        if tip:
            b.ToolTip = tip
        b.Click += handler
        return b

    # ------------------------------------------------------------------
    # filter list
    # ------------------------------------------------------------------
    def fill_flt_list(self, keep_id=None):
        self._flt_renaming = None
        self._flt_filling = True
        try:
            self.lstFlt.Items.Clear()
            self._flt_edit_btns = {}
            self._flt_name_cells = {}
            select = None
            for i, f in enumerate(self.filters):
                item = ListBoxItem()
                item.Tag = f['id']
                item.Content = self._flt_item_view(i, f)
                item.MouseDoubleClick += self.on_flt_item_double
                self.lstFlt.Items.Add(item)
                if f['id'] == keep_id:
                    select = item
            self.txtFltNone.Visibility = HIDDEN if self.filters else VISIBLE
            self._flt_apply_search()
            if select is None and self.filters and keep_id is None:
                shown = [it for it in self.lstFlt.Items if it.Visibility == VISIBLE]
                select = shown[0] if shown else None
            self.lstFlt.SelectedItem = select
            if select is not None:
                self.lstFlt.ScrollIntoView(select)
        finally:
            self._flt_filling = False
        self._flt_on_select()

    # search and letter jump in the filter list ----------------------
    def _flt_matches(self, f, text):
        if not text:
            return True
        ws = self.ws_name(f['ws']) if f.get('ws') is not None else u''
        return text in (f.get('name') or u'').lower() or text in ws.lower()

    def _flt_apply_search(self):
        text = (self.tbFltSearch.Text or u'').strip().lower()
        shown = 0
        for i in range(self.lstFlt.Items.Count):
            item = self.lstFlt.Items[i]
            f = self._flt_by_id(item.Tag)
            on = f is not None and self._flt_matches(f, text)
            item.Visibility = VISIBLE if on else HIDDEN
            shown += 1 if on else 0
        if text and not shown:
            self.txtFltNone.Text = u'No filter has "{}" in its name or workset.'.format(text)
            self.txtFltNone.Visibility = VISIBLE
        else:
            self.txtFltNone.Text = u'No filters yet. Use New below.'
            self.txtFltNone.Visibility = HIDDEN if self.filters else VISIBLE

    def on_flt_search(self, sender, args):
        self._search_chrome(self.tbFltSearch, self.phFlt, self.btnFltClear)
        self._flt_apply_search()
        item = self.lstFlt.SelectedItem
        if item is not None and item.Visibility != VISIBLE:
            shown = [it for it in self.lstFlt.Items if it.Visibility == VISIBLE]
            self.lstFlt.SelectedItem = shown[0] if shown else None

    def on_flt_list_letter(self, sender, args):
        """In the filter list, typing jumps to the next filter starting with
        those letters (the same letter again goes on to the next one)."""
        if isinstance(args.OriginalSource, TextBox):
            return      # typing a new name
        text = args.Text or u''
        if not text.strip():
            return
        args.Handled = True
        now = Environment.TickCount
        prefix, last = self._flt_list_jump
        prefix = (prefix + text if now - last < 900 else text).lower()
        if len(prefix) > 1 and prefix == prefix[0] * len(prefix):
            prefix = prefix[0]
        self._flt_list_jump = (prefix, now)
        rows = [it for it in self.lstFlt.Items if it.Visibility == VISIBLE]
        if not rows:
            return
        start = 0
        current = self.lstFlt.SelectedItem
        for i, it in enumerate(rows):
            if it is current:
                start = i + 1 if len(prefix) == 1 else i
                break
        for it in rows[start:] + rows[:start]:
            f = self._flt_by_id(it.Tag)
            if f is not None and (f.get('name') or u'').lower().startswith(prefix):
                self.lstFlt.SelectedItem = it
                self.lstFlt.ScrollIntoView(it)
                it.Focus()
                return

    def _flt_item_view(self, index, f):
        count = self._flt_count(f)
        panel = StackPanel()
        top = DockPanel()
        num = self._text(u'{}'.format(index + 1), hint=True, size=11)
        num.Width = 18
        DockPanel.SetDock(num, Dock.Left)
        top.Children.Add(num)
        name_tb = self._text(f['name'], bold=True, hint=(count == 0))
        top.Children.Add(name_tb)
        self._flt_name_cells[f['id']] = (top, name_tb)
        panel.Children.Add(top)
        sugg = self._flt_suggestion(f) if f.get('ws') is None else None
        if f.get('ws') is not None:
            line = self._text(u'→ ' + self.ws_name(f['ws']), hint=True, size=11, mono=True)
            line.ToolTip = u'Target workset: {}'.format(self.ws_name(f['ws']))
        elif sugg:
            # say it in words: colour alone doesn't tell anyone it's only a suggestion
            line = TextBlock()
            line.TextTrimming = TextTrimming.CharacterEllipsis
            line.FontSize = 11
            lead = Run(u'suggested ')
            name = Run(u'→ {}'.format(self.ws_name(sugg[0])))
            name.FontFamily = self.FindResource('Mono')
            name.FontStyle = FontStyles.Italic
            line.Inlines.Add(lead)
            line.Inlines.Add(name)
            self._res(line, TextBlock.ForegroundProperty, 'AccentText')
        else:
            line = self._text('no workset', size=11)
            self._res(line, TextBlock.ForegroundProperty, 'WarnFg')
        line.Margin = Thickness(18, 1, 0, 0)
        panel.Children.Add(line)
        if count == 0:
            panel.Opacity = 0.6
            tip = 'This filter has no matches in the model.'
        elif count is None:
            tip = 'Could not count its matches.'
        else:
            tip = u'{} in the model {} this filter.'.format(
                _plural(count, 'element'), 'matches' if count == 1 else 'match')
        if sugg:
            tip += u'\nSuggested workset: {} (not chosen yet)'.format(self.ws_name(sugg[0]))
        panel.ToolTip = u'{}\n{}\nLast edited by {}'.format(f['name'], tip, f.get('by') or '?')
        top.Margin = Thickness(0, 0, 26, 0)
        outer = Grid()
        outer.Children.Add(panel)
        btn = Button()
        btn.Style = self.FindResource('BtnIcon')
        btn.Width = 24
        btn.Height = 22
        btn.FontSize = 11
        btn.Margin = Thickness(0, -2, -4, 0)
        btn.HorizontalAlignment = HorizontalAlignment.Right
        btn.VerticalAlignment = VerticalAlignment.Top
        btn.Click += lambda s, e, fid=f['id']: self._flt_toggle_edit(fid)
        outer.Children.Add(btn)
        self._flt_edit_btns[f['id']] = btn
        self._flt_edit_look(f['id'])
        return outer

    # ------------------------------------------------------------------
    # preview / edit
    # ------------------------------------------------------------------
    def _flt_editing(self):
        return self.flt_sel is not None and self.flt_sel['id'] == self._flt_edit_id

    def _flt_edit_look(self, fid):
        btn = self._flt_edit_btns.get(fid)
        if btn is None:
            return
        item = self.lstFlt.SelectedItem
        selected = item is not None and item.Tag == fid
        btn.Visibility = VISIBLE if selected else HIDDEN
        if self._flt_edit_id == fid:
            btn.Content = u'\uE73E'
            btn.ToolTip = 'Done editing'
            self._res(btn, Button.ForegroundProperty, 'AccentText')
        else:
            btn.Content = u'\uE70F'
            btn.ToolTip = 'Edit this filter (categories and rules)'
            self._res(btn, Button.ForegroundProperty, 'Fg')

    def _flt_toggle_edit(self, fid):
        if self._flt_edit_id == fid:
            self._flt_edit_id = None
        else:
            self._flt_edit_id = fid
            if self.flt_sel is None or self.flt_sel['id'] != fid:
                for i in range(self.lstFlt.Items.Count):
                    if self.lstFlt.Items[i].Tag == fid:
                        self.lstFlt.SelectedIndex = i
                        return
        self._flt_mode_refresh()

    def _flt_mode_refresh(self):
        for fid in list(self._flt_edit_btns.keys()):
            self._flt_edit_look(fid)
        self._flt_show_cats()
        self.render_rules()

    def _flt_count(self, f):
        sig = wsf.signature(f)
        hit = self._flt_count_cache.get(f['id'])
        if hit and hit[0] == sig:
            return hit[1]
        try:
            n = wsf.count_matches(self.doc, f)
        except Exception:
            n = None
        self._flt_count_cache[f['id']] = (sig, n)
        return n

    def _flt_suggestion(self, f):
        sig = wsf.signature(f)
        hit = self._flt_sugg.get(f['id'])
        if hit and hit[0] == sig:
            return hit[1]
        if self._flt_profiles is None:
            self._flt_profiles = core._workset_profiles(self.doc)
        try:
            result = wsf.suggest_workset(self.doc, f, self.categories, self._flt_profiles)
        except Exception:
            result = None
        self._flt_sugg[f['id']] = (sig, result)
        return result

    def _flt_use_suggestion(self, f):
        if not f:
            return
        sugg = self._flt_suggestion(f)
        if not sugg:
            return
        f['ws'] = sugg[0]
        self._flt_touch(f, u'"{}" goes to {}.'.format(f['name'], self.ws_name(sugg[0])))
        self._flt_refresh_item(f)
        if f is self.flt_sel:
            self._flt_show_ws()
            self._flt_check()

    def on_flt_use_all(self, sender, args):
        def work():
            used = 0
            for f in self.filters:
                if f.get('ws') is None:
                    sugg = self._flt_suggestion(f)
                    if sugg:
                        f['ws'] = sugg[0]
                        f['mod'] = common.now_iso()
                        f['by'] = self.me
                        used += 1
            self._flt_dirty(u'{} got their suggested workset.'.format(_plural(used, 'filter')))
            keep = self.flt_sel['id'] if self.flt_sel else None
            self.fill_flt_list(keep)
        self._safe(work)

    # ------------------------------------------------------------------
    # one filter per category used in the model (on by default)
    # ------------------------------------------------------------------
    def _flt_seen(self):
        seen = set(str(x) for x in self.work.get('auto_seen') or [])
        for rec in self.records.values():
            seen |= set(str(x) for x in rec.get('auto_seen') or [])
        for f in self.filters:
            if f.get('auto') is not None:
                seen.add(str(f['auto']))
        return seen

    def _flt_merge_mapping(self):
        """Once per user: turn the old category mapping into filters."""
        if self.work.get('merged_map'):
            return 0
        self.work['merged_map'] = common.now_iso()
        return self._flt_from_mapping(self.effective.items(), overwrite=False)

    def _flt_from_mapping(self, pairs, overwrite=True):
        """Category mapping pairs (key, workset id) as filters. A category
        gives its category filter that workset (a new category filter if it
        has none); a type gives a filter on Family Name and Type Name, put
        above the category filters so it still wins. overwrite=False keeps
        worksets already chosen and category filters someone deleted."""
        seen = self._flt_seen()
        # every category whose elements go on a workset (Lines too), not only
        # the ones Revit's own view filters accept
        allowed = None
        by_auto = dict((str(f['auto']), f) for f in self.filters if f.get('auto') is not None)
        changed = 0
        new_cats = []
        types = []
        for key, ws in sorted(pairs):
            key = str(key)
            if key.startswith(core.TYPE_PREFIX):
                types.append((key, ws))
                continue
            info = self.categories.get(key)
            if info is None or (allowed and info.id not in allowed):
                continue
            f = by_auto.get(key)
            if f is not None:
                if f.get('ws') is None or (overwrite and f['ws'] != int(ws)):
                    f['ws'] = int(ws)
                    self._flt_stamp(f)
                    changed += 1
            elif overwrite or key not in seen:
                new_cats.append((info, ws))
        for info, ws in sorted(new_cats, key=lambda x: x[0].name.lower()):
            f = wsf.category_filter(self._flt_unique(info.name), info.id, ws, self.me, len(self.filters))
            self.filters.append(f)
            seen.add(info.key)
            changed += 1
        at = len(self.filters)
        for i, g in enumerate(self.filters):
            if g.get('auto') is not None:
                at = i
                break
        if types and hasattr(self, '_ensure_types'):
            self._ensure_types()
        for key, ws in types:
            t = self.types.get(key)
            info = self.categories.get(t.cat_key) if t is not None else None
            if t is None or info is None:
                continue
            name = t.label or t.name
            same = [g for g in self.filters if g['name'].lower() == name.lower()
                    and g['cats'] == [info.id] and g.get('auto') is None]
            if same:
                g = same[0]
                if g.get('ws') is None or (overwrite and g['ws'] != int(ws)):
                    g['ws'] = int(ws)
                    self._flt_stamp(g)
                    changed += 1
                continue
            rules = wsf.type_rules(self.doc, info.id, t.family, t.name)
            if not rules:
                continue
            f = wsf.new_filter(self._flt_unique(name), self.me, at)
            f['cats'] = [info.id]
            f['rules']['items'] = rules
            f['ws'] = int(ws)
            self.filters.insert(at, f)
            at += 1
            changed += 1
        if changed:
            self._flt_renumber()
            self.work['filters'] = self.filters
            self.work['auto_seen'] = sorted(seen)
        return changed

    def _flt_stamp(self, f):
        f['mod'] = common.now_iso()
        f['by'] = self.me

    def _flt_auto_add(self):
        """Give every category used in the model its own filter, once. A
        filter someone deleted is not made again; a category new to the
        model gets one the next time the Manager opens."""
        if not common.load_settings().get('auto_category_filters', True):
            return 0
        seen = self._flt_seen()
        # "Don't ask" on a category notice: no filter for it either
        never = set(str(k) for k in self.work.get('never') or [])
        # every category whose elements go on a workset (Lines too), not only
        # the ones Revit's own view filters accept
        allowed = None
        new = [info for key, info in self.categories.items()
               if self.counts.get(key) and key not in seen and key not in never
               and (not allowed or info.id in allowed)]
        if not new:
            return 0
        new.sort(key=lambda i: i.name.lower())
        for info in new:
            f = wsf.category_filter(self._flt_unique(info.name), info.id,
                                    self.effective.get(info.key), self.me, len(self.filters))
            self.filters.append(f)
            seen.add(info.key)
        self.work['filters'] = self.filters
        self.work['auto_seen'] = sorted(seen)
        return len(new)

    def _flt_refresh_item(self, f):
        for i in range(self.lstFlt.Items.Count):
            item = self.lstFlt.Items[i]
            if item.Tag == f['id']:
                item.Content = self._flt_item_view(i, f)
                return

    def _flt_by_id(self, fid):
        for f in self.filters:
            if f['id'] == fid:
                return f
        return None

    def _flt_on_select(self):
        if self._flt_filling:
            return
        item = self.lstFlt.SelectedItem
        self.flt_sel = self._flt_by_id(item.Tag) if item is not None else None
        if self.flt_sel is None or self.flt_sel['id'] != self._flt_edit_id:
            self._flt_edit_id = None   # picking another filter shows it as a preview
        self._types_notice = False
        if self.pnlNewWs.Visibility == VISIBLE:
            self._new_ws_hide()
        for fid in list(self._flt_edit_btns.keys()):
            self._flt_edit_look(fid)
        on = self.flt_sel is not None
        self.pnlFltCats.IsEnabled = on
        self.pnlFltRules.IsEnabled = on
        for name in ('btnFltDup', 'btnFltRename', 'btnFltDelete'):
            getattr(self, name).IsEnabled = on
        idx = self.lstFlt.SelectedIndex
        self.btnFltUp.IsEnabled = on and idx > 0
        self.btnFltDown.IsEnabled = on and 0 <= idx < self.lstFlt.Items.Count - 1
        self._flt_show_cats()
        self._flt_show_ws()
        self.render_rules()
        self._flt_check()

    # ------------------------------------------------------------------
    # New / Duplicate / Rename / Delete / order
    # ------------------------------------------------------------------
    def _flt_unique(self, base):
        names = set(f['name'].lower() for f in self.filters)
        if base.lower() not in names:
            return base
        n = 1
        while u'{} ({})'.format(base, n).lower() in names:
            n += 1
        return u'{} ({})'.format(base, n)

    def on_flt_new(self, sender, args):
        """A new filter right away, above the per-category ones, with its
        name open for typing in the list."""
        n = 1
        while self._flt_unique('Filter {}'.format(n)) != 'Filter {}'.format(n):
            n += 1
        name = 'Filter {}'.format(n)
        f = wsf.new_filter(name, self.me, len(self.filters))
        at = len(self.filters)
        for i, g in enumerate(self.filters):
            if g.get('auto') is not None:
                at = i
                break
        self.filters.insert(at, f)
        self._flt_renumber()
        self._flt_touch(f, u'Filter "{}" added.'.format(name))
        self._flt_edit_id = f['id']
        self.fill_flt_list(f['id'])
        self._flt_start_rename(f['id'])

    def on_flt_rename(self, sender, args):
        if self.flt_sel:
            self._flt_start_rename(self.flt_sel['id'])

    def on_flt_item_double(self, sender, args):
        """Double-click on a filter: rename it where it is."""
        try:
            if isinstance(args.OriginalSource, Button) or self._flt_renaming:
                return
        except Exception:
            pass
        args.Handled = True
        self._flt_start_rename(sender.Tag)

    def _flt_start_rename(self, fid):
        cell = self._flt_name_cells.get(fid)
        f = self._flt_by_id(fid)
        if cell is None or f is None:
            return
        if self._flt_renaming:
            self._flt_end_rename(True)
        top, name_tb = cell
        box = TextBox()
        box.Text = f['name']
        box.FontWeight = FontWeights.SemiBold
        box.Height = 24
        box.Padding = Thickness(4, 0, 4, 0)
        box.Margin = Thickness(-5, -3, 0, -3)
        box.KeyDown += self.on_flt_rename_key
        box.LostKeyboardFocus += lambda s, e: self._flt_end_rename(True)
        name_tb.Visibility = HIDDEN
        top.Children.Add(box)
        self._flt_renaming = (fid, box, name_tb, top)
        box.Focus()
        box.SelectAll()

    def on_flt_rename_key(self, sender, args):
        if args.Key in (Key.Enter, Key.Return):
            args.Handled = True
            self._flt_end_rename(True)
        elif args.Key == Key.Escape:
            args.Handled = True
            self._flt_end_rename(False)

    def _flt_end_rename(self, commit):
        if not self._flt_renaming:
            return
        fid, box, name_tb, top = self._flt_renaming
        self._flt_renaming = None
        name = (box.Text or u'').strip()
        try:
            top.Children.Remove(box)
        except Exception:
            pass
        name_tb.Visibility = VISIBLE
        f = self._flt_by_id(fid)
        if not commit or f is None or name == f['name']:
            return
        if not name:
            self.status('A filter needs a name; the old one was kept.')
            return
        if any(g['name'].lower() == name.lower() for g in self.filters if g is not f):
            self.status(u'"{}" is already taken; the old name was kept.'.format(name))
            return
        f['name'] = name
        name_tb.Text = name
        self._flt_touch(f, u'Renamed to "{}".'.format(name))

    def on_flt_dup(self, sender, args):
        if not self.flt_sel:
            return
        f = copy.deepcopy(self.flt_sel)
        f['id'] = wsf.new_id()
        f['name'] = self._flt_unique(self.flt_sel['name'])
        at = self.filters.index(self.flt_sel) + 1
        self.filters.insert(at, f)
        self._flt_renumber()
        self._flt_touch(f, u'Duplicated as "{}".'.format(f['name']))
        self._flt_edit_id = f['id']
        self.fill_flt_list(f['id'])

    def on_flt_delete(self, sender, args):
        f = self.flt_sel
        if not f:
            return
        at = self.filters.index(f)
        self.filters.remove(f)
        self.work.setdefault('gone', {})[f['id']] = common.now_iso()
        self._flt_renumber()
        self._flt_dirty(u'Filter "{}" deleted.'.format(f['name']))
        keep = None
        if self.filters:
            keep = self.filters[min(at, len(self.filters) - 1)]['id']
        self.fill_flt_list(keep)

    def _flt_move(self, step):
        f = self.flt_sel
        if not f:
            return
        i = self.filters.index(f)
        j = i + step
        if j < 0 or j >= len(self.filters):
            return
        self.filters[i], self.filters[j] = self.filters[j], self.filters[i]
        self._flt_renumber()
        self._flt_dirty('Order changed.')
        self.fill_flt_list(f['id'])

    def _flt_renumber(self):
        for i, f in enumerate(self.filters):
            if f.get('pos') != float(i):
                f['pos'] = float(i)
                f['mod'] = common.now_iso()
                f['by'] = self.me

    # ------------------------------------------------------------------
    # changes
    # ------------------------------------------------------------------
    def _flt_touch(self, f, message=None):
        f['mod'] = common.now_iso()
        f['by'] = self.me
        self._flt_dirty(message)

    def _flt_dirty(self, message=None):
        self.work['filters'] = self.filters
        self.dirty = True
        self._flt_buttons()
        if message:
            self.status(message + ' Not saved yet.')

    def _flt_buttons(self):
        self.btnSaveFlt.IsEnabled = self.dirty
        self.btnRevertFlt.IsEnabled = self.dirty
        self.btnFltUseAll.Visibility = VISIBLE if any(
            f.get('ws') is None and (self._flt_sugg.get(f['id']) or (None, None))[1]
            for f in self.filters) else HIDDEN
        n = len(self.filters)
        text = _plural(n, 'filter')
        empty = [f for f in self.filters if f.get('ws') is None]
        if empty:
            text += u'  ·  {} without a workset'.format(len(empty))
            suggested = len([f for f in empty if (self._flt_sugg.get(f['id']) or (None, None))[1]])
            if suggested:
                text += u' ({} with a suggestion)'.format(suggested)
        if self.dirty:
            text = u'Unsaved  ·  ' + text
        self.txtFltStatus.Text = text

    # ------------------------------------------------------------------
    # categories
    # ------------------------------------------------------------------
    def _flt_build_cats(self):
        # every category whose elements go on a workset (Lines too), not only
        # the ones Revit's own view filters accept
        allowed = None
        infos = [info for info in self.categories.values()
                 if not allowed or info.id in allowed]
        infos.sort(key=lambda i: i.name.lower())
        self.lstFltCats.Items.Clear()
        self._flt_boxes = []
        for info in infos:
            # only the box checks a row; a click on the name just highlights it
            box = CheckBox()
            box.Tag = info
            box.Focusable = False
            box.VerticalAlignment = VerticalAlignment.Center
            box.Margin = Thickness(0, 0, 8, 0)
            box.Click += self.on_flt_cat_click
            name = TextBlock()
            name.Text = info.name
            name.VerticalAlignment = VerticalAlignment.Center
            name.TextTrimming = TextTrimming.CharacterEllipsis
            self._res(name, TextBlock.ForegroundProperty, 'Fg')
            row = DockPanel()
            DockPanel.SetDock(box, Dock.Left)
            row.Children.Add(box)
            row.Children.Add(name)
            item = ListBoxItem()
            item.Style = self.FindResource('CheckRow')
            item.Content = row
            item.Tag = box
            self.lstFltCats.Items.Add(item)
            self._flt_boxes.append((item, box))

    def _flt_show_cats(self):
        if not self._flt_built:
            return
        f = self.flt_sel
        cats = set(f['cats']) if f else set()
        edit = self._flt_editing()
        for row in (self.rowFltDisc, self.rowFltCatSearch, self.chkFltUsed, self.chkFltHide, self.rowFltCheck):
            row.Visibility = VISIBLE if edit else HIDDEN
        if edit:
            self.txtFltCatsHint.Text = 'The rules can use the parameters these categories share.'
        elif f is None:
            self.txtFltCatsHint.Text = 'Select a filter.'
        elif not cats:
            self.txtFltCatsHint.Text = 'None yet. Edit the filter to pick some.'
        else:
            self.txtFltCatsHint.Text = 'Edit the filter to change them.'
        disc = self.cbFltDisc.SelectedItem
        hide = bool(self.chkFltHide.IsChecked)
        used_only = bool(self.chkFltUsed.IsChecked)
        search = (self.tbFltCatSearch.Text or u'').strip().lower()
        self._flt_filling = True
        try:
            for item, box in self._flt_boxes:
                on = box.Tag.id in cats
                box.IsChecked = on
                box.Visibility = VISIBLE if edit else HIDDEN
                show = (disc in (None, ALL_DISCIPLINES) or box.Tag.discipline == disc)
                if hide and not on:
                    show = False
                if used_only and not on and not self.counts.get(box.Tag.key):
                    show = False      # a checked category stays, used or not
                if search and search not in box.Tag.name.lower():
                    show = False
                if not edit:
                    show = on   # preview: just the filter's own categories
                item.Visibility = VISIBLE if show else HIDDEN
        finally:
            self._flt_filling = False
        fid = (f['id'] if f else None, edit)
        if fid != getattr(self, '_flt_cats_scrolled', None):
            self._flt_cats_scrolled = fid
            self.lstFltCats.UnselectAll()
            first = None
            for item, box in self._flt_boxes:
                if box.IsChecked and item.Visibility == VISIBLE:
                    first = item
                    break
            try:
                if first is not None:
                    self.lstFltCats.ScrollIntoView(first)
                elif self._flt_boxes:
                    self.lstFltCats.ScrollIntoView(self._flt_boxes[0][0])
            except Exception:
                pass

    def on_flt_used_click(self, sender, args):
        settings = common.load_settings()
        settings['flt_used_only'] = bool(self.chkFltUsed.IsChecked)
        common.save_settings(settings)
        self._flt_show_cats()

    def on_flt_cat_click(self, sender, args):
        if self._flt_filling or not self._flt_editing():
            return
        f = self.flt_sel
        cid = sender.Tag.id
        if sender.IsChecked:
            if cid not in f['cats']:
                f['cats'].append(cid)
        elif cid in f['cats']:
            f['cats'].remove(cid)
        self._flt_cats_changed()

    def on_flt_cat_search(self, sender, args):
        self._search_chrome(self.tbFltCatSearch, self.phFltCat, self.btnFltCatClear)
        self._flt_show_cats()

    def on_flt_cats_key(self, sender, args):
        """Space checks or unchecks the highlighted rows, like Revit."""
        if args.Key != Key.Space or not self._flt_editing():
            return
        args.Handled = True
        boxes = [item.Tag for item in self.lstFltCats.SelectedItems
                 if item.Visibility == VISIBLE]
        if not boxes:
            focused = Keyboard.FocusedElement
            if isinstance(focused, ListBoxItem) and focused.Tag is not None:
                boxes = [focused.Tag]
        if not boxes:
            return
        on = not all(bool(b.IsChecked) for b in boxes)
        f = self.flt_sel
        self._flt_filling = True
        try:
            for b in boxes:
                b.IsChecked = on
                cid = b.Tag.id
                if on and cid not in f['cats']:
                    f['cats'].append(cid)
                elif not on and cid in f['cats']:
                    f['cats'].remove(cid)
        finally:
            self._flt_filling = False
        self._flt_cats_changed()

    def on_flt_cats_letter(self, sender, args):
        """Typing jumps to the next category starting with those letters."""
        text = args.Text or u''
        if not text.strip():
            return
        args.Handled = True
        now = Environment.TickCount
        prefix, last = self._flt_jump
        prefix = (prefix + text if now - last < 900 else text).lower()
        if len(prefix) > 1 and prefix == prefix[0] * len(prefix):
            prefix = prefix[0]  # the same letter again cycles through its matches
        self._flt_jump = (prefix, now)
        rows = [(item, box) for item, box in self._flt_boxes if item.Visibility == VISIBLE]
        if not rows:
            return
        start = 0
        current = self.lstFltCats.SelectedItem
        for i, (item, box) in enumerate(rows):
            if item is current:
                # same letter again moves on to the next match
                start = i + 1 if len(prefix) == 1 else i
                break
        order = rows[start:] + rows[:start]
        for item, box in order:
            if box.Tag.name.lower().startswith(prefix):
                self.lstFltCats.SelectedItem = item
                self.lstFltCats.ScrollIntoView(item)
                item.Focus()
                return

    def _flt_check_visible(self, on):
        f = self.flt_sel
        if not f:
            return
        for item, box in self._flt_boxes:
            if item.Visibility != VISIBLE:
                continue
            cid = box.Tag.id
            if on and cid not in f['cats']:
                f['cats'].append(cid)
            elif not on and cid in f['cats']:
                f['cats'].remove(cid)
        self._flt_show_cats()
        self._flt_cats_changed()

    def _flt_cats_changed(self):
        f = self.flt_sel
        f['cats'].sort()
        self._types_prune(f)
        self._flt_touch(f)
        self.render_rules()
        self._flt_check()

    # ------------------------------------------------------------------
    # parameters available for the checked categories
    # ------------------------------------------------------------------
    def _flt_param_list(self):
        f = self.flt_sel
        if not f or not f['cats']:
            return []
        key = tuple(sorted(f['cats']))
        params = self._flt_params.get(key)
        if params is None:
            self._busy(True)
            try:
                params = wsf.common_params(self.doc, list(key))
            except Exception:
                params = []
            finally:
                self._busy(False)
            self._flt_params[key] = params
        return params

    def _flt_value_list(self, rule):
        f = self.flt_sel
        by_name = rule.get('pn') if rule.get('pa') else None
        key = (tuple(sorted(f['cats'])), rule['p'], rule['k'], by_name)
        values = self._flt_values.get(key)
        if values is None:
            self._busy(True)
            try:
                values = wsf.existing_values(self.doc, f['cats'], rule['p'], rule['k'],
                                             name=by_name)
            except Exception:
                values = []
            finally:
                self._busy(False)
            self._flt_values[key] = values
        return values

    # ------------------------------------------------------------------
    # rules
    # ------------------------------------------------------------------
    def render_rules(self):
        self.pnlRules.Children.Clear()
        self._flt_show_mode()
        f = self.flt_sel
        if f is None:
            hint = self._text('Select a filter, or make one with New.', hint=True)
            hint.TextWrapping = TextWrapping.Wrap
            self.pnlRules.Children.Add(hint)
            return
        if not f['cats']:
            hint = self._text('Check at least one category first.' if self._flt_editing() else
                              'No categories yet. Edit the filter to set it up.',
                              hint=True)
            hint.TextWrapping = TextWrapping.Wrap
            self.pnlRules.Children.Add(hint)
            return
        if not self._flt_editing():
            self.pnlRules.Children.Add(self._set_read(f['rules'], 0))
            return
        params = self._flt_param_list()
        self.pnlRules.Children.Add(self._set_view(f['rules'], None, 0, params))

    def _field(self, text, hint=False):
        """A read-only cell that looks like the field it shows."""
        cell = Border()
        cell.CornerRadius = CornerRadius(6)
        cell.BorderThickness = Thickness(1)
        cell.MinHeight = 32
        cell.Padding = Thickness(10, 0, 10, 0)
        self._res(cell, Border.BorderBrushProperty, 'Line')
        tb = self._text(text, hint=hint)
        tb.ToolTip = text or None
        cell.Child = tb
        return cell

    def _set_read(self, rule_set, depth):
        box = StackPanel()
        label = dict(wsf.SET_LABELS).get(rule_set.get('set'), wsf.SET_LABELS[0][1])
        head = self._field(label)
        head.HorizontalAlignment = HorizontalAlignment.Left
        head.MinWidth = 236
        head.Margin = Thickness(0, 0, 0, 8)
        box.Children.Add(head)
        items = rule_set.get('items') or []
        if not items and depth == 0:
            hint = self._text('No rules: every element of the checked categories matches.', hint=True)
            hint.TextWrapping = TextWrapping.Wrap
            hint.Margin = Thickness(0, 0, 0, 4)
            box.Children.Add(hint)
        for item in items:
            if wsf.is_set(item):
                box.Children.Add(self._set_read(item, depth + 1))
            else:
                box.Children.Add(self._rule_read(item))
        if depth == 0:
            return box
        frame = Border()
        frame.CornerRadius = CornerRadius(8)
        frame.BorderThickness = Thickness(1)
        self._res(frame, Border.BorderBrushProperty, 'Line')
        self._res(frame, Border.BackgroundProperty, 'Bg')
        frame.Padding = Thickness(12, 12, 12, 4)
        frame.Margin = Thickness(0, 0, 0, 8)
        frame.Child = box
        return frame

    def _rule_read(self, rule):
        grid = Grid()
        grid.Margin = Thickness(0, 0, 0, 8)
        for width in (1.15, 1.2, 0.95):
            col = ColumnDefinition()
            col.Width = GridLength(width, GridUnitType.Star)
            grid.ColumnDefinitions.Add(col)
        last = ColumnDefinition()
        last.Width = GridLength(34)
        grid.ColumnDefinitions.Add(last)
        if rule.get('p') is None:
            cells = [(NONE_PARAM, True), (u'', True), (u'', True)]
        else:
            op = rule.get('o')
            value = u'' if op in wsf.NO_VALUE_OPS else (rule.get('t') or u'')
            cells = [(rule.get('pn') or u'parameter', False),
                     (wsf.OP_LABEL.get(op, u''), False),
                     (value, False)]
        for i, (text, hint) in enumerate(cells):
            cell = self._field(text, hint)
            cell.Margin = Thickness(0, 0, 8 if i < 2 else 0, 0)
            Grid.SetColumn(cell, i)
            grid.Children.Add(cell)
        return grid

    def _set_view(self, rule_set, parent, depth, params):
        box = StackPanel()
        head = DockPanel()
        head.Margin = Thickness(0, 0, 0, 8)
        right = StackPanel()
        right.Orientation = Orientation.Horizontal
        DockPanel.SetDock(right, Dock.Right)
        right.Children.Add(self._button('Add rule', lambda s, e, rs=rule_set: self._add_rule(rs)))
        right.Children.Add(self._button('Add set', lambda s, e, rs=rule_set: self._add_set(rs)))
        if parent is not None:
            right.Children.Add(self._button(u'', lambda s, e, rs=rule_set, p=parent: self._del_item(p, rs),
                                            tip='Delete set', icon=True))
            right.Children[right.Children.Count - 1].Margin = Thickness(8, 0, 0, 0)
        head.Children.Add(right)
        combo = ComboBox()
        combo.ItemsSource = [label for code, label in wsf.SET_LABELS]
        combo.SelectedIndex = 1 if rule_set.get('set') == wsf.SET_OR else 0
        combo.HorizontalAlignment = HorizontalAlignment.Left
        combo.MinWidth = 236
        combo.SelectionChanged += lambda s, e, rs=rule_set: self._set_kind(rs, s.SelectedIndex)
        head.Children.Add(combo)
        box.Children.Add(head)

        items = rule_set.get('items') or []
        if not items and depth == 0:
            hint = self._text('No rules: every element of the checked categories matches.', hint=True)
            hint.TextWrapping = TextWrapping.Wrap
            hint.Margin = Thickness(0, 0, 0, 4)
            box.Children.Add(hint)
        for item in items:
            if wsf.is_set(item):
                box.Children.Add(self._set_view(item, rule_set, depth + 1, params))
            else:
                box.Children.Add(self._rule_view(item, rule_set, params))

        if depth == 0:
            return box
        frame = Border()
        frame.CornerRadius = CornerRadius(8)
        frame.BorderThickness = Thickness(1)
        self._res(frame, Border.BorderBrushProperty, 'Line')
        self._res(frame, Border.BackgroundProperty, 'Bg')
        frame.Padding = Thickness(12, 12, 12, 4)
        frame.Margin = Thickness(0, 0, 0, 8)
        frame.Child = box
        return frame

    def _rule_view(self, rule, rule_set, params):
        grid = Grid()
        grid.Margin = Thickness(0, 0, 0, 8)
        for width in (1.15, 1.2, 0.95):
            col = ColumnDefinition()
            col.Width = GridLength(width, GridUnitType.Star)
            grid.ColumnDefinitions.Add(col)
        last = ColumnDefinition()
        last.Width = GridLength(34)
        grid.ColumnDefinitions.Add(last)

        # parameter
        names = [NONE_PARAM] + [p.name for p in params]
        ids = [None] + [p.id for p in params]
        if rule.get('pa') and rule.get('p') not in ids:
            # matched by name: the family it was first read from may be gone
            for p in params:
                if p.by_name and p.name == rule.get('pn'):
                    rule['p'] = p.id
        missing = rule.get('p') is not None and rule['p'] not in ids
        if missing:
            names.insert(1, u'{} (not on every category)'.format(rule.get('pn') or 'parameter'))
            ids.insert(1, rule['p'])
        pc = ComboBox()
        pc.ItemsSource = names
        pc.SelectedIndex = ids.index(rule.get('p')) if rule.get('p') in ids else 0
        pc.ToolTip = rule.get('pn') or None
        pc.Margin = Thickness(0, 0, 8, 0)
        pc.SelectionChanged += (lambda s, e, r=rule, ids=ids, ps=params:
                                self._rule_param(r, ids[s.SelectedIndex] if s.SelectedIndex >= 0 else None, ps))
        Grid.SetColumn(pc, 0)
        grid.Children.Add(pc)

        # operator
        ops = wsf.OPS_FOR_KIND.get(rule.get('k'), wsf.OPS_FOR_KIND[wsf.K_TEXT])
        oc = ComboBox()
        oc.ItemsSource = [wsf.OP_LABEL[o] for o in ops]
        oc.SelectedIndex = ops.index(rule['o']) if rule.get('o') in ops else 0
        oc.ToolTip = wsf.OP_LABEL.get(rule.get('o'), '')
        oc.IsEnabled = rule.get('p') is not None
        oc.Margin = Thickness(0, 0, 8, 0)
        oc.SelectionChanged += (lambda s, e, r=rule, ops=ops:
                                self._rule_op(r, ops[s.SelectedIndex] if s.SelectedIndex >= 0 else 'eq'))
        Grid.SetColumn(oc, 1)
        grid.Children.Add(oc)

        # value
        vc = self._value_view(rule)
        Grid.SetColumn(vc, 2)
        grid.Children.Add(vc)

        # delete
        x = self._button(u'', lambda s, e, r=rule, rs=rule_set: self._del_item(rs, r),
                         tip='Delete rule', icon=True)
        x.Margin = Thickness(4, 0, 0, 0)
        x.HorizontalAlignment = HorizontalAlignment.Right
        Grid.SetColumn(x, 3)
        grid.Children.Add(x)
        return grid

    def _value_view(self, rule):
        kind = rule.get('k')
        combo = ComboBox()
        if rule.get('p') is None or rule.get('o') in wsf.NO_VALUE_OPS:
            combo.IsEnabled = False
            return combo
        if kind in (wsf.K_ID, wsf.K_YESNO):
            current = rule.get('t') or ''
            combo.ItemsSource = [current] if current else []
            combo.SelectedIndex = 0 if current else -1
            combo.DropDownOpened += lambda s, e, r=rule: self._fill_pick(s, r)
            combo.SelectionChanged += lambda s, e, r=rule: self._pick_value(s, r)
            combo.Tag = None
            return combo
        combo.Style = self.FindResource('ComboEdit')
        combo.Text = rule.get('t') or ''
        combo.DropDownOpened += lambda s, e, r=rule: self._fill_suggest(s, r)
        combo.LostKeyboardFocus += lambda s, e, r=rule: self._type_value(s, r)
        combo.KeyDown += lambda s, e, r=rule: (self._type_value(s, r) if e.Key == Key.Enter else None)
        combo.SelectionChanged += lambda s, e, r=rule: self._suggest_picked(s, r)
        return combo

    # value lists ------------------------------------------------------
    def _fill_pick(self, combo, rule):
        if combo.Tag == 'filled':
            return
        if rule['k'] == wsf.K_YESNO:
            values = [('Yes', 1), ('No', 0)]
        else:
            values = self._flt_value_list(rule)
        combo.Tag = 'filled'
        self._flt_filling = True
        try:
            combo.ItemsSource = [t for t, v in values]
            texts = [t for t, v in values]
            combo.SelectedIndex = texts.index(rule.get('t')) if rule.get('t') in texts else -1
            combo.DataContext = values
        finally:
            self._flt_filling = False

    def _pick_value(self, combo, rule):
        if self._flt_filling or combo.Tag != 'filled':
            return
        values = combo.DataContext or []
        i = combo.SelectedIndex
        if i < 0 or i >= len(values):
            return
        text, value = values[i]
        if rule.get('v') == value and rule.get('t') == text:
            return
        rule['v'], rule['t'] = value, text
        self._flt_touch(self.flt_sel)
        self._flt_check()

    def _fill_suggest(self, combo, rule):
        if combo.Tag == 'filled':
            return
        values = self._flt_value_list(rule)
        text = combo.Text
        combo.Tag = 'filled'
        self._flt_filling = True
        try:
            combo.ItemsSource = [t for t, v in values]
            combo.DataContext = values
            combo.Text = text
        finally:
            self._flt_filling = False

    def _suggest_picked(self, combo, rule):
        if self._flt_filling or combo.Tag != 'filled':
            return
        values = combo.DataContext or []
        i = combo.SelectedIndex
        if 0 <= i < len(values):
            self._set_typed(rule, values[i][0])

    def _type_value(self, combo, rule):
        if self._flt_filling:
            return
        self._set_typed(rule, combo.Text)

    def _set_typed(self, rule, text):
        text = text or ''
        if text == (rule.get('t') or '') and (wsf.rule_complete(rule) or not text):
            return
        if not text and rule['k'] != wsf.K_TEXT:
            rule['v'], rule['t'] = None, ''
            self._flt_touch(self.flt_sel)
            self._flt_check()
            return
        known = [v for t, v in self._flt_value_list(rule) if t == text] \
            if rule['k'] in (wsf.K_INT, wsf.K_NUMBER) else []
        if known:
            ok, value = True, known[0]
        else:
            ok, value = wsf.parse_value(self.doc, rule['k'], rule.get('u'), text)
        if not ok:
            self.status(u'"{}" is not a valid value for {}.'.format(text, rule.get('pn') or 'this parameter'))
            return
        rule['v'] = value
        rule['t'] = text
        if rule['k'] == wsf.K_NUMBER and not known:
            rule['t'] = wsf.format_number(self.doc, rule.get('u'), value)
        self._flt_touch(self.flt_sel)
        self._flt_check()

    # rule edits -------------------------------------------------------
    def _rule_param(self, rule, pid, params):
        if pid == rule.get('p'):
            return
        info = None
        for p in params:
            if p.id == pid:
                info = p
        rule['p'] = pid
        rule['pn'] = info.name if info else ''
        rule['k'] = info.kind if info else wsf.K_TEXT
        rule['u'] = info.spec if info else None
        if info is not None and info.by_name:
            rule['pa'] = 1        # a family parameter: match it in every family
        else:
            rule.pop('pa', None)
        ops = wsf.OPS_FOR_KIND.get(rule['k'])
        if rule.get('o') not in ops:
            rule['o'] = ops[0]
        rule['v'] = '' if rule['k'] == wsf.K_TEXT else None
        rule['t'] = ''
        self._flt_touch(self.flt_sel)
        self.Dispatcher.BeginInvoke(Action(self._rerender))

    def _rule_op(self, rule, op):
        if op == rule.get('o'):
            return
        was_novalue = rule.get('o') in wsf.NO_VALUE_OPS
        rule['o'] = op
        self._flt_touch(self.flt_sel)
        if was_novalue or op in wsf.NO_VALUE_OPS:
            self.Dispatcher.BeginInvoke(Action(self._rerender))
        else:
            self._flt_check()

    def _set_kind(self, rule_set, index):
        kind = wsf.SET_OR if index == 1 else wsf.SET_AND
        if rule_set.get('set') == kind:
            return
        rule_set['set'] = kind
        self._flt_touch(self.flt_sel)
        self._flt_check()

    def _add_rule(self, rule_set):
        rule_set.setdefault('items', []).append(wsf.new_rule())
        self._flt_touch(self.flt_sel)
        self._rerender()

    def _add_set(self, rule_set):
        rule_set.setdefault('items', []).append(wsf.empty_set())
        self._flt_touch(self.flt_sel)
        self._rerender()

    def _del_item(self, rule_set, item):
        items = rule_set.get('items') or []
        for i, x in enumerate(items):
            if x is item:
                del items[i]
                break
        self._flt_touch(self.flt_sel)
        self._rerender()

    def _rerender(self):
        offset = self.svRules.VerticalOffset
        self.render_rules()
        self._flt_check()
        self.svRules.ScrollToVerticalOffset(offset)

    # ------------------------------------------------------------------
    # Types tab: pick exact types instead of rules
    # ------------------------------------------------------------------
    def _flt_set_mode(self, mode):
        f = self.flt_sel
        if f is None:
            self._flt_show_mode()
            return
        current = wsf.MODE_TYPES if wsf.uses_types(f) else wsf.MODE_RULES
        if not self._flt_editing():
            # a click on the other tab opens the filter for editing first
            if mode == current:
                self._flt_show_mode()
                return
            self._flt_edit_id = f['id']
            for fid in list(self._flt_edit_btns.keys()):
                self._flt_edit_look(fid)
            self._flt_show_cats()
        if mode != current:
            if mode == wsf.MODE_TYPES:
                f['mode'] = wsf.MODE_TYPES
                self._flt_touch(f, u'"{}" now matches the types you pick; its rules are kept but off.'.format(f['name']))
                self._types_notice = bool(common.load_settings().get('types_notice', True))
            else:
                f.pop('mode', None)
                self._flt_touch(f, u'"{}" matches its rules again.'.format(f['name']))
        self.render_rules()
        self._flt_check()

    def _flt_show_mode(self):
        f = self.flt_sel
        types = bool(f) and wsf.uses_types(f)
        self.tabFltRules.IsChecked = not types
        self.tabFltTypes.IsChecked = types
        self.svRules.Visibility = HIDDEN if types else VISIBLE
        self.pnlTypes.Visibility = VISIBLE if types else HIDDEN
        if types:
            notice = self._flt_editing() and getattr(self, '_types_notice', False)
            self.pnlTypesNotice.Visibility = VISIBLE if notice else HIDDEN
            self.pnlTypesBody.Visibility = HIDDEN if notice else VISIBLE
            self.chkTypesNoAgain.IsChecked = False
            if not notice:
                self._types_show()

    def on_types_ok(self, sender, args):
        self._types_notice = False
        if self.chkTypesNoAgain.IsChecked:
            settings = common.load_settings()
            settings['types_notice'] = False
            common.save_settings(settings)
        self._flt_show_mode()

    def _types_for(self, cat_id):
        """[(type id, label, instances)] for one category, cached."""
        rows = self._flt_type_cache.get(cat_id)
        if rows is not None:
            return rows
        from Autodesk.Revit.DB import FilteredElementCollector
        rows = []
        try:
            eid = common.make_eid(cat_id)
            tally = {}
            for el in FilteredElementCollector(self.doc).OfCategoryId(eid).WhereElementIsNotElementType():
                try:
                    tid = common.eid_int(el.GetTypeId())
                except Exception:
                    continue
                if tid > 0:
                    tally[tid] = tally.get(tid, 0) + 1
            for t in FilteredElementCollector(self.doc).OfCategoryId(eid).WhereElementIsElementType():
                family, name = core._type_names(t)
                tid = common.eid_int(t.Id)
                label = u'{}: {}'.format(family, name) if family else name
                rows.append((tid, label, tally.get(tid, 0)))
        except Exception:
            rows = []
        rows.sort(key=lambda r: r[1].lower())
        self._flt_type_cache[cat_id] = rows
        return rows

    def _types_show(self):
        f = self.flt_sel
        self.lstFltTypes.Items.Clear()
        self._flt_type_rows = []
        if f is None:
            return
        edit = self._flt_editing()
        for row in (self.rowTypeCheck, self.chkTypeUsed):
            row.Visibility = VISIBLE if edit else HIDDEN
        self.tbTypeSearch.IsEnabled = True
        picked = set(f.get('types') or [])
        used_only = bool(self.chkTypeUsed.IsChecked)
        search = (self.tbTypeSearch.Text or u'').strip().lower()
        if not f['cats']:
            self.txtTypesHint.Text = 'Check at least one category first.'
            return
        cats = sorted((self.categories.get(str(c)) for c in f['cats']), key=lambda i: i.name.lower() if i else '')
        shown = 0
        for info in cats:
            if info is None:
                continue
            rows = []
            for tid, label, n in self._types_for(info.id):
                on = tid in picked
                if not edit and not on:
                    continue
                if used_only and edit and not n and not on:
                    continue
                if search and search not in label.lower():
                    continue
                rows.append((tid, label, n, on))
            if not rows:
                continue
            if len(cats) > 1:
                head = ListBoxItem()
                head.Style = self.FindResource('PlainItem')
                head.IsEnabled = False
                head.Content = self._text(info.name, hint=True, bold=True, size=11)
                head.Margin = Thickness(4, 6, 0, 2)
                self.lstFltTypes.Items.Add(head)
            for tid, label, n, on in rows:
                box = None
                line = DockPanel()
                if edit:
                    box = CheckBox()
                    box.Tag = tid
                    box.IsChecked = on
                    box.Focusable = False
                    box.VerticalAlignment = VerticalAlignment.Center
                    box.Margin = Thickness(0, 0, 8, 0)
                    box.Click += self.on_type_click
                    DockPanel.SetDock(box, Dock.Left)
                    line.Children.Add(box)
                count = self._text(u'{}'.format(n) if n else u'unused', hint=True, size=11)
                count.Margin = Thickness(8, 0, 4, 0)
                DockPanel.SetDock(count, Dock.Right)
                line.Children.Add(count)
                text = self._text(label)
                text.ToolTip = u'{}\n{} placed'.format(label, _plural(n, 'element'))
                line.Children.Add(text)
                item = ListBoxItem()
                item.Style = self.FindResource('CheckRow')
                item.Content = line
                item.Tag = box
                self.lstFltTypes.Items.Add(item)
                self._flt_type_rows.append((item, box))
                shown += 1
        n = len(picked)
        if edit:
            self.txtTypesHint.Text = (u'{} picked. Types added to the model later are not picked '
                                      u'automatically.'.format(_plural(n, 'type')))
        elif n:
            self.txtTypesHint.Text = u'The {} this filter matches. Edit the filter to change them.'.format(
                _plural(n, 'type'))
        else:
            self.txtTypesHint.Text = 'No types yet, so it matches nothing. Edit the filter to pick some.'
        if not shown and edit:
            self.txtTypesHint.Text += u' Nothing to show: clear the search or untick "Only types used".'

    def on_type_search(self, sender, args):
        self._search_chrome(self.tbTypeSearch, self.phType, self.btnTypeClear)
        self._types_show()

    def on_type_click(self, sender, args):
        f = self.flt_sel
        if f is None or not self._flt_editing():
            return
        picked = set(f.get('types') or [])
        if sender.IsChecked:
            picked.add(sender.Tag)
        else:
            picked.discard(sender.Tag)
        f['types'] = sorted(picked)
        self._types_changed()

    def _types_check_visible(self, on):
        f = self.flt_sel
        if f is None or not self._flt_editing():
            return
        picked = set(f.get('types') or [])
        for item, box in self._flt_type_rows:
            if box is None:
                continue
            box.IsChecked = on
            if on:
                picked.add(box.Tag)
            else:
                picked.discard(box.Tag)
        f['types'] = sorted(picked)
        self._types_changed()

    def _types_changed(self):
        f = self.flt_sel
        self._flt_touch(f)
        n = len(f.get('types') or [])
        self.txtTypesHint.Text = (u'{} picked. Types added to the model later are not picked '
                                  u'automatically.'.format(_plural(n, 'type')))
        self._flt_refresh_item(f)
        self._flt_check()

    def _types_prune(self, f):
        """Drop picked types whose category is no longer checked."""
        if not f.get('types'):
            return
        keep = set()
        for c in f['cats']:
            keep |= set(r[0] for r in self._types_for(c))
        f['types'] = [t for t in f['types'] if t in keep]

    # ------------------------------------------------------------------
    # workset
    # ------------------------------------------------------------------
    NEW_WS = 'new'

    def _flt_fill_ws(self):
        worksets = sorted(core.user_worksets(self.doc), key=lambda w: w.Name.lower())
        self._flt_ws_ids = [None] + [w.Id.IntegerValue for w in worksets] + [self.NEW_WS]
        self._flt_filling = True
        try:
            self.cbFltWs.ItemsSource = (['(choose a workset)'] + [w.Name for w in worksets]
                                        + [u'+ New workset...'])
        finally:
            self._flt_filling = False
        self._flt_show_ws()

    # new workset from the Target workset list -------------------------
    def _new_ws_show(self):
        f = self.flt_sel
        infos = [self.categories.get(str(c)) for c in (f['cats'] if f else [])]
        infos = [i for i in infos if i is not None]
        try:
            name, reason = core.suggest_new_workset_name(
                self.doc, infos, f['name'] if f else '', bool(f and f.get('auto') is not None))
        except Exception as ex:
            name, reason = (f['name'] if f else u'New workset'), u''
        self.tbNewWs.Text = name
        self.txtNewWsHint.Text = (reason + u' ' if reason else u'') + \
            u'Visible in all views, not claimed, not made active.'
        self.txtNewWsHint.Visibility = VISIBLE
        self.cbFltWs.Visibility = HIDDEN
        self.pnlNewWs.Visibility = VISIBLE
        self.tbNewWs.Focus()
        self.tbNewWs.SelectAll()

    def _new_ws_hide(self):
        self.pnlNewWs.Visibility = HIDDEN
        self.txtNewWsHint.Visibility = HIDDEN
        self.cbFltWs.Visibility = VISIBLE

    def on_new_ws_key(self, sender, args):
        if args.Key in (Key.Enter, Key.Return):
            args.Handled = True
            self._new_ws_create()

    def _new_ws_create(self):
        name = (self.tbNewWs.Text or u'').strip()
        f = self.flt_sel

        def work():
            ws = core.create_workset(self.doc, name)   # visible by default, not active
            wid = ws.Id.IntegerValue
            self._new_ws_hide()
            self._flt_profiles = None                   # suggestions see the new workset
            self._flt_sugg = {}
            self._flt_fill_ws()
            if f is not None:
                f['ws'] = wid
                self._flt_touch(f)
                self._flt_refresh_item(f)
                self._flt_show_ws()
                self._flt_check()
            self.fill_ws_grid()
            self.status(u'Workset "{}" created{}. Save the filters and sync to share it.'.format(
                name, u' for "{}"'.format(f['name']) if f else u''))
        self._safe(work)

    def _flt_show_ws(self):
        f = self.flt_sel
        self._flt_filling = True
        try:
            ws = f.get('ws') if f else None
            self.cbFltWs.SelectedIndex = (self._flt_ws_ids.index(ws)
                                          if ws in self._flt_ws_ids else 0)
        finally:
            self._flt_filling = False

    def on_flt_ws_changed(self, sender, args):
        if self._flt_filling or not self.flt_sel:
            return
        i = self.cbFltWs.SelectedIndex
        ws = self._flt_ws_ids[i] if 0 <= i < len(self._flt_ws_ids) else None
        if ws == self.NEW_WS:
            # put the list back on the current workset, then ask for the name
            self._flt_show_ws()
            self.Dispatcher.BeginInvoke(Action(self._new_ws_show))
            return
        if ws == self.flt_sel.get('ws'):
            return
        self.flt_sel['ws'] = ws
        self._flt_touch(self.flt_sel)
        self._flt_refresh_item(self.flt_sel)
        self._flt_check()

    # ------------------------------------------------------------------
    # what the filter catches
    # ------------------------------------------------------------------
    def _flt_check(self):
        self._flt_buttons()
        f = self.flt_sel
        self.txtFltWarn.Visibility = HIDDEN
        self.txtFltWarn.Text = ''
        self.pnlFltSuggest.Visibility = HIDDEN
        self.btnFltMoveThis.Visibility = HIDDEN
        if f is None:
            self.txtFltMatch.Text = ''
            return
        if f.get('ws') is None and f['cats']:
            sugg = self._flt_suggestion(f)
            if sugg:
                self.txtFltSuggest.Text = u'Suggested: {} ({}).'.format(
                    self.ws_name(sugg[0]), sugg[1])
                self.pnlFltSuggest.Visibility = VISIBLE
            self._flt_refresh_item(f)
            self._flt_buttons()
        if not f['cats']:
            self.txtFltMatch.Text = 'No categories, so it matches nothing.'
            return
        warn = []
        try:
            if not wsf.revit_accepts(self.doc, f):
                warn.append('A rule uses a parameter not all checked categories have; Revit would refuse it.')
        except Exception:
            pass
        incomplete = len([r for r in wsf.walk_rules(wsf.active_rules(f)) if not wsf.rule_complete(r)])
        if wsf.uses_types(f) and not f.get('types'):
            warn.append('No types yet, so it matches nothing.')
        if incomplete:
            warn.append(u'{} without a parameter or value {} ignored.'.format(
                _plural(incomplete, 'rule'), 'is' if incomplete == 1 else 'are'))
        if warn:
            self.txtFltWarn.Text = '  '.join(warn)
            self.txtFltWarn.Visibility = VISIBLE
        try:
            matched, earlier, elsewhere = self._flt_counts(f)
        except Exception as ex:
            self.txtFltMatch.Text = u'Could not test the rules: {}'.format(ex)
            return
        text = u'Matches {}.'.format(_plural(matched, 'placed element'))
        if earlier:
            text += u' {} taken by a filter above.'.format(earlier)
        if f.get('ws') is None:
            text += u' Pick a target workset.'
        elif elsewhere:
            text += u' {} on another workset.'.format(elsewhere)
            self.btnFltMoveThis.Visibility = VISIBLE
        self.txtFltMatch.Text = text

    def _flt_counts(self, f):
        from Autodesk.Revit.DB import FilteredElementCollector
        flt = wsf.element_filter(f, self.doc)
        if flt is None:
            return 0, 0, 0
        above = []
        for g in self.filters:
            if g is f:
                break
            above.append(g)
        compiled = wsf.compile_all(above, doc=self.doc)
        matched = earlier = elsewhere = 0
        for el in FilteredElementCollector(self.doc).WhereElementIsNotElementType().WherePasses(flt):
            try:
                if el.ViewSpecific:
                    continue
            except Exception:
                continue
            matched += 1
            if compiled and wsf.first_match(compiled, el) is not None:
                earlier += 1
                continue
            if f.get('ws') is not None and el.WorksetId.IntegerValue != f['ws']:
                elsewhere += 1
        return matched, earlier, elsewhere

    # ------------------------------------------------------------------
    # apply to elements already in the model
    # ------------------------------------------------------------------
    def on_flt_apply_all(self, sender, args, only=None):
        def work():
            compiled = wsf.compile_all(self.filters, doc=self.doc)
            if not compiled:
                self.bar('No filter has categories and a target workset yet.', kind='info')
                return
            shadowed = {}
            moves, blocked = wsf.plan_moves(self.doc, compiled, self.me,
                                            only=only['id'] if only else None, shadowed=shadowed)
            # elements approved (in Review) to stay where they are stay there;
            # approvals are read fresh, Review may have changed them meanwhile
            approved = audit.merge_approvals(store.read_all(self.doc))
            kept = [m for m in moves
                    if approved.get(common.eid_int(m[0].Id)) == common.eid_int(m[0].WorksetId)]
            if kept:
                moves = [m for m in moves if m not in kept]
            if not moves:
                text = 'Every element is already on its target workset.'
                if only:
                    text = u'Every element "{}" matches is already on its target workset.'.format(only['name'])
                    if shadowed:
                        # the first filter in the list that matches an element decides it
                        names = sorted(shadowed, key=lambda k: -shadowed[k])
                        n = sum(shadowed.values())
                        text = (u'Nothing to move: {} "{}" matches {} decided by {} above it ({}). '
                                u'Move "{}" up the list to apply it to them.').format(
                            _plural(n, 'element'), only['name'], 'is' if n == 1 else 'are',
                            'the filter' if len(names) == 1 else 'filters',
                            u', '.join(u'"{}"'.format(x) for x in names[:3]), only['name'])
                if blocked:
                    text += u' {} that belong elsewhere {} checked out by someone else.'.format(
                        _plural(len(blocked), 'element'), 'is' if len(blocked) == 1 else 'are')
                if kept:
                    one = len(kept) == 1
                    text += u' {} {} approved to stay where {}.'.format(
                        _plural(len(kept), 'element'), 'is' if one else 'are', 'it is' if one else 'they are')
                self.bar(text, kind='info')
                return
            # a separate window: every move, then Apply or Cancel
            import imm_ws_apply
            if imm_ws_apply.confirm(self, moves, self.ws_name, blocked=len(blocked),
                                    only_name=only['name'] if only else None,
                                    unsaved=self.dirty, shadowed=sum(shadowed.values()),
                                    approved=len(kept)):
                self._flt_pending = moves
                self._flt_do_apply()
            else:
                self.status('Nothing moved.')
        self._safe(work)

    def _flt_do_apply(self):
        moves = getattr(self, '_flt_pending', None) or []
        self._flt_pending = None
        done = [0]
        failed = [0]

        def apply():
            for el, ws, name in moves:
                try:
                    p = core.partition_param(el)
                    if p is None or p.IsReadOnly:
                        failed[0] += 1
                        continue
                    p.Set(ws)
                    done[0] += 1
                except Exception:
                    failed[0] += 1
        core.run_in_transaction(self.doc, 'Apply workset filters', apply)
        self._forget_audit()
        self.rv_stale = True
        text = u'Moved {} to their target worksets.'.format(_plural(done[0], 'element'))
        if failed[0]:
            text += u' {} could not move: in a group or pinned.'.format(
                _plural(failed[0], 'element'))
        self.status(text)
        self.fill_ws_grid()
        self._flt_check()

    # ------------------------------------------------------------------
    # template file (export / import with the category mapping)
    # ------------------------------------------------------------------
    def _flt_export_items(self):
        out = []
        for f in self.filters:
            out.append({
                'name': f['name'],
                'categories': [self.categories[str(c)].bic for c in f['cats']
                               if str(c) in self.categories],
                'rules': copy.deepcopy(f['rules']),
                'workset': self.ws_name(f['ws']) if f.get('ws') is not None else None,
                'mode': f.get('mode') or wsf.MODE_RULES,
                'types': self._flt_type_labels(f),
            })
        return out

    def _flt_type_labels(self, f):
        """Picked types as names ("Family: Type"), so a template works in another model."""
        picked = set(f.get('types') or [])
        out = []
        for c in f['cats']:
            for tid, label, n in self._types_for(c):
                if tid in picked:
                    out.append(label)
        return out

    def _flt_type_ids(self, cats, labels):
        wanted = set((l or u'').strip().lower() for l in labels or [])
        out = []
        for c in cats:
            for tid, label, n in self._types_for(c):
                if label.strip().lower() in wanted:
                    out.append(tid)
        return sorted(set(out))

    def _flt_import_worksets(self, items):
        return set((i.get('workset') or '').strip() for i in items or []
                   if (i.get('workset') or '').strip())

    def _flt_import(self, items):
        """Add the template's filters; one with the same name is replaced."""
        from Autodesk.Revit.DB import FilteredElementCollector, ParameterElement
        by_bic = dict((info.bic, info.id) for info in self.categories.values())
        params = {}
        for pe in FilteredElementCollector(self.doc).OfClass(ParameterElement):
            params.setdefault(pe.Name.lower(), common.eid_int(pe.Id))
        count = 0
        for item in items or []:
            name = (item.get('name') or '').strip()
            if not name:
                continue
            cats = [by_bic[b] for b in item.get('categories') or [] if b in by_bic]
            rules = wsf._clean_set(item.get('rules'))
            for r in wsf.walk_rules(rules):
                if r.get('p') is not None and r['p'] > 0:
                    # a family parameter rule finds its parameters by name
                    r['p'] = params.get((r.get('pn') or '').lower()) or (r['p'] if r.get('pa') else None)
                if r.get('k') == wsf.K_ID and r.get('o') not in wsf.NO_VALUE_OPS and r.get('p') is not None:
                    found = [v for t, v in wsf.existing_values(
                        self.doc, cats, r['p'], wsf.K_ID, name=r.get('pn') if r.get('pa') else None)
                        if t == r.get('t')]
                    r['v'] = found[0] if found else None
            ws = core.workset_by_name(self.doc, (item.get('workset') or '').strip())
            target = None
            for f in self.filters:
                if f['name'].lower() == name.lower():
                    target = f
            if target is None:
                # above the per-category fallbacks, or it would never win
                at = len(self.filters)
                for i, g in enumerate(self.filters):
                    if g.get('auto') is not None:
                        at = i
                        break
                target = wsf.new_filter(name, self.me, at)
                self.filters.insert(at, target)
            target['cats'] = cats
            target['rules'] = rules
            target['ws'] = ws.Id.IntegerValue if ws is not None else None
            if item.get('mode') == wsf.MODE_TYPES:
                target['mode'] = wsf.MODE_TYPES
            else:
                target.pop('mode', None)
            ids = self._flt_type_ids(cats, item.get('types'))
            if ids:
                target['types'] = ids
            else:
                target.pop('types', None)
            self._flt_touch(target)
            count += 1
        return count
