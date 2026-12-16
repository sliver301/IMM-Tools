# -*- coding: utf-8 -*-
"""Personal workset settings: live watcher, placing, notices, filters and
claims. Saved on this PC only."""
__title__ = 'Settings'
__author__ = 'IMM'

import os

import clr
clr.AddReference('PresentationCore')
clr.AddReference('PresentationFramework')
clr.AddReference('WindowsBase')
from System.Windows import Visibility

from pyrevit import forms

import imm_ws_common as common
import imm_ws_theme as theme


class SettingsWindow(forms.WPFWindow):
    def __init__(self, xaml_file):
        # the same look as the Workset Manager (imm_ws_theme.xaml)
        forms.WPFWindow.__init__(self, theme.load(xaml_file), literal_string=True)
        self.btnSave.Click += self.on_save
        self.btnCancel.Click += lambda s, e: self.Close()
        self.btnDefaults.Click += lambda s, e: self.fill(dict(common.DEFAULT_SETTINGS))
        self.fill(common.load_settings())

    def fill(self, s):
        self.rbReassign.IsChecked = s['mode'] == common.MODE_REASSIGN
        self.rbFollow.IsChecked = s['mode'] == common.MODE_FOLLOW
        self.chkLive.IsChecked = bool(s.get('live', True))
        self.chkAudit.IsChecked = bool(s.get('audit_notice', True))
        self.chkFollowNotice.IsChecked = bool(s['follow_notice'])
        self.chkNudge.IsChecked = bool(s['nudge_enabled'])
        self.tbThreshold.Text = str(s['nudge_threshold'])
        self.chkUnmapped.IsChecked = bool(s['warn_unmapped'])
        self.chkFamily.IsChecked = bool(s['warn_family_load'])
        self.chkOthers.IsChecked = bool(s['warn_others'])
        self.chkOwner.IsChecked = bool(s['notify_owner'])
        self.chkMapping.IsChecked = bool(s['notify_mapping'])
        self.tbSeconds.Text = str(s['notice_seconds'])
        self.chkCheckout.IsChecked = bool(s['checkout_on_claim'])
        self.chkAutoFilters.IsChecked = bool(s.get('auto_category_filters', True))
        self.chkReviewAuto.IsChecked = bool(s.get('review_autoview', False))

    def _int(self, box, low, high, label):
        try:
            value = int((box.Text or '').strip())
        except Exception:
            value = None
        if value is None or value < low or value > high:
            raise ValueError('{}: enter a whole number from {} to {}.'.format(label, low, high))
        return value

    def on_save(self, sender, args):
        try:
            threshold = self._int(self.tbThreshold, 2, 50, 'Placements in a row')
            seconds = self._int(self.tbSeconds, 2, 30, 'Notice time')
        except ValueError as ex:
            self.txtError.Text = str(ex)
            self.txtError.Visibility = Visibility.Visible
            return
        self.txtError.Visibility = Visibility.Collapsed
        settings = common.load_settings()
        settings.update({
            'mode': common.MODE_FOLLOW if self.rbFollow.IsChecked else common.MODE_REASSIGN,
            'follow_notice': bool(self.chkFollowNotice.IsChecked),
            'nudge_enabled': bool(self.chkNudge.IsChecked),
            'nudge_threshold': threshold,
            'warn_unmapped': bool(self.chkUnmapped.IsChecked),
            'warn_family_load': bool(self.chkFamily.IsChecked),
            'warn_others': bool(self.chkOthers.IsChecked),
            'notify_owner': bool(self.chkOwner.IsChecked),
            'notify_mapping': bool(self.chkMapping.IsChecked),
            'notice_seconds': seconds,
            'checkout_on_claim': bool(self.chkCheckout.IsChecked),
            'auto_category_filters': bool(self.chkAutoFilters.IsChecked),
            'audit_notice': bool(self.chkAudit.IsChecked),
            'review_autoview': bool(self.chkReviewAuto.IsChecked),
        })
        common.save_settings(settings)
        live = bool(self.chkLive.IsChecked)
        if live != common.is_live():
            common.set_live(live)          # same as pressing the Live Watcher button
            common.sync_live_icon(live)
        self.Close()


SettingsWindow(os.path.join(os.path.dirname(__file__), 'settings.xaml')).ShowDialog()
