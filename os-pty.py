#!/usr/bin/env python3
# os-pty.py — VTE-based terminal with wallpaper mode and translucency v26.12-alpha
# https://github.com/pcpropalo/os-pty
# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 pcpropalo
# Developed with AI tools
# deps: python-gobject gtk3 vte3; optionally gtk-layer-shell (Wayland; wlroots/KDE)
# Usage: os-pty.py [OPTION…] [-- COMMAND …]
### Example wallpaper/translucency mode: ./os-pty.py -b -g 0.96 0.96 -p 30 30 -t 0


import fcntl
import os
import pty
import re
import shlex
import signal
import struct
import subprocess
import sys
import termios
import threading
import warnings


try:
    import gi
    gi.require_version('Gtk', '3.0')
    gi.require_version('Vte', '2.91')
    from gi.repository import Gtk, Gdk, GLib, Pango, Vte
    GTK_OK = True
except Exception:
    GTK_OK = False

try:
    gi.require_version('GLibUnix', '2.0')
    from gi.repository import GLibUnix
except Exception:
    GLibUnix = None

try:
    gi.require_version('GtkLayerShell', '0.1')
    from gi.repository import GtkLayerShell
    LAYER_SHELL_OK = True
except Exception:
    LAYER_SHELL_OK = False

APP = 'os-pty'

# ---------------- configuration ----------------

WIN_W_FRAC = 0.8           # window width, fraction of the monitor
WIN_H_FRAC = 0.8           # window height, fraction of the monitor
WALLPAPER_MODE = False     # behind all windows (X11: type_hint DESKTOP; Wayland: layer-shell
                           # BOTTOM — wlroots compositors and KDE; Weston/GNOME — no)
WALLPAPER_MONITOR = 0      # monitor index for wallpaper mode (0 = primary)
WALLPAPER_KEYBOARD_MODE = 'on_demand'  # Wayland wallpaper: on_demand — focus on click # exclusive — grab the keyboard
NO_DECORATIONS = True      # no frame or title bar
SHOW_IN_TASKBAR = True     # show in the taskbar
SHOW_IN_PAGER = False      # show in the desktop pager
STICK_WORKSPACES = True    # sticky on all workspaces (X11; Wayland wallpaper is visible
                           # on all of the monitor workspaces even without this)
WINDOW_ICON = 'guake'      # icon name from the GTK theme
SHOW_SCROLLBAR = False     # terminal scrollbar
SPLIT_ENABLED = False      # two terminals left/right, False — a single one
SPLIT_LEFT_FRAC = 0.5      # left terminal fraction of the window width
SCROLLBACK_LINES = 5000    # scrollback buffer, lines
FONT = 'Monospace 15'      # Pango font
CURSOR_SHAPE = 'ibeam'     # cursor shape: block | ibeam | underline
CURSOR_BLINK = True        # cursor blink
BG_ALPHA = 0.99            # background opacity 0..1 (a compositing manager is required)
NO_COLOR = False           # False — the palette below is applied
BG_COLOR = '#2C2C2C'       # background color
FG_COLOR = '#dbdbdb'       # text color
CURSOR_COLOR = '#FF1744'   # cursor color
BOLD_COLOR = '#FFC400'     # bold text color
HIGHLIGHT_FG = '#151515'   # selection text color
HIGHLIGHT_BG = '#FFC400'   # selection background color
PALLETTE = (               # 16 ANSI colors (8 + 8 bright), Material Design
    '#151515', '#EF5350', '#66BB6A', '#D4E157',
    '#42A5F5', '#7E57C2', '#26C6DA', '#dbdbdb',
    '#BDBDBD', '#FF1744', '#9CCC65', '#FFEE58',
    '#29B6F6', '#AB47BC', '#26C6DA', '#EDEDEB',
)
MENU_BASE_BG = BG_COLOR #PALLETTE[0]
MENU_BASE_FG = FG_COLOR #PALLETTE[7]
DEFAULT_SHELL = os.environ.get('SHELL') or '/bin/bash'
COMMAND = []               # argv instead of a login shell; example: ['htop']
WORKDIR = ''               # child process working directory; '' — current
START_POS = None           # None — centered, otherwise set at startup with -p +x +y
SINGLE_INSTANCE = True     # forbid parallel instances

HOTKEY_COPY = '<Control><Shift>c'         # copy
HOTKEY_PASTE = '<Control><Shift>v'        # paste
HOTKEY_QUIT = '<Control><Shift>q'         # quit
HOTKEY_SPLIT = '<Control><Shift>s'        # split window
HOTKEY_CLEAR = '<Control><Shift>r'        # clear buffer
HOTKEY_NEXT = '<Control><Shift>t'         # next pane
HOTKEY_FIND = '<Control><Shift>f'         # search the buffer
HOTKEY_FULLSCREEN = 'F11'                 # fullscreen
HOTKEY_ZOOM_IN = '<Control>equal'
HOTKEY_ZOOM_OUT = '<Control>minus'
HOTKEY_ZOOM_RESET = '<Control>0'
URL_PATTERN = r'(https?|ftp|file)://\S+|www\.\S+|mailto:\S+'

ABORT_GRACE_SEC = 5.0      # SIGTERM → wait → SIGKILL

PTYENV = dict(os.environ, LC_ALL='C.UTF-8', LANG='C.UTF-8', TERM='xterm-256color')
LOCK_PATH = f'/tmp/{APP}-{os.getuid()}.lock'

# ---------------- menu styling ----------------


