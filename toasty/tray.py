"""System-tray icon via the StatusNotifierItem (SNI) spec, spoken directly
over D-Bus with Gio.

GTK4 dropped GtkStatusIcon, and the AppIndicator GI binding is GTK3-only (you
can't load Gtk 3 and Gtk 4 typelibs in one process), so the portable route on
wlroots compositors — where the bar (waybar, etc.) acts as an SNI host — is to
implement ``org.kde.StatusNotifierItem`` plus its ``com.canonical.dbusmenu``
context menu ourselves. No extra dependencies beyond what GTK already pulls in.
"""

from __future__ import annotations

import os
from typing import Callable

from gi.repository import Gio, GLib

WATCHER_NAME = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
ITEM_IFACE = "org.kde.StatusNotifierItem"
ITEM_PATH = "/StatusNotifierItem"
MENU_IFACE = "com.canonical.dbusmenu"
MENU_PATH = "/MenuBar"

_ITEM_XML = f"""
<node>
  <interface name="{ITEM_IFACE}">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="OverlayIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="AttentionIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionMovieName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <method name="Activate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="ContextMenu">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="Scroll">
      <arg name="delta" type="i" direction="in"/>
      <arg name="orientation" type="s" direction="in"/>
    </method>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewAttentionIcon"/>
    <signal name="NewOverlayIcon"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus">
      <arg name="status" type="s"/>
    </signal>
  </interface>
</node>
"""

_MENU_XML = f"""
<node>
  <interface name="{MENU_IFACE}">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg name="parentId" type="i" direction="in"/>
      <arg name="recursionDepth" type="i" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="revision" type="u" direction="out"/>
      <arg name="layout" type="(ia{{sv}}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="properties" type="a(ia{{sv}})" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg name="id" type="i" direction="in"/>
      <arg name="name" type="s" direction="in"/>
      <arg name="value" type="v" direction="out"/>
    </method>
    <method name="Event">
      <arg name="id" type="i" direction="in"/>
      <arg name="eventId" type="s" direction="in"/>
      <arg name="data" type="v" direction="in"/>
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg name="events" type="a(isvu)" direction="in"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg name="id" type="i" direction="in"/>
      <arg name="needUpdate" type="b" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="updatesNeeded" type="ai" direction="out"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <signal name="ItemsPropertiesUpdated">
      <arg name="updatedProps" type="a(ia{{sv}})"/>
      <arg name="removedProps" type="a(ias)"/>
    </signal>
    <signal name="LayoutUpdated">
      <arg name="revision" type="u"/>
      <arg name="parent" type="i"/>
    </signal>
    <signal name="ItemActivationRequested">
      <arg name="id" type="i"/>
      <arg name="timestamp" type="u"/>
    </signal>
  </interface>
</node>
"""


class MenuItem:
    """One row in the tray context menu."""

    def __init__(
        self,
        item_id: int,
        label: str = "",
        *,
        separator: bool = False,
        toggle: bool = False,
        on_click: Callable[[], None] | None = None,
    ) -> None:
        self.id = item_id
        self.label = label
        self.separator = separator
        self.toggle = toggle
        self.checked = False
        self.on_click = on_click

    def properties(self) -> dict[str, GLib.Variant]:
        if self.separator:
            return {"type": GLib.Variant("s", "separator")}
        props = {
            "label": GLib.Variant("s", self.label),
            "enabled": GLib.Variant("b", True),
            "visible": GLib.Variant("b", True),
        }
        if self.toggle:
            props["toggle-type"] = GLib.Variant("s", "checkmark")
            props["toggle-state"] = GLib.Variant("i", 1 if self.checked else 0)
        return props


