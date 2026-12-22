# -*- coding: utf-8 -*-
"""IMM Worksets: small rounded notices in the bottom-right corner of the
screen that holds the Revit window. They never take focus, fade out on their
own, and pause while the mouse is over them so their buttons stay clickable.
A notice with details has an expand button: the same card grows to list
them, each with its own buttons, and stays until it is closed.
"""
import time

import clr
clr.AddReference('PresentationFramework')
clr.AddReference('PresentationCore')
clr.AddReference('WindowsBase')
clr.AddReference('System.Windows.Forms')

from System import TimeSpan
from System.Windows import (Duration, FontWeights, GridLength, GridUnitType, HorizontalAlignment,
                            PresentationSource, TextTrimming, Thickness, UIElement,
                            VerticalAlignment, Visibility)
from System.Windows.Controls import (Button, ColumnDefinition, Grid, StackPanel, TextBlock)
from System.Windows.Documents import Run
from System.Windows.Interop import WindowInteropHelper
from System.Windows.Markup import XamlReader
from System.Windows.Media.Animation import DoubleAnimation
from System.Windows.Threading import DispatcherTimer
import System.Windows.Forms as WinForms

import imm_ws_theme as theme

KIND_INFO = 'info'
KIND_SUCCESS = 'success'
KIND_WARN = 'warn'
KIND_DANGER = 'danger'

# the bar on the left is the IMM blue for every notice (the title says what
# it is about); only a real error is red. Theme roles from imm_ws_theme.
STRIPES = {KIND_DANGER: 'DangerFill'}