def css_rgba(hex_color, alpha):
    color = Gdk.RGBA()
    color.parse(hex_color)
    return 'rgba({}, {}, {}, {})'.format(
        round(color.red * 255),
        round(color.green * 255),
        round(color.blue * 255),
        alpha)


def attach_rgba_visual(widget):

    try:
        screen = widget.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None and screen.is_composited():
            widget.set_visual(visual)
            return True
    except Exception:
        pass
    return False


def build_css(rounded=True):
    radius = 'border-radius: 8px;' if rounded else ''
    border = f'border: 1px solid {MENU_BASE_FG};' if rounded else ''
    return f'''
window {{ background-color: transparent; }}
#menuwin {{
    background-color: {MENU_BASE_BG};
    {radius}
    {border}
    padding: 4px 0px;
}}
#menuwin label {{
    color: {MENU_BASE_FG};
}}
#menuwin .hint {{ opacity: 0.62; }}
#menuwin .state {{ opacity: 0.62; }}
#menuwin separator {{
    background-color: {css_rgba(MENU_BASE_FG, 0.25)};
    margin: 4px 8px;
    min-height: 1px;
    border: none;
}}
#menuwin menuitem {{
    background-color: transparent;
    color: {MENU_BASE_FG};
    border-radius: 5px;
    padding: 4px 12px;
    margin: 0px 8px;
}}
#menuwin menuitem:hover {{
    background-color: {css_rgba(MENU_BASE_FG, 0.15)};
    color: {MENU_BASE_BG};
}}
#menuwin menuitem:disabled {{
    color: {css_rgba(MENU_BASE_FG, 0.45)};
    background-color: transparent;
}}
#menuwin button {{
    background-color: transparent;
    border: none;
    border-radius: 5px;
    color: {MENU_BASE_FG};
    padding: 4px 12px;
    box-shadow: none;
}}
#menuwin button:hover {{
    background-color: {css_rgba(MENU_BASE_FG, 0.15)};
    color: {MENU_BASE_BG};
}}
#menuwin button:disabled {{
    color: {css_rgba(MENU_BASE_FG, 0.45)};
    background-color: transparent;
}}
#menuwin entry {{
    color: {MENU_BASE_FG};
    background-color: {css_rgba(MENU_BASE_FG, 0.10)};
    border: none;
    border-radius: 5px;
    padding: 4px 8px;
    box-shadow: none;
}}
#menuwin entry selection {{
    background-color: {MENU_BASE_FG};
    color: {MENU_BASE_BG};
}}
'''


# ---------------- PTY runner ----------------

class PtyRunner:
    def __init__(self, argv, on_done, env=None, cwd=None, size=(24, 80)):
        self.on_done = on_done
        self._aborted = False
        self._kill_timer = None
        self._master, slave = pty.openpty()
        self.set_winsize(self._master, size[0], size[1])
        self._proc = self.start(argv, env or PTYENV,
                                 cwd or os.getcwd(), slave)
        os.close(slave)

    def start(self, argv, env, cwd, slave):
        try:
            return subprocess.Popen(
                argv, stdin=slave, stdout=slave, stderr=slave,
                start_new_session=True, env=env, cwd=cwd, close_fds=True)
        except FileNotFoundError:
            local = self.resolve_local(argv[0], cwd)
            if local is None:
                raise
            return subprocess.Popen(
                [local] + argv[1:], stdin=slave, stdout=slave,
                stderr=slave, start_new_session=True, env=env,
                cwd=cwd, close_fds=True)

    @staticmethod
    def resolve_local(name, cwd):
        if os.sep in name:
            return None
        path = os.path.join(cwd, name)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
        return None

    @staticmethod
    def set_winsize(fd, rows, cols):
        try:
            fcntl.ioctl(fd, termios.TIOCSWINSZ,
                        struct.pack('HHHH', rows, cols, 0, 0))
        except OSError:
            pass

    @property
    def master_fd(self):
        return self._master

    @property
    def alive(self):
        return self._proc.poll() is None

    def resize(self, rows, cols):
        self.set_winsize(self._master, rows, cols)

    def abort(self):
        if self._aborted:
            return
        self._aborted = True
        self.signal(signal.SIGTERM)
        self._kill_timer = threading.Timer(
            ABORT_GRACE_SEC, lambda: self.signal(signal.SIGKILL))
        self._kill_timer.daemon = True
        self._kill_timer.start()

    def signal(self, sig):
        if self._proc.poll() is None:
            try:
                os.killpg(os.getpgid(self._proc.pid), sig)
            except ProcessLookupError:
                pass

    def close(self):
        if self._kill_timer is not None:
            self._kill_timer.cancel()
            self._kill_timer = None
        try:
            os.close(self._master)
        except OSError:
            pass


# ---------------- terminal panel ----------------