class TrayIcon:
    """A StatusNotifierItem registered with the session's SNI watcher."""

    def __init__(
        self,
        *,
        icon_name: str,
        title: str,
        tooltip: str = "",
        on_activate: Callable[[], None] | None = None,
        menu_items: list[MenuItem] | None = None,
    ) -> None:
        self.icon_name = icon_name
        self.title = title
        self.tooltip = tooltip
        self.on_activate = on_activate
        self.menu_items = menu_items or []
        self._items_by_id = {it.id: it for it in self.menu_items}

        self._bus: Gio.DBusConnection | None = None
        self._own_name_id = 0
        self._item_reg_id = 0
        self._menu_reg_id = 0
        self._menu_revision = 1
        # Per the spec the item owns a uniquely-named bus connection.
        self._bus_name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"

    # -- lifecycle ---------------------------------------------------------

    def register(self) -> None:
        self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        item_info = Gio.DBusNodeInfo.new_for_xml(_ITEM_XML).interfaces[0]
        menu_info = Gio.DBusNodeInfo.new_for_xml(_MENU_XML).interfaces[0]

        self._item_reg_id = self._bus.register_object(
            ITEM_PATH, item_info, self._item_method, self._item_get_property, None
        )
        self._menu_reg_id = self._bus.register_object(
            MENU_PATH, menu_info, self._menu_method, self._menu_get_property, None
        )

        self._own_name_id = Gio.bus_own_name_on_connection(
            self._bus,
            self._bus_name,
            Gio.BusNameOwnerFlags.NONE,
            self._on_name_acquired,
            None,
        )

    def unregister(self) -> None:
        if self._bus is None:
            return
        if self._own_name_id:
            Gio.bus_unown_name(self._own_name_id)
            self._own_name_id = 0
        if self._item_reg_id:
            self._bus.unregister_object(self._item_reg_id)
            self._item_reg_id = 0
        if self._menu_reg_id:
            self._bus.unregister_object(self._menu_reg_id)
            self._menu_reg_id = 0

    def set_toggle(self, item_id: int, checked: bool) -> None:
        """Update a checkmark item and tell the host to repaint the menu."""
        item = self._items_by_id.get(item_id)
        if item is None or item.checked == checked:
            return
        item.checked = checked
        if self._bus is None:
            return
        updated = GLib.Variant(
            "(a(ia{sv})a(ias))",
            ([(item.id, item.properties())], []),
        )
        self._bus.emit_signal(
            None, MENU_PATH, MENU_IFACE, "ItemsPropertiesUpdated", updated
        )

    # -- registration with the watcher ------------------------------------

    def _on_name_acquired(self, _conn, _name) -> None:
        assert self._bus is not None
        self._bus.call(
            WATCHER_NAME,
            WATCHER_PATH,
            WATCHER_NAME,
            "RegisterStatusNotifierItem",
            GLib.Variant("(s)", (self._bus_name,)),
            None,
            Gio.DBusCallFlags.NONE,
            -1,
            None,
            None,
        )

    # -- StatusNotifierItem interface -------------------------------------

    def _item_get_property(self, _conn, _sender, _path, _iface, prop, *_):
        if prop == "Category":
            return GLib.Variant("s", "ApplicationStatus")
        if prop == "Id":
            return GLib.Variant("s", "toasty")
        if prop == "Title":
            return GLib.Variant("s", self.title)
        if prop == "Status":
            return GLib.Variant("s", "Active")
        if prop == "WindowId":
            return GLib.Variant("i", 0)
        if prop == "IconThemePath":
            return GLib.Variant("s", "")
        if prop == "IconName":
            return GLib.Variant("s", self.icon_name)
        if prop in ("OverlayIconName", "AttentionIconName", "AttentionMovieName"):
            return GLib.Variant("s", "")
        if prop in ("IconPixmap", "OverlayIconPixmap", "AttentionIconPixmap"):
            return GLib.Variant("a(iiay)", [])
        if prop == "ToolTip":
            return GLib.Variant(
                "(sa(iiay)ss)", ("", [], self.title, self.tooltip)
            )
        if prop == "ItemIsMenu":
            # False => left click invokes Activate; right click uses the menu.
            return GLib.Variant("b", False)
        if prop == "Menu":
            return GLib.Variant("o", MENU_PATH)
        return None

    def _item_method(
        self, _conn, _sender, _path, _iface, method, _params, invocation
    ) -> None:
        if os.environ.get("TOASTY_TRAY_DEBUG"):
            import sys

            print(f"[tray] item.{method} from {_sender}", file=sys.stderr, flush=True)
        if method == "Activate" and self.on_activate is not None:
            self.on_activate()
        # SecondaryActivate / ContextMenu / Scroll: nothing to do.
        invocation.return_value(None)

    # -- com.canonical.dbusmenu interface ---------------------------------

    def _menu_get_property(self, _conn, _sender, _path, _iface, prop, *_):
        if prop == "Version":
            return GLib.Variant("u", 3)
        if prop == "TextDirection":
            return GLib.Variant("s", "ltr")
        if prop == "Status":
            return GLib.Variant("s", "normal")
        if prop == "IconThemePath":
            return GLib.Variant("as", [])
        return None

    def _layout_for(self, item: MenuItem) -> GLib.Variant:
        return GLib.Variant("(ia{sv}av)", (item.id, item.properties(), []))

    def _menu_method(
        self, _conn, _sender, _path, _iface, method, params, invocation
    ) -> None:
        if os.environ.get("TOASTY_TRAY_DEBUG"):
            import sys

            print(
                f"[tray] menu.{method} from {_sender}: "
                f"{params.print_(False) if params else '()'}",
                file=sys.stderr,
                flush=True,
            )
        if method == "GetLayout":
            # The `av` children array holds one variant per item, each wrapping
            # the item's (ia{sv}av) struct directly. Do NOT wrap again in "v" —
            # a doubly-wrapped variant makes libdbusmenu (waybar's menu builder)
            # crash when it unwraps and finds a variant where a struct is due.
            children = [self._layout_for(it) for it in self.menu_items]
            root_props = {"children-display": GLib.Variant("s", "submenu")}
            layout = (0, root_props, children)
            invocation.return_value(
                GLib.Variant("(u(ia{sv}av))", (self._menu_revision, layout))
            )
            return

        if method == "GetGroupProperties":
            ids = params.unpack()[0]
            result = [
                (it.id, it.properties())
                for it in self.menu_items
                if not ids or it.id in ids
            ]
            invocation.return_value(GLib.Variant("(a(ia{sv}))", (result,)))
            return

        if method == "GetProperty":
            item_id, name = params.unpack()
            item = self._items_by_id.get(item_id)
            value = item.properties().get(name) if item else None
            if value is None:
                value = GLib.Variant("s", "")
            invocation.return_value(GLib.Variant("(v)", (value,)))
            return

        if method == "Event":
            item_id, event_id = params.unpack()[0], params.unpack()[1]
            self._dispatch_click(item_id, event_id)
            invocation.return_value(None)
            return

        if method == "EventGroup":
            # waybar/libdbusmenu batch clicks through here: a(isvu) -> ai errors.
            for item_id, event_id, _data, _ts in params.unpack()[0]:
                self._dispatch_click(item_id, event_id)
            invocation.return_value(GLib.Variant("(ai)", ([],)))
            return

        if method == "AboutToShow":
            invocation.return_value(GLib.Variant("(b)", (False,)))
            return

        if method == "AboutToShowGroup":
            # (ids) -> (updatesNeeded, idErrors); nothing dynamic to refresh.
            invocation.return_value(GLib.Variant("(aiai)", ([], [])))
            return

        invocation.return_value(None)

    def _dispatch_click(self, item_id: int, event_id: str) -> None:
        if event_id != "clicked":
            return
        item = self._items_by_id.get(item_id)
        if item is not None and item.on_click is not None:
            item.on_click()
