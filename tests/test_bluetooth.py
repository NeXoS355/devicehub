"""Tests for the Bluetooth parsers (busctl JSON, kernel log, modalias) – no adapter or BlueZ needed."""

import json
import unittest

from devicehub.devices.bluetooth import bluez


def v(t, d):
    return {"type": t, "data": d}


BUSCTL = json.dumps({"type": "a{oa{sa{sv}}}", "data": [{
    "/org/bluez": {"org.bluez.AgentManager1": {}},
    "/org/bluez/hci0": {"org.bluez.Adapter1": {
        "Address": v("s", "AA:BB:CC:DD:EE:FF"), "Alias": v("s", "pc"), "Powered": v("b", True),
        "Modalias": v("s", "usb:v1D6Bp0246d054B"), "Roles": v("as", ["central", "peripheral"]),
        "Manufacturer": v("q", 2), "Version": v("y", 12)}},
    "/org/bluez/hci0/dev_11_22_33_44_55_66": {
        "org.bluez.Device1": {
            "Address": v("s", "11:22:33:44:55:66"), "AddressType": v("s", "public"),
            "Alias": v("s", "Kopfhörer"), "Icon": v("s", "audio-headset"), "Paired": v("b", True),
            "Connected": v("b", True), "Adapter": v("o", "/org/bluez/hci0"),
            "Modalias": v("s", "bluetooth:v004Cp200Ed0A11"),
            "UUIDs": v("as", ["0000110b-0000-1000-8000-00805f9b34fb", "0000111e-0000-1000-8000-00805f9b34fb",
                              "0000110e-0000-1000-8000-00805f9b34fb", "0000110c-0000-1000-8000-00805f9b34fb",
                              "abcd0000-1111-2222-3333-444455556666"])},
        "org.bluez.Battery1": {"Percentage": v("y", 80)}},
    "/org/bluez/hci0/dev_77_88_99_AA_BB_CC": {"org.bluez.Device1": {
        "Address": v("s", "77:88:99:AA:BB:CC"), "Name": v("s", "Maus"), "Icon": v("s", "input-mouse"),
        "Paired": v("b", True), "Connected": v("b", False), "Modalias": v("s", "usb:v046DpB023d0010")}},
    "/org/bluez/hci0/dev_00_00_00_00_00_01": {"org.bluez.Device1": {
        "Address": v("s", "00:00:00:00:00:01"), "Connected": v("b", False)}},
}]})

INTEL_LOG = """\
Bluetooth: Core ver 2.22
Bluetooth: hci0: Device revision is 0
Bluetooth: hci0: Found device firmware: intel/ibt-0040-0041.sfi
Bluetooth: hci0: Waiting for firmware download to complete
Bluetooth: hci0: Firmware loaded in 1620 usecs
Bluetooth: hci0: Firmware revision 0.0 build 191 week 21 2023
Bluetooth: hci0: Firmware revision 0.0 build 191 week 21 2023
Bluetooth: hci1: Firmware revision 9.9 build 1 week 1 2020
"""

RTL_LOG = """\
Bluetooth: hci0: RTL: examining hci_ver=0a hci_rev=000b lmp_ver=0a lmp_subver=8761
Bluetooth: hci0: RTL: rom_version status=0 version=1
Bluetooth: hci0: RTL: loading rtl_bt/rtl8761bu_fw.bin
Bluetooth: hci0: RTL: fw version 0xdfc6d922
"""

MTK_LOG = "Bluetooth: hci0: HW/SW Version: 0x008a008a, Build Time: 20230526132334\n"


class Busctl(unittest.TestCase):
    def setUp(self):
        self.objects = bluez.parse_objects(BUSCTL)

    def test_unwrap_adapter(self):
        a = bluez.Adapter("hci0", props=self.objects["/org/bluez/hci0"]["org.bluez.Adapter1"])
        self.assertEqual(a.name, "pc")
        self.assertEqual(a.address, "AA:BB:CC:DD:EE:FF")
        self.assertEqual(a.props["Roles"], ["central", "peripheral"])
        self.assertEqual(a.bt_version, "Bluetooth 5.3 (HCI 12)")
        self.assertEqual(a.chip, "Intel")

    def test_devices_sorted_connected_first(self):
        devs = bluez.devices_from(self.objects)
        self.assertEqual([d.name for d in devs], ["Kopfhörer", "Maus", "00:00:00:00:00:01"])
        hp = devs[0]
        self.assertTrue(hp.connected and hp.paired)
        self.assertEqual(hp.battery, 80)
        self.assertEqual(hp.adapter, "hci0")
        self.assertEqual(hp.kind, "Headset")
        self.assertEqual(hp.profiles, ["Audio (A2DP)", "Freisprechen (HFP)", "Fernbedienung (AVRCP)"])

    def test_device_id(self):
        hp, mouse, unknown = bluez.devices_from(self.objects)
        self.assertEqual(hp.device_id, ("bluetooth", "Apple", "004c:200e", "0a11"))
        self.assertEqual(hp.version, "10.11  (Device-ID 0x0a11)")
        self.assertEqual(mouse.device_id[1], "Logitech")
        self.assertIsNone(unknown.device_id)
        self.assertEqual(unknown.kind, "Gerät")
        self.assertIn("nicht gemeldet", unknown.version)


