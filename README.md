# Toasty 🔥

A small **f.lux-style screen color-temperature app for Wayland**, with a clean
GTK4 + libadwaita UI. It drives the `wlr-gamma-control` protocol directly, so the
warmth/brightness sliders update the screen in real time with no helper daemon.

## Compositor support

Toasty needs a compositor that implements **`wlr-gamma-control-unstable-v1`** —
i.e. wlroots-based compositors:

- ✅ **Hyprland**, **Sway**, **river**, **Wayfire**, **labwc**, …
- ❌ **GNOME / KDE Plasma** — these do *not* expose a third-party gamma protocol;
  they ship their own Night Light instead, and it can't be overridden by an
  external app. Toasty shows a clear error there rather than silently doing
  nothing.

## Tech stack

| Layer | Choice |
|-------|--------|
| UI | GTK4 + libadwaita (PyGObject) |
| Color backend | `wlr-gamma-control` via [pywayland](https://github.com/flacjacket/pywayland) |
| Language | Python (no Rust) |

## Setup

Everything lives in a self-contained virtualenv (no system-site-packages):

```bash
python3 -m venv .venv
.venv/bin/pip install pywayland pycairo PyGObject
```

> PyGObject/pycairo compile against your system GLib/GTK/cairo dev headers; the
> GTK4 and libadwaita **typelibs** are loaded from the system at runtime, so you
> still need `gtk4` and `libadwaita` installed system-wide.

The Wayland protocol bindings under `toasty/_protocols/` are generated from XML.
Regenerate them with:

```bash
.venv/bin/python -m pywayland.scanner -o toasty/_protocols \
    -i /usr/share/wayland/wayland.xml \
       protocol/wlr-gamma-control-unstable-v1.xml
```

## Run

```bash
./run.sh
# or
.venv/bin/python -m toasty
```

## How it works

1. **Connect** to the Wayland display, bind `zwlr_gamma_control_manager_v1` and
   every `wl_output`.
2. For each output, create a `zwlr_gamma_control_v1` and read its advertised
   `gamma_size` (the GPU LUT length).
3. On any slider change, compute a gamma table — three `uint16` ramps (R, G, B)
   scaled by a black-body white point (`temperature_to_rgb`) and a brightness
   multiplier — write it to a `memfd`, and `set_gamma(fd)`.
4. The pywayland socket fd is fed into the GLib main loop so the UI and the
   Wayland connection share one event loop.

### Implementation notes / gotchas

- **Seek the fd to 0 before `set_gamma`.** Hyprland reads the table with
  `read(fd, …)` from the *current* offset, not `mmap`. After writing the memfd
  the offset sits at EOF, so without an `lseek(fd, 0)` the compositor reads 0
  bytes and rejects it as a size mismatch.
- **Flush before closing the fd.** The descriptor is transmitted on
  `display.flush()`, so it must still be open then.
- Closing the app (or disconnecting) destroys the gamma controls, which restores
  each monitor's original gamma automatically.

## Limitations / roadmap

- No automatic sunrise/sunset scheduling yet (currently manual). The black-body
  math and per-output plumbing are in place to add a solar-elevation schedule.
- No persistence across restarts yet.
- No tray icon / background daemon mode.