# the theme (imm_ws_theme.xaml) is pasted at the marker: the buttons and
# colours are the ones of the Workset Manager
TOAST_XAML = u'''
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        WindowStyle="None" AllowsTransparency="True" Background="Transparent"
        ShowInTaskbar="False" ShowActivated="False" Topmost="False"
        ResizeMode="NoResize" SizeToContent="Height" Width="400" Opacity="0"
        FontFamily="Segoe UI" FontSize="12.5" Foreground="{DynamicResource Fg}">
  <Window.Resources>
<!--@THEME@-->
    <Style x:Key="Primary" TargetType="Button" BasedOn="{StaticResource BtnPrimary}">
      <Setter Property="Height" Value="28"/>
      <Setter Property="Margin" Value="0,0,8,0"/>
    </Style>
    <Style x:Key="Secondary" TargetType="Button" BasedOn="{StaticResource Btn}">
      <Setter Property="Height" Value="28"/>
      <Setter Property="Margin" Value="0,0,8,0"/>
    </Style>
    <!-- the chevron beside the x: same round hover as the x -->
    <Style x:Key="Expand" TargetType="ToggleButton">
      <Setter Property="Foreground" Value="{DynamicResource Fg2}"/>
      <Setter Property="Cursor" Value="Hand"/>
      <Setter Property="Width" Value="24"/>
      <Setter Property="Height" Value="24"/>
      <Setter Property="Focusable" Value="False"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="ToggleButton">
            <Border x:Name="b" CornerRadius="12" Background="Transparent">
              <Path x:Name="p" Data="M0,0 L5,5 L10,0" Stroke="{TemplateBinding Foreground}" StrokeThickness="1.6"
                    HorizontalAlignment="Center" VerticalAlignment="Center" RenderTransformOrigin="0.5,0.5">
                <Path.RenderTransform><RotateTransform Angle="0"/></Path.RenderTransform>
              </Path>
            </Border>
            <ControlTemplate.Triggers>
              <Trigger Property="IsMouseOver" Value="True">
                <Setter TargetName="b" Property="Background" Value="{DynamicResource Hover}"/>
              </Trigger>
              <Trigger Property="IsChecked" Value="True">
                <Setter TargetName="p" Property="RenderTransform">
                  <Setter.Value><RotateTransform Angle="180"/></Setter.Value>
                </Setter>
              </Trigger>
            </ControlTemplate.Triggers>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>
  </Window.Resources>
  <!-- one rounded card whose left border is the 4 px stripe: WPF curves
       the inner edge of a wider border too, so the stripe narrows smoothly
       into the 1 px outline at the corners -->
  <Border Margin="16" CornerRadius="10" Background="{DynamicResource Card}"
          BorderBrush="{DynamicResource @STRIPE@}" BorderThickness="4,1,1,1">
    <Border.Effect>
      <DropShadowEffect BlurRadius="20" ShadowDepth="3" Direction="270" Opacity="0.22" Color="Black"/>
    </Border.Effect>
    <DockPanel>
      <Grid DockPanel.Dock="Top">
        <Grid.ColumnDefinitions>
          <ColumnDefinition Width="*"/>
          <ColumnDefinition Width="Auto"/>
        </Grid.ColumnDefinitions>
        <StackPanel Grid.Column="0" Margin="16,12,4,16">
          <TextBlock x:Name="TitleText" Style="{StaticResource Head}" Margin="0" TextWrapping="Wrap"/>
          <TextBlock x:Name="BodyText" Style="{StaticResource Hint}" Margin="0,4,0,0"/>
          <CheckBox x:Name="Check" FontSize="11.5" Foreground="{DynamicResource Fg2}" Margin="0,8,0,0" Visibility="Collapsed"/>
          <WrapPanel x:Name="Buttons" Margin="0,12,0,0" Visibility="Collapsed"/>
        </StackPanel>
        <StackPanel Grid.Column="1" Orientation="Horizontal" VerticalAlignment="Top" Margin="0,8,8,0">
          <ToggleButton x:Name="ExpandButton" Style="{StaticResource Expand}" Margin="0,0,4,0"
                        ToolTip="Show the elements" Visibility="Collapsed"/>
          <Button x:Name="CloseButton" Style="{StaticResource BtnClear}" Margin="0" ToolTip="Close"/>
        </StackPanel>
      </Grid>
      <!-- the expanded list; its height is capped in code (half the screen) -->
      <Border x:Name="Details" Visibility="Collapsed" BorderBrush="{DynamicResource Line}" BorderThickness="0,1,0,0">
        <ScrollViewer x:Name="DetailsScroll" VerticalScrollBarVisibility="Auto" HorizontalScrollBarVisibility="Disabled">
          <StackPanel x:Name="DetailRows" Margin="16,8,12,12"/>
        </ScrollViewer>
      </Border>
    </DockPanel>
  </Border>
</Window>
'''


class Detail(object):
    """One line of an expanded notice: an element, where it is, where it
    should go. why: set when it cannot move (the Transfer button is off)."""

    def __init__(self, eid, label, src, dst, why=None):
        self.eid = eid
        self.label = label
        self.src = src
        self.dst = dst
        self.why = why


class Notice(object):
    """One notice. buttons = [(label, callback(checked), primary)].

    details = [Detail] adds the expand button. on_show(eid) and
    on_move(eid, done) act on one line; on_move calls done(moved) when the
    element has moved (or not). retitle(left) gives the title once some
    lines moved. move=(from, to) workset names: the title is drawn as
    "from -> to", from in red and to in green."""
    EXPANDED_WIDTH = 600
    MAX_DETAILS = 500

    def __init__(self, title, body='', kind=KIND_INFO, buttons=None,
                 check_text=None, key=None, seconds=None,
                 details=None, on_show=None, on_move=None, retitle=None, move=None):
        self.title = title
        self.move = move
        self.body = body
        self.kind = kind
        self.buttons = buttons or []
        self.check_text = check_text
        self.key = key or title
        self.seconds = seconds
        self.details = details or []
        self.on_show = on_show
        self.on_move = on_move
        self.retitle = retitle


