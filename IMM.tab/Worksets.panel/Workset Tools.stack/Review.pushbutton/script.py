# -*- coding: utf-8 -*-
"""Open the Workset Manager on its Review page: the elements on the wrong
workset (red) and the ones approved to stay (green)."""
__title__ = 'Review'
__author__ = 'IMM'

from pyrevit import forms

import imm_ws_manager

if __revit__.ActiveUIDocument is None:
    forms.alert('Open a model first.', exitscript=True)

imm_ws_manager.open_manager(__revit__, 4)
