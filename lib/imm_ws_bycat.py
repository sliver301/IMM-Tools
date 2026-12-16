# -*- coding: utf-8 -*-
"""IMM Worksets: the By category page of the Workset Manager.

Every element whose workset can be changed, one row per loadable family or
per type of a system family (walls, floors, ...). Pick the categories to
list, then change a row's workset in its own list; with several rows
selected, the change goes to all of them. Changes wait in the list, across
category changes, until Apply (one undo in Revit) or Discard.

Mixed into ManagerWindow (imm_ws_manager.py) like the other pages. Reading
and changing the model goes through the window's _safe(), in Revit's API
context.
"""
import clr
clr.AddReference('PresentationFramework')
clr.AddReference('PresentationCore')
clr.AddReference('WindowsBase')
from System import Action
from System.Windows import Thickness, VerticalAlignment, Visibility
from System.Windows.Controls import (CheckBox, ComboBox, Dock, DockPanel, ListBoxItem,
                                     SelectionChangedEventHandler, TextBlock)
from System.Windows.Controls.Primitives import Selector

from Autodesk.Revit.DB import (CheckoutStatus, ElementId, FamilyInstance, FamilySymbol,
                               FilteredElementCollector, WorksharingUtils)

import imm_ws_audit as audit
import imm_ws_common as common
import imm_ws_core as core
import imm_ws_view as wsview

VISIBLE = Visibility.Visible
HIDDEN = Visibility.Collapsed
NEW_WS = -2          # "+ New workset..." in a row's list
NEW_LABEL = u'+ New workset...'


def _plural(n, word):
    return u'{:,} {}{}'.format(n, word, '' if n == 1 else 's')


class Group(object):
    """Elements that share a loadable family, or a system family type."""
    def __init__(self, key, cat_id, category, family, type_name, by_family):
        self.key = key
        self.cat_id = cat_id
        self.category = category
        self.family = family
        self.type_name = type_name
        self.by_family = by_family
        self.types = set()
        self.eids = []
        self.ws = {}          # {workset id: elements}


class CatRow(object):
    """One line of the list (bound by the DataGrid)."""
    pass


def scan(doc):
    """[Group] for every element whose workset a person can change: model
    elements on user worksets, without sketch lines, parts of railings and
    curtain walls (core.LOCKED_BICS), nested family parts or group members,
    which all follow the element they belong to."""
    listable = core.listable_filter(doc)
    locked = set()
    for ids in wsview.locked_elements(doc, None, listable).values():
        locked |= ids
    user_ws = set(ws.Id.IntegerValue for ws in core.user_worksets(doc))
    groups = {}
    types = {}
    no_group = ElementId.InvalidElementId
    col = FilteredElementCollector(doc).WhereElementIsNotElementType().WhereElementIsViewIndependent()
    if listable is not None:
        col = col.WherePasses(listable)
    for el in col:
        try:
            wid = common.eid_int(el.WorksetId)
            if wid not in user_ws:
                continue
            eid = common.eid_int(el.Id)
            if eid in locked or el.GroupId != no_group:
                continue
            if isinstance(el, FamilyInstance) and el.SuperComponent is not None:
                continue
            cat = el.Category
            if cat is None:
                continue
            cid = common.eid_int(cat.Id)
            tid = el.GetTypeId()
            tkey = common.eid_int(tid)
            # elements without a type (property lines, ...) share one row per category
            info = types.get(tkey if tkey > 0 else ('c', cid))
            if info is None:
                t = doc.GetElement(tid) if tkey > 0 else None
                if t is not None:
                    family, name = core._type_names(t)
                if isinstance(t, FamilySymbol):
                    fam = t.Family
                    info = (('f', common.eid_int(fam.Id)), fam.Name, name, True)
                elif t is not None:
                    info = (('t', tkey), family or cat.Name, name, False)
                else:
                    info = (('c', cid), cat.Name, u'', False)
                types[tkey if tkey > 0 else ('c', cid)] = info
            key = (cid,) + info[0]
            g = groups.get(key)
            if g is None:
                g = groups[key] = Group(key, cid, cat.Name, info[1], info[2], info[3])
            g.eids.append(eid)
            g.ws[wid] = g.ws.get(wid, 0) + 1
            if info[2]:
                g.types.add(info[2])
        except Exception:
            continue
    return sorted(groups.values(), key=lambda g: (g.category.lower(), g.family.lower(), g.type_name.lower()))


