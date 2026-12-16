# -*- coding: utf-8 -*-
"""IMM Worksets: the confirmation window of "Apply to model".

Moving elements that are already placed is the one bulk change the Workset
Manager makes, so it gets its own window: what it will do, every move
(from workset, to workset, category, filter, how many) and Apply or Cancel.
Nothing moves until Apply is pressed.
"""
import os

import clr
clr.AddReference('PresentationFramework')
clr.AddReference('PresentationCore')
clr.AddReference('WindowsBase')

from System.Windows import Visibility

from pyrevit import forms

import imm_ws_common as common
import imm_ws_theme as theme

XAML = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'imm_ws_apply.xaml')


def _plural(n, word):
    return u'{:,} {}{}'.format(n, word, '' if n == 1 else 's')


class MoveRow(object):
    def __init__(self, src, dst, category, filter_name, count):
        self.src = src
        self.dst = dst
        self.category = category
        self.filter = filter_name
        self.count = count
        self.count_text = u'{:,}'.format(count)


def summarize(moves, ws_name):
    """moves = [(element, target ws id, filter name)] -> [MoveRow], one per
    from / to / category / filter, the biggest first."""
    groups = {}
    for el, ws, name in moves:
        try:
            src = common.eid_int(el.WorksetId)
        except Exception:
            src = -1
        try:
            cat = el.Category.Name
        except Exception:
            cat = u''
        key = (src, ws, cat, name)
        groups[key] = groups.get(key, 0) + 1
    rows = [MoveRow(ws_name(src), ws_name(dst), cat, name, n)
            for (src, dst, cat, name), n in groups.items()]
    rows.sort(key=lambda r: (-r.count, r.dst.lower(), r.category.lower()))
    return rows


class ApplyWindow(forms.WPFWindow):
    def __init__(self, rows, total, blocked=0, only_name=None, unsaved=False, shadowed=0, approved=0):
        forms.WPFWindow.__init__(self, theme.load(XAML), literal_string=True, handle_esc=False)
        self.confirmed = False
        targets = len(set(r.dst for r in rows))
        if only_name:
            self.txtTitle.Text = u'Apply "{}"'.format(only_name)
            self.txtWhat.Text = (u'Moves {} already in the model that "{}" matches to its target workset.'
                                 .format(_plural(total, 'element'), only_name))
        else:
            self.txtWhat.Text = (u'Moves {} already in the model to the target workset of the first '
                                 u'filter that matches them ({}).'
                                 .format(_plural(total, 'element'), _plural(targets, 'workset')))
        notes = []
        if blocked:
            notes.append(u'{} checked out by someone else {} where {}.'.format(
                _plural(blocked, 'element'), 'stays' if blocked == 1 else 'stay',
                'it is' if blocked == 1 else 'they are'))
        if approved:
            notes.append(u'{} approved to stay where {} {} not listed.'.format(
                _plural(approved, 'element'), 'it is' if approved == 1 else 'they are',
                'is' if approved == 1 else 'are'))
        if shadowed:
            notes.append(u'{} it also matches {} decided by a filter above it and {} not listed.'.format(
                _plural(shadowed, 'element'), 'is' if shadowed == 1 else 'are',
                'is' if shadowed == 1 else 'are'))
        if notes:
            self.txtBlocked.Text = u' '.join(notes)
            self.txtBlocked.Visibility = Visibility.Visible
        if unsaved:
            self.txtUnsaved.Text = u'Uses your filters as they are now, including changes not saved yet.'
            self.txtUnsaved.Visibility = Visibility.Visible
        self.gridMoves.ItemsSource = rows
        self.txtTotal.Text = u'{} in {}'.format(_plural(total, 'element'), _plural(len(rows), 'group'))
        self.btnApply.Content = u'Apply'
        self.btnApply.Click += self.on_apply
        self.btnCancel.Click += lambda s, e: self.Close()
        # the safe choice has the focus: Enter does not move anything
        self.Loaded += lambda s, e: self.btnCancel.Focus()

    def on_apply(self, sender, args):
        self.confirmed = True
        self.Close()


def confirm(owner, moves, ws_name, blocked=0, only_name=None, unsaved=False, shadowed=0, approved=0):
    """Show the window over owner (modal). True when the user pressed Apply."""
    rows = summarize(moves, ws_name)
    win = ApplyWindow(rows, len(moves), blocked, only_name, unsaved, shadowed, approved)
    try:
        win.Owner = owner
    except Exception:
        pass
    win.ShowDialog()
    return win.confirmed
