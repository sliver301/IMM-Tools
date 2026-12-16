# -*- coding: utf-8 -*-
"""Turn the live workset watcher on or off. The icon shows the state."""
__title__ = 'Live\nWatcher'
__author__ = 'IMM'
__context__ = 'zero-doc'

import imm_ws_common as common


def __selfinit__(script_cmp, ui_button_cmp, __rvt__):
    # pyRevit may put the default icon back after this; the watcher fixes it
    # again once Revit is idle, so this is only a first guess.
    try:
        common.sync_live_icon()
    except Exception:
        pass
    return True


if __name__ == '__main__':
    from pyrevit import forms

    new_state = not common.is_live()
    common.set_live(new_state)
    # only this extension's button (another tab may hold a copy of it)
    common.sync_live_icon(new_state)

    if not common.watcher_running():
        error = common.watcher_error().strip().splitlines()
        reason = error[-1] if error else 'it has not started in this Revit session'
        forms.alert('The setting was saved ({}), but the watcher itself is not running:\n{}\n\n'
                    'Close and reopen Revit to start it. If it still fails, send me this message.'
                    .format('Live' if new_state else 'Offline', reason))