class TerminalPanel:
    def __init__(self, argv=None, cwd=None):
        self.argv = argv or [DEFAULT_SHELL, '-l']
        self.cwd = cwd or WORKDIR or None
        self._runner = None
        self._closed = False
        self._spawned = False
        self.on_exited = None
        self.on_context_menu = None

        self.term = Vte.Terminal()
        self.term.set_scrollback_lines(SCROLLBACK_LINES)
        self.term.set_font(Pango.FontDescription.from_string(FONT))
        shapes = {'block': Vte.CursorShape.BLOCK,
                  'ibeam': Vte.CursorShape.IBEAM,
                  'underline': Vte.CursorShape.UNDERLINE}
        self.term.set_cursor_shape(shapes.get(CURSOR_SHAPE, Vte.CursorShape.BLOCK))
        self.term.set_cursor_blink_mode(
            Vte.CursorBlinkMode.ON if CURSOR_BLINK else Vte.CursorBlinkMode.OFF)
        if NO_COLOR:
            self.apply_transparency()
        else:
            self.apply_palette()
        self.add_url_match()
        self.term.connect('child-exited', self.on_child_exited)
        self.term.connect('eof', self.on_eof)
        self.term.connect('size-allocate', self.on_size_allocate)
        self.term.connect('button-press-event', self.on_button_press)

        self.scroll = Gtk.ScrolledWindow()
        v_policy = Gtk.PolicyType.AUTOMATIC if SHOW_SCROLLBAR else Gtk.PolicyType.NEVER
        self.scroll.set_policy(Gtk.PolicyType.NEVER, v_policy)
        self.scroll.add(self.term)

    def add_url_match(self):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                regex = GLib.Regex.new(URL_PATTERN, 0, 0)
                self.term.match_add_gregex(regex, 0)
        except Exception:
            pass

    def apply_transparency(self):
        try:
            bg = self.term.get_color_background_for_draw()
            bg.alpha = BG_ALPHA
            self.term.set_colors(None, bg, None)
        except (TypeError, AttributeError):
            pass

    def apply_palette(self):
        bg = Gdk.RGBA()
        bg.parse(BG_COLOR)
        bg.alpha = BG_ALPHA
        fg = Gdk.RGBA()
        fg.parse(FG_COLOR)
        palette = []
        for hex_color in PALLETTE:
            color = Gdk.RGBA()
            color.parse(hex_color)
            palette.append(color)
        self.term.set_colors(fg, bg, palette)
        cursor = Gdk.RGBA()
        cursor.parse(CURSOR_COLOR)
        self.term.set_color_cursor(cursor)
        bold = Gdk.RGBA()
        bold.parse(BOLD_COLOR)
        self.term.set_color_bold(bold)
        hl_bg = Gdk.RGBA()
        hl_bg.parse(HIGHLIGHT_BG)
        try:
            self.term.set_color_highlight(hl_bg)
        except (TypeError, AttributeError):
            pass
        hl_fg = Gdk.RGBA()
        hl_fg.parse(HIGHLIGHT_FG)
        try:
            self.term.set_color_highlight_foreground(hl_fg)
        except (TypeError, AttributeError):
            pass

    def spawn(self):
        try:
            self._runner = PtyRunner(
                self.argv, on_done=self.on_done, cwd=self.cwd,
                size=(self.term.get_row_count(), self.term.get_column_count()))
            pty_obj = Vte.Pty.new_foreign_sync(self._runner.master_fd)
        except Exception as exc:
            self._runner = None
            message = f'os-pty: could not start {" ".join(self.argv)}: {exc}'
            self.term.feed((message + '\r\n\r\n').encode('utf-8'))
            print(message, file=sys.stderr)
            return
        self.term.set_pty(pty_obj)

    def on_size_allocate(self, _widget, _alloc):
        if self._runner is None:
            if not self._spawned:
                self._spawned = True
                self.spawn()
            return
        if not self._runner.alive:
            return
        self._runner.resize(self.term.get_row_count(),
                            self.term.get_column_count())

    def on_child_exited(self, _term):
        self.cleanup(self.term.get_child_exit_status())

    def on_eof(self, _term):
        if not self._closed:
            self.cleanup(0)

    def on_done(self, rc, was_aborted):
        pass

    def on_button_press(self, _term, event):
        if event.button == 3 and self.on_context_menu is not None:
            self.on_context_menu(self, event)
            return True
        return False

    def cleanup(self, rc):
        if self._closed:
            return
        self._closed = True
        if self._runner is not None:
            self._runner.abort()
            self._runner.close()
            self._runner = None
        if self.on_exited:
            self.on_exited(rc)

    def copy(self):
        self.term.copy_clipboard()

    def paste(self):
        self.term.paste_clipboard()

    def clear(self):
        self.term.reset(True, True)

    def grab_focus(self):
        self.term.grab_focus()

    @property
    def widget(self):
        return self.scroll

    @property
    def alive(self):
        return self._runner is not None and self._runner.alive

    def abort(self):
        if self._runner is not None:
            self._runner.abort()


# ---------------- context menu ----------------


def accel_label(spec):
    if not spec:
        return ''
    mods = []
    key = spec
    for token, name in (('<Control>', 'Ctrl'), ('<Primary>', 'Ctrl'),
                        ('<Shift>', 'Shift'), ('<Alt>', 'Alt'),
                        ('<Super>', 'Super')):
        if token in key:
            mods.append(name)
            key = key.replace(token, '')
    key = key.strip('<>')
    if key == 'plus':
        key = '+'
    elif key == 'minus':
        key = '-'
    elif key == 'equal':
        key = '='
    if len(key) == 1:
        key = key.upper()
    return '+'.join(mods + [key])


