# -*- coding: utf-8 -*-
"""IMM Worksets: the one theme of the workset windows.

Every window (Workset Manager, Settings, the notices) puts the marker
<!--@THEME@--> inside its resources. load() pastes imm_ws_theme.xaml there
and fills in the colours of Revit's light or dark theme, so all windows share
the same colours, buttons, inputs, lists and tables.
"""
import codecs
import os

from imm_ws_common import is_dark_theme

LIB_DIR = os.path.dirname(os.path.abspath(__file__))
THEME_FILE = os.path.join(LIB_DIR, 'imm_ws_theme.xaml')
MARKER = '<!--@THEME@-->'

LIGHT = {
    'Bg': '#F6F7F9', 'Side': '#EEF0F3', 'Card': '#FFFFFF', 'Line': '#E3E6EA',
    'Fg': '#1F2328', 'Fg2': '#59636E', 'Muted': '#8C959F',
    'Accent': '#2F6FEB', 'AccentText': '#1F4FB8', 'AccentSoft': '#EAF1FE', 'OnAccent': '#FFFFFF',
    'Hover': '#F0F2F5', 'Select': '#E0E9FC',
    'Danger': '#B42318', 'DangerSoft': '#FDECEC', 'DangerFill': '#C62828',
    'Good': '#1F7A43', 'GoodSoft': '#E6F4EA',
    'WarnFg': '#7A3E00', 'WarnBg': '#FFF4E5', 'WarnLine': '#F59E0B',
}
DARK = {
    'Bg': '#1E2228', 'Side': '#181B20', 'Card': '#2B2F36', 'Line': '#3D434C',
    'Fg': '#F0F3F6', 'Fg2': '#B3BCC6', 'Muted': '#8C959F',
    'Accent': '#4C8DFF', 'AccentText': '#9EC2FF', 'AccentSoft': '#22324D', 'OnAccent': '#FFFFFF',
    'Hover': '#353B44', 'Select': '#324263',
    'Danger': '#FFA8A8', 'DangerSoft': '#3A2224', 'DangerFill': '#D1242F',
    'Good': '#7EE2A8', 'GoodSoft': '#1E3A2A',
    'WarnFg': '#F6D9A8', 'WarnBg': '#3A2A12', 'WarnLine': '#B7791F',
}

_STYLES = []


def palette():
    return DARK if is_dark_theme() else LIGHT


def _styles():
    if not _STYLES:
        with codecs.open(THEME_FILE, 'r', 'utf-8') as f:
            text = f.read()
        start = text.index('<!--BEGIN-->') + len('<!--BEGIN-->')
        _STYLES.append(text[start:text.index('<!--END-->')])
    return _STYLES[0]


def compose(xaml_text, colors=None):
    """XAML text with the theme pasted at its marker and the colours filled in."""
    colors = colors or palette()
    text = xaml_text.replace(MARKER, _styles())
    for key, value in colors.items():
        text = text.replace('@' + key + '@', value)
    return text


def load(path, colors=None):
    """A window's XAML file, themed, as text (for forms.WPFWindow literal_string)."""
    with codecs.open(path, 'r', 'utf-8') as f:
        return compose(f.read(), colors)
