import _sandbox  # noqa: F401
import dataclasses
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from msfsmodmanager import controls, core  # noqa: E402


def xml(name="Mine", device="Test Yoke", cat="AIRPLANE", acts=(("KEY_GEAR_TOGGLE", "Joystick Button 3", 2),), axis=""):
    info = f'<AircraftInfo CategoryName="{cat}"/>' if cat else ""
    body = "".join(f'<Action ActionName="{a}" Flag="2"><Primary><KEY Information="{i}">{c}</KEY></Primary></Action>'
                   for a, i, c in acts)
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<Version Num="-1"/>\n<FriendlyName Locked="false">{name}'
            f'</FriendlyName>\n<Device DeviceName=" {device} " GUID="{{0}}">{info}<Axes>{axis}</Axes>'
            f'<Context ContextName="PLANE">{body}<Action ActionName="KEY_UNUSED" Flag="2"/></Context>'
            f'<Context ContextName="OTHER">{body}</Context></Device>\n').encode()


class Parse(unittest.TestCase):
    def test_layout(self):
        lay = controls.parse(xml(acts=(("KEY_ELEV_TRIM_DN", "Joystick Button 10", 9), ("KEY_GEAR_TOGGLE", "Joystick Button 9", 8),
                                       ("KEY_AXIS_ELEVATOR_SET", "Joystick L-Axis Y ", 1042),
                                       ("KEY_PAN_LEFT", "JoystickPov Left", 259)),
                                 axis='<Axis AxisName="Y" AxisDeadZone="14" AxisResponseRate="-1"/>'
                                      '<Axis AxisName="X" AxisDeadZone="0" AxisResponseRate="-1"/>'), "f")
        self.assertEqual((lay.name, lay.device, lay.kind), ("Mine", "Test Yoke", "Airplanes"))
        # levers first, then the hat, then buttons by number; the same action in two contexts once
        self.assertEqual(lay.bindings, {"L-Axis Y": ["Elevator axis"], "Hat left": ["Pan left"],
                                        "Button 9": ["Gear toggle"], "Button 10": ["Elevator trim down"]})
        self.assertEqual(list(lay.bindings), ["L-Axis Y", "Hat left", "Button 9", "Button 10"])
        self.assertEqual(lay.axes, {"Y": {"dead zone": 14}})
        self.assertEqual(lay.summary, "1 axis, 3 buttons, 4 actions set")
        self.assertEqual(lay.raw["Elevator trim down"], "KEY_ELEV_TRIM_DN")

    def test_key_combinations(self):
        data = xml(device="Keyboard", cat="", acts=()).replace(
            b"</Context>", b'<Action ActionName="KEY_X"><Secondary><KEY Information="Control">162</KEY>'
                           b'<KEY Information="f">70</KEY></Secondary></Action>'
                           b'<Action ActionName="KEY_Y"><Primary><KEY Information="">100</KEY></Primary></Action></Context>')
        lay = controls.parse(data)
        self.assertEqual(lay.bindings, {"Ctrl + F": ["X"], "Numpad 4": ["Y"]})
        self.assertEqual(lay.kind, "General")

    def test_not_a_layout(self):
        for data in (b"", b"DATACAP\0\2", b"<FriendlyName>x", xml().replace(b"<Device", b"<Dev"),
                     b'<!DOCTYPE a [<!ENTITY b "c">]>' + xml(), xml() + b" " * controls.MAX_LAYOUT):
            self.assertIsNone(controls.parse(data))

    def test_plain_words(self):
        for raw, says in (("KEY_THROTTLE2_AXIS_SET_EX1", "Throttle 2 axis"), ("KEY_FLAPS_DECR", "Flaps decrease"),
                          ("KEY_ATC_MENU", "ATC menu"), ("KEY_", "KEY_")):
            self.assertEqual(controls.plain_action(raw), says)

    def test_compare(self):
        a = controls.parse(xml(acts=(("KEY_A", "Joystick Button 1", 0), ("KEY_B", "Joystick Button 2", 1))))
        b = controls.parse(xml(acts=(("KEY_A", "Joystick Button 1", 0), ("KEY_C", "Joystick Button 2", 1)),
                               axis='<Axis AxisName="X" AxisDeadZone="5" AxisResponseRate="-1"/>'))
        self.assertEqual(controls.compare(a, b), [("Button 2", ["B"], ["C"]), ("X settings", ["standard"], ["dead zone 5"])])
        self.assertEqual(controls.compare(a, a), [])


