# -*- coding: utf-8 -*-
"""Run the wrong-workset check now, the one the watcher runs after opening
or syncing a model. Without the watcher, open the Review page instead."""
__title__ = 'Check'
__author__ = 'IMM'

from pyrevit import forms

import imm_ws_common as common
import imm_ws_manager

if __revit__.ActiveUIDocument is None:
    forms.alert('Open a model first.', exitscript=True)

action = common.shared_get('CHECK_WORKSETS')
if action is not None and common.watcher_running():
    action.Invoke()
else:
    imm_ws_manager.open_manager(__revit__, 4)
