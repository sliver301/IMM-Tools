# -*- coding: utf-8 -*-
"""Open the Workset Manager: create, rename, delete, set active, make
editable, sync, relinquish and claim worksets; workset filters; review.
It stays open while you work in Revit."""
__title__ = 'Manage'
__author__ = 'IMM'

from pyrevit import forms

import imm_ws_manager

if __revit__.ActiveUIDocument is None:
    forms.alert('Open a model first.', exitscript=True)

imm_ws_manager.open_manager(__revit__)