class KernelLog(unittest.TestCase):
    def test_intel(self):
        lines = bluez.firmware_lines(INTEL_LOG, "hci0")
        self.assertEqual(lines, ["Found device firmware: intel/ibt-0040-0041.sfi",
                                 "Firmware revision 0.0 build 191 week 21 2023"])  # ohne Rauschen, ohne hci1
        a = bluez.Adapter("hci0", log=lines)
        self.assertEqual(a.firmware, "0.0 build 191 week 21 2023")
        self.assertEqual(a.firmware_file, "intel/ibt-0040-0041.sfi")

    def test_realtek(self):
        a = bluez.Adapter("hci0", log=bluez.firmware_lines(RTL_LOG, "hci0"))
        self.assertEqual(len(a.log), 4)
        self.assertEqual(a.firmware, "0xdfc6d922")
        self.assertEqual(a.firmware_file, "rtl_bt/rtl8761bu_fw.bin")
        self.assertEqual(a.bt_version, "Bluetooth 5.1 (HCI 10)")  # aus dem Log, BlueZ meldet nichts

    def test_mediatek(self):
        a = bluez.Adapter("hci0", log=bluez.firmware_lines(MTK_LOG, "hci0"))
        self.assertEqual(a.firmware, "0x008a008a, Build Time: 20230526132334")

    def test_no_log_falls_back_to_usb(self):
        a = bluez.Adapter("hci0", usb={"fw": "1.0", "bcd": "0100"})
        self.assertEqual(a.firmware, "1.0  (bcdDevice 0x0100)")
        self.assertEqual(bluez.Adapter("hci0").firmware, "–")


class OtherDistros(unittest.TestCase):
    """Ubuntu/Mint: ältere BlueZ, Kernel-Log nur als Datei, andere Desktops."""

    def test_btmgmt(self):
        out = ("hci0:\tPrimary controller\n\taddr 00:1A:7D:DA:71:13 version 10 manufacturer 93 class 0x000000\n"
               "\tsupported settings: powered connectable\n")
        mg = bluez.parse_btmgmt(out)
        self.assertEqual(mg, {"version": 10, "manufacturer": 93})
        a = bluez.Adapter("hci0", mgmt=mg, props={"Address": "x"})  # BlueZ 5.64: ohne Manufacturer/Version
        self.assertEqual(a.chip, "Realtek")
        self.assertEqual(a.bt_version, "Bluetooth 5.1 (HCI 10)")
        self.assertEqual(bluez.parse_btmgmt("Unable to open mgmt_socket"), {})

    def test_chip_from_usb_vendor(self):
        a = bluez.Adapter("hci0", usb={"vid": "0e8d", "product": "Wireless_Device", "manufacturer": "MediaTek Inc."})
        self.assertEqual(a.chip, "MediaTek – Wireless_Device")
        a = bluez.Adapter("hci0", usb={"vid": "1234", "product": "", "manufacturer": "Acme "})
        self.assertEqual(a.chip, "Acme")

    def test_kern_log_only_current_boot(self):
        text = ("Dec 1 kernel: [0.0] Linux version 6.5\nDec 1 kernel: Bluetooth: hci0: RTL: fw version 0xaaaa\n"
                "Dec 7 kernel: [0.0] Linux version 6.8\nDec 7 kernel: Bluetooth: hci0: RTL: fw version 0xbbbb\n")
        lines = bluez.firmware_lines(bluez.kernel_log_from_file(text), "hci0")
        self.assertEqual(lines, ["RTL: fw version 0xbbbb"])

    def test_settings_per_desktop(self):
        from unittest import mock
        from devicehub.devices.bluetooth import module as m
        have = {"blueman-manager", "gnome-control-center", "systemsettings"}
        with mock.patch.object(m.shutil, "which", lambda p: p if p in have else None):
            for desktop, prog in (("X-Cinnamon", "blueman-manager"), ("ubuntu:GNOME", "gnome-control-center"),
                                  ("KDE", "systemsettings"), ("XFCE", "blueman-manager")):
                with mock.patch.dict(m.os.environ, {"XDG_CURRENT_DESKTOP": desktop}):
                    self.assertEqual(m.settings_command()[0], prog, desktop)
            with mock.patch.dict(m.os.environ, {"XDG_CURRENT_DESKTOP": "X-Cinnamon"}):
                have.discard("blueman-manager")
                self.assertEqual(m.settings_command()[0], "gnome-control-center")


if __name__ == "__main__":
    unittest.main()
