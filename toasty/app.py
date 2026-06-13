"""Toasty GUI — GTK4 + libadwaita front-end over the gamma backend."""

from __future__ import annotations

import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from toasty import color  # noqa: E402
from toasty.backend import GammaBackend, GammaUnavailable  # noqa: E402
from toasty.tray import MenuItem, TrayIcon  # noqa: E402

APP_ID = "dev.toasty.Toasty"
DEFAULT_TEMP = 4000
TRAY_ICON = "weather-clear-night"

# Menu item ids exposed in the tray context menu.
MENU_OPEN = 1
MENU_ENABLED = 3
MENU_QUIT = 5

# (label, kelvin) — quick presets shown as a button row.
PRESETS = [
    ("Candle", 1900),
    ("Sunset", 3400),
    ("Lamp", 4000),
    ("Day", 6500),
]

_CSS = b"""
.temp-readout {
    font-size: 2.6rem;
    font-weight: 800;
    font-feature-settings: "tnum";
}
.toasty-warm { color: #e8821e; }
.preset-row button { min-width: 0; }
"""


class ToastyWindow(Adw.ApplicationWindow):
    def __init__(self, app: "ToastyApp") -> None:
        super().__init__(application=app, title="Toasty")
        self.app = app
        self.backend = app.backend
        self._syncing = False

        self.set_default_size(420, -1)
        self.set_resizable(False)
        # Closing the window hides it to the tray instead of quitting, so the
        # gamma adjustment keeps running. Quit is offered from the tray menu.
        self.connect("close-request", self._on_close_request)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()

        self.enable_switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.enable_switch.set_active(self.backend.enabled)
        self.enable_switch.connect("notify::active", self._on_enable_toggled)
        header.pack_end(self.enable_switch)
        toolbar.add_top_bar(header)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        box.set_margin_top(24)
        box.set_margin_bottom(24)
        box.set_margin_start(24)
        box.set_margin_end(24)

        # --- Temperature readout + slider --------------------------------
        self.temp_label = Gtk.Label(label=f"{DEFAULT_TEMP} K")
        self.temp_label.add_css_class("temp-readout")
        self.temp_label.add_css_class("toasty-warm")
        self.temp_label.set_halign(Gtk.Align.CENTER)
        box.append(self.temp_label)

        caption = Gtk.Label(label="Color temperature")
        caption.add_css_class("dim-label")
        caption.set_halign(Gtk.Align.CENTER)
        box.append(caption)

        self.temp_scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, color.MIN_TEMP, color.MAX_TEMP, 100
        )
        self.temp_scale.set_value(DEFAULT_TEMP)
        self.temp_scale.set_hexpand(True)
        for _, k in PRESETS:
            self.temp_scale.add_mark(k, Gtk.PositionType.BOTTOM, None)
        self.temp_scale.connect("value-changed", self._on_temp_changed)
        box.append(self.temp_scale)

        # --- Presets ------------------------------------------------------
        presets = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=8, homogeneous=True
        )
        presets.add_css_class("preset-row")
        for label, kelvin in PRESETS:
            btn = Gtk.Button(label=label)
            btn.connect("clicked", self._on_preset_clicked, kelvin)
            presets.append(btn)
        box.append(presets)

        box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        # --- Brightness ---------------------------------------------------
        bright_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        bl = Gtk.Label(label="Brightness")
        bl.set_halign(Gtk.Align.START)
        bl.set_hexpand(True)
        self.bright_value = Gtk.Label(label="100%")
        self.bright_value.add_css_class("dim-label")
        bright_header.append(bl)
        bright_header.append(self.bright_value)
        box.append(bright_header)

        self.bright_scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL,
            color.MIN_BRIGHTNESS,
            color.MAX_BRIGHTNESS,
            0.01,
        )
        self.bright_scale.set_value(self.backend.brightness)
        self.bright_scale.set_hexpand(True)
        self.bright_scale.connect("value-changed", self._on_bright_changed)
        box.append(self.bright_scale)

        # --- Status -------------------------------------------------------
        self.status = Gtk.Label()
        self.status.add_css_class("dim-label")
        self.status.add_css_class("caption")
        self.status.set_halign(Gtk.Align.CENTER)
        self.status.set_margin_top(4)
        box.append(self.status)

        toolbar.set_content(box)
        self.set_content(toolbar)

        self._refresh_status()
        # Push the default temperature to the screen on launch.
        self.backend.set_temperature(DEFAULT_TEMP)

    # -- handlers ----------------------------------------------------------

    def _on_temp_changed(self, scale: Gtk.Scale) -> None:
        value = int(scale.get_value())
        self.temp_label.set_text(f"{value} K")
        if not self._syncing:
            self.backend.set_temperature(value)

    def _on_bright_changed(self, scale: Gtk.Scale) -> None:
        value = scale.get_value()
        self.bright_value.set_text(f"{round(value * 100)}%")
        if not self._syncing:
            self.backend.set_brightness(value)

    def _on_preset_clicked(self, _btn: Gtk.Button, kelvin: int) -> None:
        self.temp_scale.set_value(kelvin)  # triggers value-changed -> applies

    def _on_close_request(self, _win) -> bool:
        self.set_visible(False)
        return True  # stop the default handler from destroying the window

    def _on_enable_toggled(self, switch: Gtk.Switch, _param) -> None:
        active = switch.get_active()
        self.backend.set_enabled(active)
        self.temp_scale.set_sensitive(active)
        self.bright_scale.set_sensitive(active)
        self._refresh_status()
        self.app.on_enabled_changed(active)

    def set_enabled(self, active: bool) -> None:
        """Apply an enabled change that originated outside the switch."""
        if self.enable_switch.get_active() != active:
            self.enable_switch.set_active(active)  # drives _on_enable_toggled

    def _refresh_status(self) -> None:
        n = self.backend.output_count()
        if not self.backend.enabled:
            self.status.set_text("Paused — screen at native color")
        else:
            self.status.set_text(f"Active on {n} display{'s' if n != 1 else ''}")


class ToastyApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID)
        self.backend = GammaBackend()
        self._wl_source = None
        self._fatal_error: str | None = None
        self._tray: TrayIcon | None = None
        self._window: ToastyWindow | None = None

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        self._install_css()
        try:
            self.backend.connect()
        except GammaUnavailable as exc:
            self._fatal_error = str(exc)
            return
        # Feed the Wayland socket into the GLib main loop.
        self._wl_source = GLib.unix_fd_add_full(
            GLib.PRIORITY_DEFAULT,
            self.backend.fileno(),
            GLib.IOCondition.IN,
            self._on_wayland_event,
        )
        # Keep the process alive even when the window is hidden to the tray,
        # so the gamma adjustment persists. Released in _quit().
        self.hold()
        self._install_tray()

    def do_activate(self) -> None:
        if self._fatal_error is not None:
            self._show_error(self._fatal_error)
            return
        self._present_window()

    def do_shutdown(self) -> None:
        if self._tray is not None:
            self._tray.unregister()
            self._tray = None
        if self._wl_source is not None:
            GLib.source_remove(self._wl_source)
            self._wl_source = None
        self.backend.disconnect()
        Adw.Application.do_shutdown(self)

    # -- tray --------------------------------------------------------------

    def _install_tray(self) -> None:
        enabled_item = MenuItem(
            MENU_ENABLED,
            "Enabled",
            toggle=True,
            on_click=self._on_tray_toggle_enabled,
        )
        enabled_item.checked = self.backend.enabled
        self._tray = TrayIcon(
            icon_name=TRAY_ICON,
            title="Toasty",
            tooltip="Screen color temperature",
            on_activate=self._present_window,
            menu_items=[
                MenuItem(MENU_OPEN, "Open Toasty", on_click=self._present_window),
                MenuItem(2, separator=True),
                enabled_item,
                MenuItem(4, separator=True),
                MenuItem(MENU_QUIT, "Quit", on_click=self._quit),
            ],
        )
        try:
            self._tray.register()
        except Exception:  # noqa: BLE001 — no tray host is not fatal
            self._tray = None

    def _present_window(self, *_args) -> None:
        if self._window is None:
            self._window = ToastyWindow(self)
        self._window.set_visible(True)
        self._window.present()

    def _on_tray_toggle_enabled(self) -> None:
        new_state = not self.backend.enabled
        if self._window is not None:
            self._window.set_enabled(new_state)  # routes through switch + status
        else:
            self.backend.set_enabled(new_state)
        self.on_enabled_changed(new_state)

    def on_enabled_changed(self, enabled: bool) -> None:
        """Keep the tray checkmark in sync with the enabled state."""
        if self._tray is not None:
            self._tray.set_toggle(MENU_ENABLED, enabled)

    def _quit(self) -> None:
        self.release()
        self.quit()

    def _on_wayland_event(self, _fd, _condition) -> bool:
        self.backend.dispatch()
        return GLib.SOURCE_CONTINUE

    def _install_css(self) -> None:
        provider = Gtk.CssProvider()
        provider.load_from_data(_CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

    def _show_error(self, message: str) -> None:
        dialog = Adw.MessageDialog(
            heading="Gamma control unavailable",
            body=message,
            modal=True,
        )
        dialog.add_response("quit", "Quit")
        dialog.connect("response", lambda *_: self.quit())
        dialog.present()


def main() -> int:
    app = ToastyApp()
    return app.run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