class ByCatPage(object):
    # ------------------------------------------------------------------
    # setup
    # ------------------------------------------------------------------
    def _cat_init(self):
        self.cat_groups = []           # [Group], the whole model
        self.cat_by_key = {}
        self.cat_rows = {}             # {key: CatRow}
        self.cat_checked = None        # category ids listed (None: all)
        self.cat_pending = {}          # {group key: workset id}, kept until Apply / Discard
        self.cat_loaded = False
        self.cat_stale = False
        self.cat_ws_ids = []
        self.cat_choices = []
        self.cat_new_for = []          # row keys waiting for the new workset
        self._cat_filling = False
        self._cat_closed_at = 0

        self.navCat.Checked += lambda s, e: self.show_page(5)
        self.catGrid.AddHandler(Selector.SelectionChangedEvent,
                                SelectionChangedEventHandler(self._cat_on_combo))
        self.tglCats.Checked += self._cat_on_toggle
        self.popCats.Closed += self._cat_on_popup_closed
        self.btnCatsAll.Click += lambda s, e: self._cat_check_all(True)
        self.btnCatsNone.Click += lambda s, e: self._cat_check_all(False)
        self.tbCatSearch.TextChanged += self._cat_on_search
        self.btnCatClear.Click += lambda s, e: self._clear_box(self.tbCatSearch)
        self.btnCatApply.Click += lambda s, e: self._safe(self._cat_apply)
        self.btnCatDiscard.Click += lambda s, e: self._cat_discard()
        self.btnCatNewOk.Click += lambda s, e: self._safe(self._cat_new_create)
        self.btnCatNewCancel.Click += lambda s, e: self._cat_new_hide()
        self.tbCatNewWs.KeyDown += self._cat_on_new_key
        self._cat_footer()

    def cat_has_edits(self):
        return bool(self.cat_pending)

    # ------------------------------------------------------------------
    # reading the model
    # ------------------------------------------------------------------
    def _cat_page_shown(self):
        if not self.cat_loaded or self.cat_stale:
            self.catEmpty.Text = 'Reading the model...'
            self.catEmpty.Visibility = VISIBLE
            self._safe(self._cat_load)

    def _cat_load(self):
        """Read every changeable element; changes waiting for Apply stay."""
        self.cat_groups = self._cached('bycat', lambda: scan(self.doc))
        self.cat_by_key = dict((g.key, g) for g in self.cat_groups)
        self.cat_loaded = True
        self.cat_stale = False
        self._cat_fill_ws()
        # a change whose rows or workset are gone (deleted meanwhile) is dropped
        for key, ws in list(self.cat_pending.items()):
            if key not in self.cat_by_key or ws not in self.cat_ws_ids:
                del self.cat_pending[key]
        self.cat_rows = {}
        for g in self.cat_groups:
            row = CatRow()
            row.key = g.key
            row.category = g.category
            row.family = g.family
            row.count = len(g.eids)
            row.count_text = u'{:,}'.format(row.count)
            if g.by_family and len(g.types) > 1:
                row.type = _plural(len(g.types), 'type')
                row.type_fg = self.brush(self.colors['Fg2'])
                row.type_tip = u'\n'.join(sorted(g.types))
            else:
                row.type = g.type_name
                row.type_fg = self.brush(self.colors['Fg'])
                row.type_tip = g.type_name or None
            self.cat_rows[g.key] = row
            self._cat_row_view(row)
        cats = set(g.cat_id for g in self.cat_groups)
        if self.cat_checked is not None:
            self.cat_checked &= cats
        self._cat_fill_cats()
        self._cat_show()

    def _cat_fill_ws(self):
        worksets = sorted(core.user_worksets(self.doc), key=lambda w: w.Name.lower())
        self.cat_ws_ids = [w.Id.IntegerValue for w in worksets] + [NEW_WS]
        self.cat_choices = [w.Name for w in worksets] + [NEW_LABEL]

    def _cat_row_view(self, row):
        """What a row shows: its workset, or the one waiting for Apply."""
        g = self.cat_by_key[row.key]
        row.choices = self.cat_choices
        names = dict(zip(self.cat_ws_ids, self.cat_choices))
        now = sorted(g.ws.items(), key=lambda kv: -kv[1])
        now_text = u', '.join(u'{} ({:,})'.format(names.get(w, u'#{}'.format(w)), n) for w, n in now)
        target = self.cat_pending.get(row.key)
        if target is not None:
            row.sel = self.cat_ws_ids.index(target) if target in self.cat_ws_ids else -1
            row.bg = self.brush(self.colors['AccentSoft'])
            row.ws_tip = u'Now on {}. Moves on Apply.'.format(now_text)
        else:
            row.sel = self.cat_ws_ids.index(now[0][0]) if len(now) == 1 and now[0][0] in self.cat_ws_ids else -1
            row.bg = None
            row.ws_tip = u'On {}.'.format(now_text) if len(now) > 1 else None
        row.varies_vis = VISIBLE if row.sel < 0 else HIDDEN
        row.ws_text = row.choices[row.sel] if row.sel >= 0 else u''

    # ------------------------------------------------------------------
    # categories list (a drop-down of check boxes)
    # ------------------------------------------------------------------
    def _cat_fill_cats(self):
        counts = {}
        names = {}
        for g in self.cat_groups:
            counts[g.cat_id] = counts.get(g.cat_id, 0) + len(g.eids)
            names[g.cat_id] = g.category
        self._cat_filling = True
        try:
            self.lstCats.Items.Clear()
            self._cat_boxes = []
            for cid in sorted(names, key=lambda c: names[c].lower()):
                box = CheckBox()
                box.Tag = cid
                box.Focusable = False
                box.VerticalAlignment = VerticalAlignment.Center
                box.Margin = Thickness(0, 0, 8, 0)
                box.IsChecked = self.cat_checked is None or cid in self.cat_checked
                box.Click += self._cat_on_box
                count = TextBlock()
                count.Text = u'{:,}'.format(counts[cid])
                count.Margin = Thickness(8, 0, 4, 0)
                count.VerticalAlignment = VerticalAlignment.Center
                count.SetResourceReference(TextBlock.ForegroundProperty, 'Fg2')
                name = TextBlock()
                name.Text = names[cid]
                name.VerticalAlignment = VerticalAlignment.Center
                name.SetResourceReference(TextBlock.ForegroundProperty, 'Fg')
                line = DockPanel()
                DockPanel.SetDock(box, Dock.Left)
                DockPanel.SetDock(count, Dock.Right)
                line.Children.Add(box)
                line.Children.Add(count)
                line.Children.Add(name)
                item = ListBoxItem()
                item.Content = line
                item.Tag = box
                item.PreviewMouseLeftButtonUp += self._cat_on_item_click
                self.lstCats.Items.Add(item)
                self._cat_boxes.append(box)
        finally:
            self._cat_filling = False
        self._cat_cats_text()

    def _cat_cats_text(self):
        boxes = getattr(self, '_cat_boxes', [])
        on = [b for b in boxes if b.IsChecked]
        if not boxes:
            text = u'No categories'
        elif len(on) == len(boxes):
            text = u'All categories ({})'.format(len(boxes))
        elif not on:
            text = u'None'
        elif len(on) <= 2:
            names = dict((g.cat_id, g.category) for g in self.cat_groups)
            text = u', '.join(names[b.Tag] for b in on)
        else:
            text = u'{} of {} categories'.format(len(on), len(boxes))
        self.txtCats.Text = text

    def _cat_on_toggle(self, sender, args):
        import time
        # a click on the box while the list is open closes it (StaysOpen):
        # do not open it again on the same click
        if time.time() - self._cat_closed_at < 0.25:
            self.tglCats.IsChecked = False
            return
        self.popCats.IsOpen = True

    def _cat_on_popup_closed(self, sender, args):
        import time
        self._cat_closed_at = time.time()
        self.tglCats.IsChecked = False

    def _cat_on_item_click(self, sender, args):
        """A click anywhere on a category line ticks its box."""
        box = sender.Tag
        if args.OriginalSource is box or self._is_inside(args.OriginalSource, box):
            return          # the box handles its own click
        box.IsChecked = not box.IsChecked
        self._cat_on_box(box, None)

    def _is_inside(self, element, parent):
        from System.Windows.Media import VisualTreeHelper
        node = element
        while node is not None:
            if node is parent:
                return True
            try:
                node = VisualTreeHelper.GetParent(node)
            except Exception:
                return False
        return False

    def _cat_on_box(self, sender, args):
        if self._cat_filling:
            return
        self.cat_checked = set(b.Tag for b in self._cat_boxes if b.IsChecked)
        if len(self.cat_checked) == len(self._cat_boxes):
            self.cat_checked = None
        self._cat_cats_text()
        self._cat_show()

    def _cat_check_all(self, on):
        self._cat_filling = True
        try:
            for b in getattr(self, '_cat_boxes', []):
                b.IsChecked = on
        finally:
            self._cat_filling = False
        self._cat_on_box(None, None)

    def _cat_on_search(self, sender, args):
        self._search_chrome(self.tbCatSearch, self.phCat, self.btnCatClear)
        self._cat_show()

    # ------------------------------------------------------------------
    # the list
    # ------------------------------------------------------------------
    def _cat_show(self):
        search = (self.tbCatSearch.Text or u'').strip().lower()
        rows = []
        for g in self.cat_groups:
            if self.cat_checked is not None and g.cat_id not in self.cat_checked:
                continue
            row = self.cat_rows[g.key]
            if search and search not in (u'{} {} {} {}'.format(
                    row.category, row.family, row.type, u' '.join(g.types))).lower():
                continue
            rows.append(row)
        keep = set(r.key for r in self.catGrid.SelectedItems)
        self.catGrid.ItemsSource = rows
        for r in rows:
            if r.key in keep:
                self.catGrid.SelectedItems.Add(r)
        n = sum(r.count for r in rows)
        self.txtCatCount.Text = u'{} in {}'.format(_plural(n, 'element'), _plural(len(rows), 'row'))
        if rows:
            self.catEmpty.Visibility = HIDDEN
        else:
            self.catEmpty.Text = (u'Nothing matches the search.' if search else
                                  u'No categories checked.' if self.cat_checked is not None else
                                  u'No elements whose workset can be changed.')
            self.catEmpty.Visibility = VISIBLE
        self._cat_footer()

    def _cat_refresh_rows(self, keys):
        for key in keys:
            row = self.cat_rows.get(key)
            if row is not None:
                self._cat_row_view(row)
        selected = list(self.catGrid.SelectedItems)
        self.catGrid.Items.Refresh()
        for r in selected:
            if not self.catGrid.SelectedItems.Contains(r):
                self.catGrid.SelectedItems.Add(r)
        self._cat_footer()

    def _cat_on_combo(self, sender, args):
        combo = args.OriginalSource
        if not isinstance(combo, ComboBox):
            return
        args.Handled = True
        row = combo.DataContext
        if not isinstance(row, CatRow):
            return
        i = combo.SelectedIndex
        if i < 0 or i == row.sel:
            return        # the list being filled, not a pick
        # with several rows selected, a pick in one of them changes them all
        selected = [r for r in self.catGrid.SelectedItems if isinstance(r, CatRow)]
        rows = selected if row in selected else [row]
        keys = [r.key for r in rows]
        ws = self.cat_ws_ids[i]
        if ws == NEW_WS:
            self.Dispatcher.BeginInvoke(Action(lambda: self._cat_new_show(keys)))
            return
        self.Dispatcher.BeginInvoke(Action(lambda: self._cat_set(keys, ws)))

    def _cat_set(self, keys, ws):
        for key in keys:
            g = self.cat_by_key.get(key)
            if g is None:
                continue
            if list(g.ws.keys()) == [ws]:
                self.cat_pending.pop(key, None)    # back where it is: no change
            else:
                self.cat_pending[key] = ws
        self._cat_refresh_rows(keys)
        names = dict(zip(self.cat_ws_ids, self.cat_choices))
        self.status(u'{} set to {}. Apply to move them.'.format(
            _plural(len(keys), 'row'), names.get(ws, u'')))

    def _cat_moves(self):
        """[(element id, workset id)] for every element a change moves."""
        out = []
        for key, ws in self.cat_pending.items():
            g = self.cat_by_key.get(key)
            if g is None:
                continue
            if list(g.ws.keys()) == [ws]:
                continue
            out.extend((e, ws) for e in g.eids)
        return out

    def _cat_footer(self):
        n_rows = len(self.cat_pending)
        if n_rows:
            n = 0
            for key, ws in self.cat_pending.items():
                g = self.cat_by_key.get(key)
                if g is not None:
                    n += len(g.eids) - g.ws.get(ws, 0)
            self.txtCatPending.Text = u'{} changed  ·  {} to move'.format(
                _plural(n_rows, 'row'), _plural(n, 'element'))
        else:
            self.txtCatPending.Text = u''
        self.btnCatApply.IsEnabled = bool(n_rows)
        self.btnCatDiscard.IsEnabled = bool(n_rows)

    # ------------------------------------------------------------------
    # apply / discard
    # ------------------------------------------------------------------
    def _cat_apply(self):
        moves = self._cat_moves()
        if not moves:
            self.cat_pending = {}
            self._cat_show()
            return
        # elements a teammate has checked out would fail the whole change
        blocked = 0
        pairs = []
        for eid, ws in moves:
            try:
                status = WorksharingUtils.GetCheckoutStatus(self.doc, common.make_eid(eid))
                if status == CheckoutStatus.OwnedByOtherUser:
                    blocked += 1
                    continue
            except Exception:
                pass
            pairs.append((eid, ws))
        moved, failed = audit.move(self.doc, pairs, 'Change worksets by category') if pairs else (0, 0)
        failed += blocked
        self.cat_pending = {}
        self._cat_forget()
        self._cat_load()
        text = u'Moved {}.'.format(_plural(moved, 'element'))
        if failed:
            text += u' {} could not move: checked out by someone else, or pinned.'.format(
                _plural(failed, 'element'))
        self.status(text)

    def _cat_discard(self):
        keys = list(self.cat_pending.keys())
        self.cat_pending = {}
        self._cat_refresh_rows(keys)
        self.status(u'Changes discarded.')

    def _cat_forget(self):
        """The model changed: read the page and the counts again."""
        self._forget_audit()
        cache = getattr(self.watcher, 'ui_cache', None)
        if cache:
            for key in list(cache.keys()):
                if key[0] == self.doc_key and key[1] == 'bycat':
                    cache.pop(key, None)
        self.rv_stale = True
        try:
            self.fill_ws_grid()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # "+ New workset..." from a row
    # ------------------------------------------------------------------
    def _cat_new_show(self, keys):
        self.cat_new_for = keys
        self._cat_refresh_rows(keys)          # the list goes back to what it was
        infos = []
        for key in keys:
            info = self.categories.get(str(key[0]))
            if info is not None and info not in infos:
                infos.append(info)
        try:
            name, reason = core.suggest_new_workset_name(self.doc, infos, u'', True)
        except Exception:
            name, reason = u'', u''
        self.tbCatNewWs.Text = name
        hint = u'For {}.'.format(_plural(len(keys), 'row'))
        self.txtCatNewHint.Text = (reason + u' ' if reason else u'') + hint + \
            u' Visible in all views, not claimed, not made active.'
        self.catNewWs.Visibility = VISIBLE
        self.tbCatNewWs.Focus()
        self.tbCatNewWs.SelectAll()

    def _cat_new_hide(self):
        self.catNewWs.Visibility = HIDDEN
        self.cat_new_for = []

    def _cat_on_new_key(self, sender, args):
        key = str(args.Key)
        if key in ('Return', 'Enter'):
            args.Handled = True
            self._safe(self._cat_new_create)
        elif key == 'Escape':
            args.Handled = True
            self._cat_new_hide()

    def _cat_new_create(self):
        name = (self.tbCatNewWs.Text or u'').strip()
        ws = core.create_workset(self.doc, name)
        wid = ws.Id.IntegerValue
        keys = list(self.cat_new_for)
        self._cat_new_hide()
        self._cat_fill_ws()
        for row in self.cat_rows.values():
            self._cat_row_view(row)
        self._cat_set(keys, wid)
        try:
            self.fill_ws_grid()
            self._flt_fill_ws()
        except Exception:
            pass
        self.status(u'Workset "{}" created and set on {}. Apply to move them.'.format(
            name, _plural(len(keys), 'row')))
