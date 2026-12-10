## os-pty

os-pty is a minimal terminal — not a replacement for your everyday one.
It can sit behind other windows; with translucency it blends into the
desktop background, which is useful for keeping a long session visible
without getting in the way. Only one instance runs at a time by default,
the window is borderless and can split into two panes, and its size and
position are configurable. Single file, no installation required.

> Status **Alpha** (v26.12). Interfaces and CLI flags may change.

#### Demo
![screenshot](demo/os-pty.png)

#### Run
```shell
cd /tmp
curl -O https://raw.githubusercontent.com/pcpropalo/os-pty/main/os-pty.py
chmod +x os-pty.py
./os-pty.py -b -g 0.96 0.96 -p 30 30 -t 0
```
Translucency requires a compositing manager. Wallpaper mode works on X11
and on Wayland compositors that support layer-shell (wlroots, KDE);
elsewhere it opens as a normal window.

#### Dependencies

Not all of them are in your distribution's base set; install the missing
ones separately:

Required:

- `python` with PyGObject (GTK 3)
- `vte3`

Optional:

- `gtk-layer-shell` — wallpaper mode on Wayland (wlroots, KDE)

#### Usage / Options

```
os-pty.py [OPTION…] [-- COMMAND …]
  -f FONT       font
  -b            display behind all other windows (wallpaper mode)
  -d            show the window border (default: none)
  -g W H        window size as fractions of the monitor
  -p +X +Y      start position from the top-left corner
  -t 0..1       background translucency
  -m N          monitor index for wallpaper mode
  -c CMD        run CMD instead of a login shell (or: -- CMD)
  -w DIR        working directory of the child
  -h, --help    show this help
```

#### Desktop integration

To launch from the menu, save the text below as
`~/.local/share/applications/os-pty.desktop` and replace
**`/absolute/path/to/...`** with the real full path — `~` and relative
paths are not expanded in `Exec`. If the entry does not appear, log out
and back in.

```ini
[Desktop Entry]
Type=Application
Name=os-pty
Comment=Minimal VTE terminal with wallpaper mode
Exec=/absolute/path/to/os-pty.py
Icon=utilities-terminal
Terminal=false
Categories=System;TerminalEmulator;
```

#### Configuration

Window size and position, wallpaper mode, translucency, font, scrollback,
split panes, single-instance behaviour and the child shell are in the
configuration block at the top of the script; edit the values in place.
There is no config file.

#### License
MIT — see [LICENSE](LICENSE).