class Files(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.addCleanup(lambda: os.path.exists(controls._notes_file()) and os.remove(controls._notes_file()))

    def put(self, file, data):
        with open(os.path.join(self.dir, file), "wb") as fh:
            fh.write(data)

    def found(self):
        return controls.layouts(self.dir)

    def test_folder_scan_changes_nothing(self):
        self.put("a", xml("B"))
        self.put("b", xml("A"))
        self.put("k", xml("K", device="Keyboard"))
        self.put("profile_00", b"\x94C\x8d")
        os.mkdir(os.path.join(self.dir, "sub"))
        before = {e.name: e.stat().st_mtime_ns for e in os.scandir(self.dir)}
        self.assertEqual([x.name for x in self.found()], ["A", "B", "K"])       # the keyboard last
        self.assertEqual({e.name: e.stat().st_mtime_ns for e in os.scandir(self.dir)}, before)
        self.assertEqual(controls.layouts("/nonexistent"), [])

    def test_note_follows_a_renamed_file(self):
        self.put("one", xml("Mine"))
        lay = self.found()[0]
        controls.set_note(lay, " brakes on 1\x07 ", ["plane-a", "plane-a"])
        note = controls.load_notes()[0]
        self.assertEqual((note["note"], note["aircraft"]), ("brakes on 1", ["plane-a"]))
        os.rename(os.path.join(self.dir, "one"), os.path.join(self.dir, "two"))
        got, lost = controls.match_notes(self.found(), controls.load_notes())
        self.assertEqual((got["two"]["note"], lost), ("brakes on 1", []))

    def test_unclear_note_is_not_guessed(self):
        self.put("one", xml("Mine"))
        controls.set_note(self.found()[0], "which?", [])
        os.remove(os.path.join(self.dir, "one"))
        self.put("two", xml("Mine"))
        self.put("three", xml("Mine"))
        got, lost = controls.match_notes(self.found(), controls.load_notes())
        self.assertEqual((got, len(lost)), ({}, 1))
        controls.set_note(self.found()[0], "which?", [], lost[0])
        self.assertEqual(len(controls.load_notes()), 1)

    def test_file_name_reused_by_another_controller(self):
        self.put("one", xml("Mine", device="Yoke A"))
        controls.set_note(self.found()[0], "for A", [])
        self.put("one", xml("Mine", device="Yoke Beta"))
        got, lost = controls.match_notes(self.found(), controls.load_notes())
        self.assertEqual((got, len(lost)), ({}, 1))

    def test_empty_note_is_removed(self):
        self.put("one", xml())
        lay = self.found()[0]
        controls.set_note(lay, "x", [])
        controls.set_note(lay, "  ", [])
        self.assertEqual(controls.load_notes(), [])

    def test_copy(self):
        self.put("same", xml("Same"))
        self.put("edit", xml("Edit"))
        self.put("gone", xml("Gone"))
        controls.set_note(self.found()[0], "hello", [])
        dest = os.path.join(self.dir, "x" + controls.COPY_EXT)
        self.assertEqual(controls.save_copy(dest, self.found()), 3)
        with zipfile.ZipFile(dest) as z:
            self.assertEqual(z.read("layouts/same"), xml("Same"))               # byte for byte
        copy = controls.open_copy(dest)
        self.assertEqual(copy.notes[0]["note"], "hello")
        self.put("edit", xml("Edit", acts=(("KEY_FLAPS_UP", "Joystick Button 3", 2),)))
        os.rename(os.path.join(self.dir, "same"), os.path.join(self.dir, "same2"))   # re-imported
        os.remove(os.path.join(self.dir, "gone"))
        self.put("new", xml("New"))
        got = [(s, (n or o).name) for s, o, n in controls.compare_copy(copy, self.found())]
        self.assertEqual(got, [("changed", "Edit"), ("gone", "Gone"), ("new", "New"), ("same", "Same")])

    def test_bad_copies(self):
        path = os.path.join(self.dir, "bad.zip")
        for files in ({}, {"manifest.json": "{"}, {"manifest.json": "[]"}, {"manifest.json": '{"format": 1}'},
                      {"manifest.json": '{"format": 1}', "layouts/../../x": xml().decode()},
                      {"manifest.json": '{"format": 9}', "layouts/a": xml().decode()}):
            with zipfile.ZipFile(path, "w") as z:
                for n, d in files.items():
                    z.writestr(n, d)
            with self.assertRaises(core.InstallError):
                controls.open_copy(path)
        self.put("bad.zip", b"nope")
        with self.assertRaises(core.InstallError):
            controls.open_copy(path)
        with self.assertRaises(core.InstallError):
            controls.save_copy(os.path.join(self.dir, "none"), [])
        self.assertFalse(os.path.exists(os.path.join(self.dir, "none")))

    def test_failed_copy_leaves_nothing(self):
        bad = dataclasses.replace(controls.parse(xml(), "a"), data=b"broken")
        with self.assertRaises(core.InstallError):
            controls.save_copy(os.path.join(self.dir, "c"), [bad])
        self.assertEqual(os.listdir(self.dir), [])


if __name__ == "__main__":
    unittest.main()
