#!/usr/bin/env python3
"""Bluetooth pairing without questions, but only while pairing is on.

Known (paired) devices may always connect.
"""

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

PATH = "/btlinein/agent"
AGENT = "org.bluez.Agent1"
PROPS = "org.freedesktop.DBus.Properties"


class Rejected(dbus.DBusException):
    _dbus_error_name = "org.bluez.Error.Rejected"


class Agent(dbus.service.Object):
    def _prop(self, path: str, interface: str, name: str):
        obj = dbus.Interface(self.connection.get_object("org.bluez", path), PROPS)
        return obj.Get(interface, name)

    def _check(self, device: str, what: str) -> None:
        name = self._prop(device, "org.bluez.Device1", "Alias")
        known = self._prop(device, "org.bluez.Device1", "Paired")
        adapter = device.rsplit("/", 1)[0]
        if known or self._prop(adapter, "org.bluez.Adapter1", "Pairable"):
            print(f"{what}: {name} accepted", flush=True)
            return
        print(f"{what}: {name} rejected, pairing is off", flush=True)
        raise Rejected("pairing is off")

    @dbus.service.method(AGENT, in_signature="o", out_signature="")
    def RequestAuthorization(self, device):
        self._check(device, "pairing")

    @dbus.service.method(AGENT, in_signature="ou", out_signature="")
    def RequestConfirmation(self, device, passkey):
        self._check(device, "pairing")

    @dbus.service.method(AGENT, in_signature="os", out_signature="")
    def AuthorizeService(self, device, uuid):
        self._check(device, f"service {uuid[4:8]}")

    @dbus.service.method(AGENT, in_signature="", out_signature="")
    def Cancel(self):
        print("cancelled by the device", flush=True)

    @dbus.service.method(AGENT, in_signature="", out_signature="")
    def Release(self):
        pass


def main() -> None:
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    bus = dbus.SystemBus()
    agent = Agent(bus, PATH)
    manager = dbus.Interface(
        bus.get_object("org.bluez", "/org/bluez"), "org.bluez.AgentManager1"
    )
    manager.RegisterAgent(agent, "NoInputNoOutput")
    manager.RequestDefaultAgent(agent)
    print("ready", flush=True)
    GLib.MainLoop().run()


if __name__ == "__main__":
    main()
