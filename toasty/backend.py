"""Wayland backend: drives ``wlr-gamma-control`` directly.

We own the gamma-control object for every output, so the app is the single
source of truth for the screen tint and can push new ramps in real time (e.g.
while a slider is being dragged) with no external process.

The pywayland connection is single-threaded and meant to be integrated into a
GLib main loop: register :meth:`fileno` for read events and call
:meth:`dispatch` when it fires.
"""

from __future__ import annotations

import os

from pywayland.client import Display

from toasty import color
from toasty._protocols.wayland import WlOutput
from toasty._protocols.wlr_gamma_control_unstable_v1 import (
    ZwlrGammaControlManagerV1,
)


class GammaUnavailable(RuntimeError):
    """Raised when the compositor does not expose wlr-gamma-control."""


class _Output:
    def __init__(self, wl_output, global_id: int, name: str = "") -> None:
        self.wl_output = wl_output
        self.global_id = global_id
        self.name = name
        self.control = None
        self.gamma_size = 0
        self.failed = False


class GammaBackend:
    def __init__(self) -> None:
        self._display: Display | None = None
        self._registry = None
        self._manager = None
        self._outputs: dict[int, _Output] = {}
        self._ready = False

        # Current user-facing state.
        self.temperature = color.NEUTRAL_TEMP
        self.brightness = color.MAX_BRIGHTNESS
        self.enabled = True

    # -- lifecycle ---------------------------------------------------------

    def connect(self) -> None:
        """Connect, discover outputs, and apply the initial state.

        Raises :class:`GammaUnavailable` if the compositor has no gamma-control
        manager (e.g. GNOME/KDE).
        """
        self._display = Display()
        self._display.connect()
        self._registry = self._display.get_registry()
        self._registry.dispatcher["global"] = self._on_global
        self._registry.dispatcher["global_remove"] = self._on_global_remove

        # First roundtrip: receive the manager + output globals.
        self._display.roundtrip()

        if self._manager is None:
            self.disconnect()
            raise GammaUnavailable(
                "This compositor does not support wlr-gamma-control. "
                "Toasty works on wlroots compositors (Hyprland, Sway, river, …)."
            )

        for out in self._outputs.values():
            self._setup_control(out)

        # Second roundtrip: receive each output's gamma_size.
        self._display.roundtrip()
        self._ready = True
        self.apply()

    def disconnect(self) -> None:
        if self._display is None:
            return
        # Destroying the gamma controls restores each output's original gamma.
        for out in self._outputs.values():
            if out.control is not None:
                try:
                    out.control.destroy()
                except Exception:
                    pass
        try:
            self._display.flush()
            self._display.disconnect()
        except Exception:
            pass
        self._display = None
        self._ready = False

    # -- GLib main-loop integration ---------------------------------------

    def fileno(self) -> int:
        assert self._display is not None
        return self._display.get_fd()

    def dispatch(self) -> None:
        """Process pending Wayland events; call when the fd is readable."""
        if self._display is None:
            return
        self._display.dispatch(block=False)
        self._display.flush()

    # -- public controls ---------------------------------------------------

    def set_temperature(self, temp_k: float) -> None:
        self.temperature = temp_k
        self.apply()

    def set_brightness(self, value: float) -> None:
        self.brightness = value
        self.apply()

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self.apply()

    def output_count(self) -> int:
        return sum(1 for o in self._outputs.values() if o.control and not o.failed)

    def apply(self) -> None:
        if not self._ready or self._display is None:
            return
        for out in self._outputs.values():
            self._apply_output(out)
        self._display.flush()

    # -- internals ---------------------------------------------------------

    def _apply_output(self, out: _Output) -> None:
        if out.control is None or out.failed or out.gamma_size == 0:
            return
        if self.enabled:
            data = color.ramp_for(out.gamma_size, self.temperature, self.brightness)
        else:
            data = color.identity_ramp(out.gamma_size)

        fd = os.memfd_create("toasty-gamma", 0)
        try:
            os.write(fd, data)
            # The compositor read()s from the fd's current offset, so rewind to
            # the start after writing — otherwise it reads 0 bytes at EOF and
            # rejects the table as a size mismatch.
            os.lseek(fd, 0, os.SEEK_SET)
            out.control.set_gamma(fd)
            # The fd is transmitted over the socket on flush; it must still be
            # open at that point, so flush *before* closing our copy.
            if self._display is not None:
                self._display.flush()
        finally:
            os.close(fd)

    def _setup_control(self, out: _Output) -> None:
        if self._manager is None or out.control is not None:
            return
        control = self._manager.get_gamma_control(out.wl_output)
        out.control = control
        control.dispatcher["gamma_size"] = (
            lambda proxy, size, o=out: self._on_gamma_size(o, size)
        )
        control.dispatcher["failed"] = lambda proxy, o=out: self._on_failed(o)

    def _on_gamma_size(self, out: _Output, size: int) -> None:
        out.gamma_size = size
        out.failed = False
        if self._ready:
            self._apply_output(out)
            if self._display is not None:
                self._display.flush()

    def _on_failed(self, out: _Output) -> None:
        out.failed = True
        out.gamma_size = 0

    def _on_global(self, registry, global_id: int, interface: str, version: int) -> None:
        if interface == ZwlrGammaControlManagerV1.name:
            self._manager = registry.bind(
                global_id, ZwlrGammaControlManagerV1, min(version, 1)
            )
        elif interface == WlOutput.name:
            wl_output = registry.bind(global_id, WlOutput, min(version, 1))
            out = _Output(wl_output, global_id)
            self._outputs[global_id] = out
            # A monitor hot-plugged after startup: wire it up immediately.
            if self._ready and self._manager is not None:
                self._setup_control(out)
                if self._display is not None:
                    self._display.flush()

    def _on_global_remove(self, registry, global_id: int) -> None:
        out = self._outputs.pop(global_id, None)
        if out is not None and out.control is not None:
            try:
                out.control.destroy()
            except Exception:
                pass