class ContextMenu:

    def __init__(self, app, panel, event=None):
        self.app = app
        self.panel = panel
        self.link = self.link_at(event)

        self.menu = Gtk.Menu()
        self.menu.set_name('menuwin')
        attach_rgba_visual(self.menu)

        state = ' · '.join(app.status_parts())
        if state:
            item = Gtk.MenuItem(sensitive=False)
            label = Gtk.Label(label=state, halign=Gtk.Align.START, xalign=0.0)
            label.get_style_context().add_class('state')
            item.add(label)
            self.menu.append(item)
            self.menu.append(Gtk.SeparatorMenuItem())

        for text, hint, callback, sensitive in self.action_rows():
            item = Gtk.MenuItem(sensitive=sensitive)
            grid = Gtk.Grid()
            grid.set_column_spacing(8)
            text_label = Gtk.Label(label=text, halign=Gtk.Align.START,
                                   xalign=0.0)
            text_label.set_hexpand(True)
            grid.attach(text_label, 0, 0, 1, 1)
            hint_label = Gtk.Label(label=hint, halign=Gtk.Align.END,
                                   valign=Gtk.Align.CENTER)
            hint_label.get_style_context().add_class('hint')
            grid.attach(hint_label, 1, 0, 1, 1)
            item.add(grid)
            item.connect('activate',
                         lambda _item, cb=callback: self.activate(cb))
            self.menu.append(item)

        self.menu.connect('destroy', self.on_destroyed)

    def link_at(self, event):
        if event is None:
            return None
        term = self.panel.term
        try:
            link = term.get_hyperlink_at_position(int(event.x), int(event.y))
            if link:
                return link
        except Exception:
            pass
        try:
            result = term.match_check_event(event)
            if result and result[0]:
                return result[0]
        except Exception:
            pass
        return None

    def action_rows(self):
        app = self.app
        panel = self.panel
        split = app.split_active()
        rows = []
        if self.link:
            rows.append(('Open link', '',
                         lambda: app.open_uri(self.link), True))
        rows.append(('Copy', accel_label(HOTKEY_COPY),
                     lambda: panel.copy(), panel.term.get_has_selection()))
        rows.append(('Paste', accel_label(HOTKEY_PASTE),
                     lambda: panel.paste(), True))
        if split:
            rows.append(('Close right pane', accel_label(HOTKEY_SPLIT),
                         app.close_right_panel, True))
            rows.append(('Close left pane', '',
                         app.close_left_panel, True))
            rows.append(('Next pane', accel_label(HOTKEY_NEXT),
                         lambda: app.switch_focus(1), True))
        else:
            rows.append(('Split vertically', accel_label(HOTKEY_SPLIT),
                         app.toggle_split, True))
        rows.append(('Zoom in', accel_label(HOTKEY_ZOOM_IN),
                     app.zoom_in, True))
        rows.append(('Zoom out', accel_label(HOTKEY_ZOOM_OUT),
                     app.zoom_out, True))
        rows.append(('Actual size', accel_label(HOTKEY_ZOOM_RESET),
                     app.zoom_reset, True))
        rows.append(('Find', accel_label(HOTKEY_FIND),
                     lambda: app.show_search(panel), True))
        rows.append(('Clear buffer', accel_label(HOTKEY_CLEAR),
                     lambda: panel.clear(), True))
        rows.append(('Fullscreen', accel_label(HOTKEY_FULLSCREEN),
                     app.toggle_fullscreen, True))
        rows.append(('Quit', accel_label(HOTKEY_QUIT), app.win.destroy, True))
        return rows

    def popup(self, event):
        self.menu.attach_to_widget(self.app.win, None)
        self.menu.show_all()
        self.menu.popup_at_pointer(event)

    def activate(self, callback):
        handled = callback()
        if handled is not True and self.app.menu is self:
            GLib.idle_add(self.app.focus_active)

    def destroy(self):
        self.menu.destroy()

    def on_destroyed(self, *_args):
        if self.app.menu is self:
            self.app.menu = None


# ---------------- main window ----------------


def scaled_font(value):
    base = Pango.FontDescription.from_string(FONT)
    size = base.get_size()
    if size <= 0:
        return base, 1.0
    scaled = max(6 * 1024, min(72 * 1024, int(size * value)))
    base.set_size(scaled)
    return base, scaled / size


def detect_backend():
    display = Gdk.Display.get_default()
    if display is None:
        return None
    name = type(display).__name__
    if 'X11' in name:
        return 'x11'
    if 'Wayland' in name:
        return 'wayland'
    return None