class Notifier(object):
    DEDUPE_SECONDS = 20
    MAX_QUEUE = 6

    def __init__(self, main_hwnd=None, seconds_getter=None):
        self.main_hwnd = main_hwnd
        self.seconds_getter = seconds_getter
        self.queue = []
        self.current = None
        self.recent = {}

    # ------------------------------------------------------------------
    def show(self, notice):
        now = time.time()
        last = self.recent.get(notice.key)
        if last is not None and now - last < self.DEDUPE_SECONDS:
            return
        for queued in self.queue:
            if queued.key == notice.key:
                return
        self.recent[notice.key] = now
        if len(self.queue) >= self.MAX_QUEUE:
            self.queue.pop(0)
        self.queue.append(notice)
        if self.current is None:
            self._next()

    def close_all(self):
        self.queue = []
        if self.current is not None:
            try:
                self.current['win'].Close()
            except Exception:
                pass
        self.current = None

    # ------------------------------------------------------------------
    def _seconds(self, notice):
        if notice.seconds:
            return notice.seconds
        try:
            return int(self.seconds_getter()) if self.seconds_getter else 5
        except Exception:
            return 5

    def _xaml(self, kind):
        return theme.compose(TOAST_XAML.replace('@STRIPE@', STRIPES.get(kind, 'Accent')))

    def _next(self):
        self.current = None
        while self.queue:
            notice = self.queue.pop(0)
            try:
                self._open(notice)
                return
            except Exception:
                self.current = None
                continue

    def _open(self, notice):
        win = XamlReader.Parse(self._xaml(notice.kind))
        state = {'win': win, 'notice': notice, 'closing': False, 'done': False}
        self.current = state

        title = win.FindName('TitleText')
        if notice.move:
            self._move_title(win, title, notice.move)
        else:
            title.Text = notice.title
        body = win.FindName('BodyText')
        if notice.body:
            body.Text = notice.body
        else:
            body.Visibility = Visibility.Collapsed
        check = win.FindName('Check')
        if notice.check_text:
            check.Content = notice.check_text
            check.Visibility = Visibility.Visible
        panel = win.FindName('Buttons')
        if notice.buttons:
            panel.Visibility = Visibility.Visible
            for label, callback, primary in notice.buttons:
                btn = Button()
                btn.Content = label
                btn.Style = win.FindResource('Primary' if primary else 'Secondary')
                btn.Click += self._make_click(state, callback)
                panel.Children.Add(btn)
        win.FindName('CloseButton').Click += self._make_click(state, None)
        if notice.details:
            expand = win.FindName('ExpandButton')
            expand.Visibility = Visibility.Visible
            expand.Checked += lambda s, e: self._expand(state, True)
            expand.Unchecked += lambda s, e: self._expand(state, False)

        try:
            if self.main_hwnd:
                WindowInteropHelper(win).Owner = self.main_hwnd
        except Exception:
            pass

        timer = DispatcherTimer()
        timer.Interval = TimeSpan.FromSeconds(self._seconds(notice))
        timer.Tick += lambda s, e: self._fade_out(state)
        state['timer'] = timer

        win.MouseEnter += lambda s, e: self._pause(state)
        win.MouseLeave += lambda s, e: self._resume(state)
        win.Closed += lambda s, e: self._closed(state)

        win.Show()
        self._place(win)
        self._fade(win, 0.0, 1.0, 220)
        timer.Start()

    def _make_click(self, state, callback):
        def handler(sender, args):
            checked = False
            try:
                checked = bool(state['win'].FindName('Check').IsChecked)
            except Exception:
                pass
            self._close(state)
            if callback is not None:
                try:
                    callback(checked)
                except Exception:
                    pass
            elif state['notice'].check_text and checked:
                # closing with "don't ask again" ticked counts as the
                # first secondary button with the box ticked
                for label, cb, primary in state['notice'].buttons:
                    if not primary:
                        try:
                            cb(checked)
                        except Exception:
                            pass
                        break
        return handler

    def _place(self, win):
        try:
            hwnd = self.main_hwnd if self.main_hwnd else WindowInteropHelper(win).Handle
            screen = WinForms.Screen.FromHandle(hwnd)
        except Exception:
            screen = WinForms.Screen.PrimaryScreen
        area = screen.WorkingArea
        sx = sy = 1.0
        try:
            source = PresentationSource.FromVisual(win)
            matrix = source.CompositionTarget.TransformToDevice
            sx, sy = matrix.M11, matrix.M22
        except Exception:
            pass
        win.UpdateLayout()
        win.Left = area.Right / sx - win.ActualWidth - 4
        win.Top = area.Bottom / sy - win.ActualHeight - 4

    # ------------------------------------------------------------------
    # expanded: the same card lists the elements and stays open
    # ------------------------------------------------------------------
    def _expand(self, state, on):
        win = state['win']
        notice = state['notice']
        details = win.FindName('Details')
        expand = win.FindName('ExpandButton')
        if on:
            state['pinned'] = True
            self._pause(state)
            if not state.get('filled'):
                self._fill_details(state)
                state['filled'] = True
            win.Width = notice.EXPANDED_WIDTH
            details.Visibility = Visibility.Collapsed
            win.UpdateLayout()
            # the card never grows past half the screen: the list scrolls
            half = self._area_height(win) / 2.0
            win.FindName('DetailsScroll').MaxHeight = max(120.0, half - win.ActualHeight)
            details.Visibility = Visibility.Visible
            expand.ToolTip = 'Hide the elements'
        else:
            state['pinned'] = False
            details.Visibility = Visibility.Collapsed
            win.Width = 400
            expand.ToolTip = 'Show the elements'
            self._resume(state)
        self._place(win)

    def _area_height(self, win):
        try:
            hwnd = self.main_hwnd if self.main_hwnd else WindowInteropHelper(win).Handle
            area = WinForms.Screen.FromHandle(hwnd).WorkingArea
        except Exception:
            area = WinForms.Screen.PrimaryScreen.WorkingArea
        sy = 1.0
        try:
            sy = PresentationSource.FromVisual(win).CompositionTarget.TransformToDevice.M22
        except Exception:
            pass
        return area.Height / sy

    def _fill_details(self, state):
        win = state['win']
        notice = state['notice']
        rows = win.FindName('DetailRows')
        state['left'] = len(notice.details)
        for d in notice.details[:notice.MAX_DETAILS]:
            rows.Children.Add(self._detail_row(state, d))
        if len(notice.details) > notice.MAX_DETAILS:
            more = TextBlock()
            more.Text = u'The first {:,} of {:,}. Review lists them all.'.format(
                notice.MAX_DETAILS, len(notice.details))
            more.Style = win.FindResource('Small')
            more.Margin = Thickness(0, 8, 0, 0)
            rows.Children.Add(more)

    def _move_title(self, win, title, move):
        """from -> to, in the workset font: where it was in red, where it
        went in green."""
        title.FontFamily = win.FindResource('Mono')
        src, dst = move
        for text, brush in ((src, 'Danger'), (u'  \u2192  ', 'Fg2'), (dst, 'Good')):
            run = Run(text)
            run.SetResourceReference(Run.ForegroundProperty, brush)
            title.Inlines.Add(run)
        title.ToolTip = u'Moved from {} to {}'.format(src, dst)

    def _detail_row(self, state, d):
        win = state['win']
        notice = state['notice']
        grid = Grid()
        grid.Margin = Thickness(0, 6, 0, 6)
        for width in (GridLength(1, GridUnitType.Star), GridLength.Auto, GridLength.Auto):
            col = ColumnDefinition()
            col.Width = width
            grid.ColumnDefinitions.Add(col)

        text = StackPanel()
        text.VerticalAlignment = VerticalAlignment.Center
        name = TextBlock()
        name.Text = d.label
        name.ToolTip = u'{}  (Id {})'.format(d.label, d.eid)
        name.TextTrimming = TextTrimming.CharacterEllipsis
        name.SetResourceReference(TextBlock.ForegroundProperty, 'Fg')
        where = TextBlock()
        where.FontFamily = win.FindResource('Mono')
        where.FontSize = 11.5
        where.TextTrimming = TextTrimming.CharacterEllipsis
        where.Margin = Thickness(0, 2, 0, 0)
        src = Run(d.src)
        src.SetResourceReference(Run.ForegroundProperty, 'Fg2')
        arrow = Run(u'  \u2192  ')
        arrow.SetResourceReference(Run.ForegroundProperty, 'Fg2')
        dst = Run(d.dst)
        dst.FontWeight = FontWeights.SemiBold
        dst.SetResourceReference(Run.ForegroundProperty, 'AccentText')
        for run in (src, arrow, dst):
            where.Inlines.Add(run)
        where.ToolTip = u'{} \u2192 {}'.format(d.src, d.dst)
        text.Children.Add(name)
        text.Children.Add(where)
        grid.Children.Add(text)

        show = Button()
        show.Content = 'Show'
        show.Style = win.FindResource('BtnSmall')
        show.Margin = Thickness(12, 0, 0, 0)
        show.VerticalAlignment = VerticalAlignment.Center
        show.ToolTip = 'Select it and show it in a view.'
        Grid.SetColumn(show, 1)
        grid.Children.Add(show)
        if notice.on_show is not None:
            show.Click += lambda s, e: notice.on_show(d.eid)
        else:
            show.IsEnabled = False

        move = Button()
        move.Content = 'Transfer'
        move.Style = win.FindResource('BtnSmall')
        move.Margin = Thickness(8, 0, 0, 0)
        move.MinWidth = 72
        move.VerticalAlignment = VerticalAlignment.Center
        Grid.SetColumn(move, 2)
        grid.Children.Add(move)
        if d.why or notice.on_move is None:
            move.IsEnabled = False
            move.ToolTip = d.why
        else:
            move.ToolTip = u'Move it to {}.'.format(d.dst)
            move.Click += lambda s, e: self._move_one(state, d, move)
        return grid

    def _move_one(self, state, d, button):
        button.IsEnabled = False

        def done(moved):
            button.Content = 'Moved' if moved else 'Not moved'
            if not moved:
                button.ToolTip = 'Revit refused: checked out by someone else, in a group, or pinned.'
                return
            state['left'] = state.get('left', 1) - 1
            notice = state['notice']
            if notice.retitle is not None and not state['done']:
                try:
                    state['win'].FindName('TitleText').Text = notice.retitle(state['left'])
                except Exception:
                    pass
        try:
            state['notice'].on_move(d.eid, done)
        except Exception:
            done(False)

    def _fade(self, win, start, end, ms, done=None):
        anim = DoubleAnimation(start, end, Duration(TimeSpan.FromMilliseconds(ms)))
        if done is not None:
            anim.Completed += lambda s, e: done()
        win.BeginAnimation(UIElement.OpacityProperty, anim)

    def _pause(self, state):
        if state['done']:
            return
        state['timer'].Stop()
        state['closing'] = False
        win = state['win']
        win.BeginAnimation(UIElement.OpacityProperty, None)
        win.Opacity = 1.0

    def _resume(self, state):
        if state['done'] or state.get('pinned'):
            return
        state['timer'].Stop()
        state['timer'].Start()

    def _fade_out(self, state):
        state['timer'].Stop()
        if state['done'] or state.get('pinned'):
            return
        state['closing'] = True

        def finish():
            if state['closing']:
                self._close(state)
        self._fade(state['win'], state['win'].Opacity, 0.0, 450, finish)

    def _close(self, state):
        if state['done']:
            return
        state['done'] = True
        try:
            state['timer'].Stop()
        except Exception:
            pass
        try:
            state['win'].Close()
        except Exception:
            self._closed(state)

    def _closed(self, state):
        state['done'] = True
        if self.current is state:
            self.current = None
            self._next()