class MainWindow:
    def __init__(self):
        self.panels = []
        self.active_index = 0
        self._fullscreen = False
        self.menu = None
        self._search_panel = None
        self.zoom = 1.0
        self.font_desc = Pango.FontDescription.from_string(FONT)

        self.win = Gtk.Window(title=APP)
        self.win.set_decorated(not NO_DECORATIONS)
        self.win.set_skip_taskbar_hint(not SHOW_IN_TASKBAR)
        self.win.set_skip_pager_hint(not SHOW_IN_PAGER)
        if WINDOW_ICON:
            try:
                self.win.set_icon_name(WINDOW_ICON)
            except Exception:
                pass
        self.win.set_size_request(0, 0)

        screen = Gdk.Screen.get_default()
        rounded = False
        if screen is not None:
            rgba_visual = screen.get_rgba_visual()
            if rgba_visual is not None and screen.is_composited():
                self.win.set_visual(rgba_visual)
                self.win.set_app_paintable(True)
                rounded = True

        mon_x, mon_y, mon_w, mon_h = self.monitor_geometry(WALLPAPER_MONITOR)
        w = int(mon_w * WIN_W_FRAC)
        h = int(mon_h * WIN_H_FRAC)
        self.win.set_default_size(w, h)

        backend = detect_backend()
        wallpaper_applied = False
        layer_supported = (LAYER_SHELL_OK and hasattr(GtkLayerShell, 'is_supported')
                           and GtkLayerShell.is_supported())
        if WALLPAPER_MODE and backend == 'x11':
            self.win.set_type_hint(Gdk.WindowTypeHint.DESKTOP)
            if STICK_WORKSPACES:
                self.win.stick()
            self.win.set_keep_below(True)
            if START_POS is not None:
                self.win.move(mon_x + START_POS[0], mon_y + START_POS[1])
            else:
                self.win.move(mon_x, mon_y)
            wallpaper_applied = True
        elif WALLPAPER_MODE and backend == 'wayland' and layer_supported:
            GtkLayerShell.init_for_window(self.win)
            GtkLayerShell.set_layer(self.win, GtkLayerShell.Layer.BOTTOM)
            GtkLayerShell.set_keyboard_mode(
                self.win,
                GtkLayerShell.KeyboardMode.EXCLUSIVE
                if WALLPAPER_KEYBOARD_MODE == 'exclusive'
                else GtkLayerShell.KeyboardMode.ON_DEMAND)
            monitor = self.monitor_object(WALLPAPER_MONITOR)
            if monitor is not None:
                GtkLayerShell.set_monitor(self.win, monitor)
            if START_POS is not None:
                GtkLayerShell.set_anchor(self.win, GtkLayerShell.Edge.TOP, True)
                GtkLayerShell.set_anchor(self.win, GtkLayerShell.Edge.LEFT, True)
                GtkLayerShell.set_anchor(self.win, GtkLayerShell.Edge.BOTTOM, False)
                GtkLayerShell.set_anchor(self.win, GtkLayerShell.Edge.RIGHT, False)
                GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.LEFT,
                                         START_POS[0])
                GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.TOP,
                                         START_POS[1])
                self.win.set_size_request(w, h)
                self.win.resize(1, 1)
            else:
                GtkLayerShell.set_anchor(self.win, GtkLayerShell.Edge.TOP, True)
                GtkLayerShell.set_anchor(self.win, GtkLayerShell.Edge.BOTTOM, True)
                GtkLayerShell.set_anchor(self.win, GtkLayerShell.Edge.LEFT, True)
                GtkLayerShell.set_anchor(self.win, GtkLayerShell.Edge.RIGHT, True)
                margin_x = int(mon_w * (1 - WIN_W_FRAC) / 2)
                margin_y = int(mon_h * (1 - WIN_H_FRAC) / 2)
                GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.LEFT, margin_x)
                GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.RIGHT, margin_x)
                GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.TOP, margin_y)
                GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.BOTTOM, margin_y)
            wallpaper_applied = True
        else:
            if START_POS is not None:
                self.win.move(mon_x + START_POS[0], mon_y + START_POS[1])
                if backend == 'wayland' and not WALLPAPER_MODE:
                    print('os-pty: -p is ignored on Wayland (the position of the '
                          'xdg window is set by the compositor)', file=sys.stderr)
            else:
                self.win.move(mon_x + (mon_w - w) // 2,
                              mon_y + (mon_h - h) // 2)
        if WALLPAPER_MODE and not wallpaper_applied:
            if backend == 'wayland' and not layer_supported:
                desktop = os.environ.get('XDG_CURRENT_DESKTOP', '')
                print(f'os-pty: the Wayland compositor does not support layer-shell '
                      f'({desktop or "unknown"}). Wallpaper mode is available on '
                      f'wlroots compositors and KDE Plasma; Weston and GNOME/'
                      f'Mutter do not implement the zwlr_layer_shell_v1 protocol. '
                      f'Launching as a normal window.', file=sys.stderr)
            else:
                print(f'os-pty: wallpaper mode is unavailable on {backend} '
                      f'— launching as a normal window', file=sys.stderr)

        provider = Gtk.CssProvider()
        try:
            provider.load_from_data(build_css(rounded).encode('utf-8'))
            Gtk.StyleContext.add_provider_for_screen(
                Gdk.Screen.get_default(), provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        except Exception:
            pass

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.overlay = Gtk.Overlay()
        self.paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.build_search_bar()
        self.left_panel = self.make_panel()
        self.right_panel = None
        self.paned.pack1(self.left_panel.widget, resize=True, shrink=False)
        if SPLIT_ENABLED:
            self.enable_split()
        self.overlay.add(self.paned)
        self.overlay.add_overlay(self.search_bar)
        root.pack_start(self.overlay, True, True, 0)
        self.win.add(root)

        self.setup_accels()
        self.win.connect('destroy', self.on_destroy)
        self.win.connect('window-state-event', self.on_window_state)
        self.win.connect('notify::is-active', self.on_window_active)

        GLib.timeout_add(100, self.focus_initial)
        GLib.timeout_add(150, self.apply_split_position)

    def make_panel(self):
        panel = TerminalPanel(argv=COMMAND or None)
        panel.on_exited = lambda _rc: GLib.idle_add(self.on_panel_exited)
        panel.on_context_menu = self.show_menu
        panel.term.connect('button-press-event', self.on_term_button)
        self.panels.append(panel)
        panel.term.set_font(self.font_desc)
        return panel

    def setup_accels(self):
        self.accel = Gtk.AccelGroup()
        self.win.add_accel_group(self.accel)
        bindings = (
            (HOTKEY_COPY, lambda: self.do_on_active(lambda p: p.copy())),
            (HOTKEY_PASTE, lambda: self.do_on_active(lambda p: p.paste())),
            (HOTKEY_QUIT, lambda: self.win.destroy()),
            (HOTKEY_SPLIT, self.toggle_split),
            (HOTKEY_CLEAR, lambda: self.do_on_active(lambda p: p.clear())),
            (HOTKEY_NEXT, lambda: self.switch_focus(1)),
            (HOTKEY_FIND, lambda: self.show_search(self.active_panel())),
            (HOTKEY_FULLSCREEN, self.toggle_fullscreen),
            (HOTKEY_ZOOM_IN, self.zoom_in),
            (HOTKEY_ZOOM_OUT, self.zoom_out),
            (HOTKEY_ZOOM_RESET, self.zoom_reset),
        )
        for accel_str, callback in bindings:
            keyval, mod = Gtk.accelerator_parse(accel_str)
            if keyval == 0:
                continue
            self.accel.connect(keyval, mod, Gtk.AccelFlags.VISIBLE,
                               lambda *_a, cb=callback: (cb(), True)[1])

    def do_on_active(self, func):
        panel = self.active_panel()
        if panel:
            func(panel)

    def split_active(self):
        return self.right_panel is not None and self.right_panel.widget.get_visible()

    def enable_split(self):
        if self.right_panel is None:
            self.right_panel = self.make_panel()
            self.paned.pack2(self.right_panel.widget, resize=True, shrink=False)
            self.paned.show_all()
        else:
            self.right_panel.widget.show_all()
        GLib.timeout_add(50, self.apply_split_position)
        self.active_index = min(self.active_index, len(self.panels) - 1)
        self.focus_active()

    def toggle_split(self):
        if self.split_active():
            self.close_right_panel()
        else:
            self.enable_split()

    def close_right_panel(self):
        if self.right_panel is None:
            return
        panel = self.right_panel
        self.right_panel = None
        panel.on_exited = None
        if panel in self.panels:
            self.panels.remove(panel)
        self.paned.remove(panel.widget)
        if panel.alive:
            panel.abort()
        self.active_index = 0
        self.focus_active()

    def close_left_panel(self):
        if self.right_panel is None:
            return
        left = self.left_panel
        right = self.right_panel
        left.on_exited = None
        if left in self.panels:
            self.panels.remove(left)
        self.paned.remove(left.widget)
        self.paned.remove(right.widget)
        if left.alive:
            left.abort()
        self.left_panel = right
        self.right_panel = None
        self.paned.pack1(right.widget, resize=True, shrink=False)
        self.active_index = 0
        self.focus_active()

    def apply_split_position(self):
        if self.right_panel is None:
            return GLib.SOURCE_REMOVE
        w = self.win.get_allocated_width()
        if w > 1:
            self.paned.set_position(int(w * SPLIT_LEFT_FRAC))
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def on_panel_exited(self):
        if self.right_panel is not None and not self.right_panel.alive:
            self.paned.remove(self.right_panel.widget)
            if self.right_panel in self.panels:
                self.panels.remove(self.right_panel)
            self.right_panel = None
        if not self.left_panel.alive:
            self.win.destroy()
            return
        if self.active_index >= len(self.panels):
            self.active_index = 0
        self.focus_active()

    def monitor_object(self, monitor_index):
        display = Gdk.Display.get_default()
        if display is None:
            return None
        n = display.get_n_monitors()
        if monitor_index < 0 or monitor_index >= n:
            return display.get_primary_monitor() or display.get_monitor(0)
        return display.get_monitor(monitor_index)

    def monitor_geometry(self, monitor_index):
        monitor = self.monitor_object(monitor_index)
        if monitor is None:
            return 0, 0, 1280, 720
        geo = monitor.get_geometry()
        return geo.x, geo.y, geo.width, geo.height

    def focus_initial(self):
        if self.panels:
            self.panels[0].grab_focus()
        return GLib.SOURCE_REMOVE

    def focus_active(self):
        panel = self.active_panel()
        if panel:
            panel.grab_focus()

    def active_panel(self):
        if not self.panels:
            return None
        return self.panels[self.active_index]

    def switch_focus(self, direction):
        if len(self.panels) < 2:
            return
        self.active_index = (self.active_index + direction) % len(self.panels)
        self.focus_active()

    def toggle_fullscreen(self):
        if self._fullscreen:
            self.win.unfullscreen()
        else:
            self.win.fullscreen()

    def set_zoom(self, value):
        self.font_desc, self.zoom = scaled_font(value)
        for panel in self.panels:
            panel.term.set_font(self.font_desc)

    def zoom_in(self):
        self.set_zoom(self.zoom * 1.1)

    def zoom_out(self):
        self.set_zoom(self.zoom / 1.1)

    def zoom_reset(self):
        self.set_zoom(1.0)

    def status_parts(self):
        parts = []
        if WALLPAPER_MODE:
            parts.append('wallpaper')
        parts.append(f'alpha {BG_ALPHA:.2f}')
        if len(self.panels) > 1:
            parts.append(f'pane {self.active_index + 1}/{len(self.panels)}')
        return parts

    def show_menu(self, panel, event=None):
        if panel in self.panels:
            self.active_index = self.panels.index(panel)
        self.close_menu()
        self.menu = ContextMenu(self, panel, event)
        self.menu.popup(event)

    def close_menu(self):
        if self.menu is not None:
            self.menu.destroy()
            self.menu = None

    # ---------------- buffer search ----------------

    def build_search_bar(self):
        bar = Gtk.EventBox()
        bar.set_name('menuwin')
        attach_rgba_visual(bar)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        box.set_margin_top(4)
        box.set_margin_bottom(4)
        box.set_margin_start(4)
        box.set_margin_end(4)

        self.search_entry = Gtk.Entry()
        self.search_entry.set_width_chars(24)
        self.search_entry.set_hexpand(True)
        self.search_entry.connect('changed', self.on_search_changed)
        self.search_entry.connect('key-press-event', self.on_search_entry_key)
        box.pack_start(self.search_entry, True, True, 0)

        for text, hint, callback in (('Find next', 'Enter', self.find_next),
                                     ('Find previous', 'Shift+Enter',
                                      self.find_previous)):
            button = Gtk.Button(label=text)
            child = button.get_child()
            if child is not None:
                child.set_halign(Gtk.Align.START)
                child.set_xalign(0.0)
            button.connect('clicked', lambda _b, cb=callback: cb())
            box.pack_start(button, False, False, 0)
            hint_label = Gtk.Label(label=hint, halign=Gtk.Align.END,
                                   valign=Gtk.Align.CENTER)
            hint_label.get_style_context().add_class('hint')
            box.pack_start(hint_label, False, False, 0)

        bar.add(box)
        bar.connect('key-press-event', self.on_search_bar_key)
        bar.set_halign(Gtk.Align.END)
        bar.set_valign(Gtk.Align.START)
        bar.set_margin_top(8)
        bar.set_margin_end(8)
        bar.set_no_show_all(True)
        bar.hide()
        self.search_bar = bar
        return bar

    def show_search(self, panel):
        if panel is None:
            return False
        if panel in self.panels:
            self.active_index = self.panels.index(panel)
        self._search_panel = panel
        try:
            panel.term.search_set_wrap_around(True)
        except (TypeError, AttributeError):
            pass
        self.search_entry.set_text('')
        try:
            panel.term.search_set_regex(None, 0)
        except Exception:
            pass
        child = self.search_bar.get_child()
        if child is not None:
            child.show_all()
        self.search_bar.show()
        self.search_entry.grab_focus()
        return True

    def close_search(self, refocus=True):
        if not self.search_bar.get_visible():
            return
        self.search_bar.hide()
        panel = self._search_panel
        if panel is not None:
            try:
                panel.term.search_set_regex(None, 0)
            except Exception:
                pass
        if refocus:
            GLib.idle_add(self.focus_active)

    def on_search_changed(self, _entry):
        panel = self._search_panel
        if panel is None:
            return
        query = self.search_entry.get_text().strip()
        if not query:
            try:
                panel.term.search_set_regex(None, 0)
            except Exception:
                pass
            return
        #FIXME regular-expression support is not working
        regex = Vte.Regex.new_for_search(re.escape(query), -1, 0x8 | 0x400)
        panel.term.search_set_regex(regex, 0)

    def on_search_entry_key(self, _entry, event):
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if event.state & Gdk.ModifierType.SHIFT_MASK:
                self.find_previous()
            else:
                self.find_next()
            return True
        if event.keyval == Gdk.KEY_Escape:
            self.close_search()
            return True
        return False

    def on_search_bar_key(self, _bar, event):
        if event.keyval == Gdk.KEY_Escape:
            self.close_search()
            return True
        return False

    def find_next(self):
        panel = self._search_panel
        if panel is not None:
            panel.term.search_find_next()

    def find_previous(self):
        panel = self._search_panel
        if panel is not None:
            panel.term.search_find_previous()

    def on_term_button(self, _term, event):
        if event.button in (1, 2) and self.search_bar.get_visible():
            self.close_search(refocus=False)
        return False

    def on_window_active(self, *_args):
        if (not self.win.get_property('is-active')
                and self.search_bar.get_visible()):
            self.close_search(refocus=False)

    def open_uri(self, uri):
        if not uri:
            return
        uri = uri.rstrip('.,;:!?')
        if '://' not in uri and not uri.lower().startswith('mailto:'):
            uri = f'https://{uri}'
        try:
            Gtk.show_uri_on_window(self.win, uri, Gdk.CURRENT_TIME)
        except (AttributeError, TypeError, GLib.Error):
            try:
                Gtk.show_uri(self.win.get_screen(), uri, Gdk.CURRENT_TIME)
            except Exception:
                print(f'{APP}: could not open {uri}', file=sys.stderr)

    def on_window_state(self, _widget, event):
        self._fullscreen = bool(event.new_window_state & Gdk.WindowState.FULLSCREEN)

    def on_destroy(self, *_args):
        self.close_menu()
        self.close_search(refocus=False)
        for panel in self.panels:
            if panel.alive:
                panel.abort()
        Gtk.main_quit()
        return False


# ---------------- command line ----------------


def usage_text():
    wallpaper = 'enabled' if WALLPAPER_MODE else 'disabled'
    decor = 'borderless mode' if NO_DECORATIONS else 'with window frame'
    monitor = f'{WALLPAPER_MONITOR}' + (' (primary)' if WALLPAPER_MONITOR == 0 else '')
    return f'''Usage:
  os-pty.py [OPTION…] [-- COMMAND …]

Default profile options are configured in the script itself
(there is no configuration file).
The following options override the default profile values:
  -f     Font. Default '{FONT}'
  -b     Display the window behind all others — wallpaper mode. Default: {wallpaper}.
  -d     Decorations: show the window frame. Default: {decor}.
  -g     Window geometry: width and height as fractions of the monitor. Default: {WIN_W_FRAC} {WIN_H_FRAC}
  -p     Start position relative to the top-left corner of the window +x +y. Default: centered.
  -t     Background translucency 0..1. Default: {BG_ALPHA}
  -m     Monitor index for wallpaper mode. Default: {monitor}

  -c, -- Command: run the argument in the terminal instead of a login shell
  -w     Working directory of the child process. Default: current.
  -h, --help    This help
'''


def parse_args(argv):
    opts = {
        'font': FONT,
        'wallpaper': WALLPAPER_MODE,
        'decorated': not NO_DECORATIONS,
        'geo': (WIN_W_FRAC, WIN_H_FRAC),
        'pos': None,
        'alpha': BG_ALPHA,
        'monitor': WALLPAPER_MONITOR,
        'command': None,
        'workdir': WORKDIR or None,
    }

    def fail(message):
        print(f'{APP}: {message}', file=sys.stderr)
        print(f'{APP}: help — os-pty.py --help', file=sys.stderr)
        sys.exit(2)

    def take(i, n, opt):
        values = argv[i + 1:i + 1 + n]
        if len(values) < n:
            fail(f'{opt}: not enough arguments')
        return values

    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == '--':
            rest = argv[i + 1:]
            if opts['command'] is not None:
                fail('the -c and -- options are mutually exclusive')
            if rest:
                opts['command'] = rest
            break
        if arg in ('-h', '--help'):
            print(usage_text(), end='')
            sys.exit(0)
        if arg == '-f':
            (opts['font'],) = take(i, 1, '-f')
            i += 1
        elif arg == '-b':
            opts['wallpaper'] = True
        elif arg == '-d':
            opts['decorated'] = True
        elif arg == '-g':
            values = take(i, 2, '-g')
            try:
                w_frac, h_frac = float(values[0]), float(values[1])
            except ValueError:
                fail('-g: two numbers are required, e.g. -g 0.8 0.8')
            if not (0 < w_frac <= 1 and 0 < h_frac <= 1):
                fail('-g: monitor fractions must be in the range 0..1')
            opts['geo'] = (w_frac, h_frac)
            i += 2
        elif arg == '-p':
            values = take(i, 2, '-p')
            try:
                opts['pos'] = (int(values[0]), int(values[1]))
            except ValueError:
                fail('-p: two integers are required, e.g. -p +100 +50')
            i += 2
        elif arg == '-t':
            try:
                alpha = float(take(i, 1, '-t')[0])
            except ValueError:
                fail('-t: a number in the range 0..1 is required')
            if not (0 <= alpha <= 1):
                fail('-t: translucency must be in the range 0..1')
            opts['alpha'] = alpha
            i += 1
        elif arg == '-m':
            try:
                opts['monitor'] = int(take(i, 1, '-m')[0])
            except ValueError:
                fail('-m: an integer monitor index is required')
            if opts['monitor'] < 0:
                fail('-m: the monitor index cannot be negative')
            i += 1
        elif arg == '-c':
            if opts['command'] is not None:
                fail('the -c and -- options are mutually exclusive')
            (command,) = take(i, 1, '-c')
            opts['command'] = shlex.split(command)
            if not opts['command']:
                fail('-c: empty command')
            i += 1
        elif arg == '-w':
            (opts['workdir'],) = take(i, 1, '-w')
            i += 1
        elif arg.startswith('-') and arg != '-':
            fail(f'unknown option {arg}')
        else:
            if opts['command'] is not None:
                fail(f'stray argument {arg} — a command is already set with -c')
            opts['command'] = argv[i:]
            break
        i += 1

    if not opts['font'].strip():
        fail('-f: empty font name')
    if opts['workdir']:
        opts['workdir'] = os.path.expanduser(opts['workdir'])
        if not os.path.isdir(opts['workdir']):
            fail(f"-w: directory not found: {opts['workdir']}")
    return opts


def apply_overrides(opts):
    global FONT, WALLPAPER_MODE, NO_DECORATIONS, WIN_W_FRAC, WIN_H_FRAC
    global BG_ALPHA, WALLPAPER_MONITOR, COMMAND, WORKDIR, START_POS
    FONT = opts['font']
    WALLPAPER_MODE = opts['wallpaper']
    NO_DECORATIONS = not opts['decorated']
    WIN_W_FRAC, WIN_H_FRAC = opts['geo']
    BG_ALPHA = opts['alpha']
    WALLPAPER_MONITOR = opts['monitor']
    COMMAND = opts['command'] or []
    WORKDIR = opts['workdir'] or ''
    START_POS = opts['pos']


# ---------------- entry points ----------------


def acquire_instance_lock():
    try:
        fd = os.open(LOCK_PATH, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    apply_overrides(parse_args(argv))
    if not GTK_OK:
        print('os-pty: python-gobject, gtk3, vte3 are required.', file=sys.stderr)
        return 3
    if SINGLE_INSTANCE:
        lock = acquire_instance_lock()
        if lock is None:
            print(f'{APP}: another instance is already running', file=sys.stderr)
            return 9
    backend = detect_backend()
    if backend is None:
        print('os-pty: display backend could not be determined.', file=sys.stderr)
        return 3
    if backend == 'wayland' and WALLPAPER_MODE and not LAYER_SHELL_OK:
        print('os-pty: gtk-layer-shell not found — wallpaper mode on Wayland is '
              'unavailable. Install the gtk-layer-shell library and its '
              'PyGObject binding (wlroots compositors and KDE Plasma are '
              'supported; Weston and GNOME do not implement the '
              'zwlr_layer_shell_v1 protocol).', file=sys.stderr)
    win = MainWindow()

    def _sig_handler():
        win.win.destroy()
        return False

    if hasattr(GLib, 'unix_signal_add'):
        for sig in (signal.SIGINT, signal.SIGTERM):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, _sig_handler)
    elif GLibUnix is not None and hasattr(GLibUnix, 'signal_add'):
        for sig in (signal.SIGINT, signal.SIGTERM):
            GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, sig, _sig_handler)
    else:

        def _py_handler(_signum, _frame):
            GLib.idle_add(win.win.destroy)
        signal.signal(signal.SIGINT, _py_handler)
        signal.signal(signal.SIGTERM, _py_handler)
    win.win.show_all()
    Gtk.main()
    return 0


if __name__ == '__main__':
    sys.exit(main())
