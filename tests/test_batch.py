"""Batch switch and remove, on temp folders."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _sandbox  # noqa: E402,F401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from msfsmodmanager import batch, core  # noqa: E402
from test_core import livery_files  # noqa: E402


def write(root, files):
    for rel, data in files.items():
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data.encode() if isinstance(data, str) else data)


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.com = os.path.join(self.tmp, "Community")
        os.makedirs(self.com)
        for name in ("alpha", "bravo"):
            write(os.path.join(self.com, name), {"manifest.json": '{"title": "%s"}' % name, "x.bin": "1"})
        pack = os.path.join(self.com, "pack")
        for reg in ("N1", "N2"):
            write(pack, livery_files("Test_Jet", reg, reg))
        write(pack, {"manifest.json": '{"title": "pack", "content_type": "LIVERY"}'})
        core.write_layout(pack)

    def packages(self):
        return {p.name: p for p in core.scan_packages(self.com)}

    def item(self, p):
        return batch.Item(p.path, p.title, p.size, package=p)

    def liveries(self):
        return [batch.Item(lv.path, lv.name, livery=lv) for lv in core.scan_all(self.com)]

    def have(self):
        return sorted(os.listdir(self.com))

    def test_switch_and_undo(self):
        res = batch.switch([self.item(p) for p in self.packages().values()], False, self.com)
        self.assertEqual((len(res.done), res.failed, self.have()), (3, [], []))
        self.assertEqual(res.undo(self.com), [])
        self.assertEqual(self.have(), ["alpha", "bravo", "pack"])

    def test_switch_partial_failure_undoes_only_changed(self):
        items = [self.item(p) for p in self.packages().values()]
        write(os.path.join(self.tmp, "Community-disabled", "alpha"), {"old.txt": "x"})
        res = batch.switch(items, False, self.com)
        self.assertEqual([n for n, _ in res.failed], ["alpha"])
        self.assertIn("already", res.failed[0][1])
        self.assertEqual(self.have(), ["alpha"])
        self.assertEqual(res.undo(self.com), [])
        self.assertEqual(self.have(), ["alpha", "bravo", "pack"])
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "Community-disabled", "alpha", "old.txt")))

    def test_pack_once(self):
        p = self.packages()["pack"]
        items = [self.item(p)] + self.liveries()
        self.assertEqual([i.key for i in batch.dedupe(items)], [p.path])
        # two rows of one package (liveries for two aircraft) switch it once
        rows = [batch.Item(i.key, i.label, package=p, livery=i.livery) for i in self.liveries()]
        self.assertEqual(batch.switchable(rows, False), [p])
        res = batch.remove(items, self.com)
        self.assertEqual((len(res.removals), res.label, res.failed), (1, "pack", []))

    def test_remove_and_undo(self):
        res = batch.remove([self.item(p) for p in self.packages().values()], self.com)
        self.assertEqual((res.label, self.have()), ("3 items", []))
        res.undo()
        self.assertEqual(self.have(), ["alpha", "bravo", "pack"])

    def test_every_livery_of_a_pack(self):
        items = self.liveries()
        res = batch.remove(items, self.com)
        self.assertEqual((res.failed, self.have()), ([], ["alpha", "bravo"]))
        res.undo()
        self.assertEqual(len(core.scan_all(self.com)), 2)
        res = batch.remove(self.liveries(), self.com)
        with mock.patch.object(core, "trash", lambda p: shutil.rmtree(p)):
            res.finish()
        self.assertEqual(self.have(), ["alpha", "bravo"])
        self.assertEqual(os.listdir(core.held_dir(self.com)), [])

    def test_remove_partial_failure(self):
        items = [self.item(p) for p in self.packages().values()]
        shutil.rmtree(os.path.join(self.com, "bravo"))
        res = batch.remove(items, self.com)
        self.assertEqual([n for n, _ in res.failed], ["bravo"])
        self.assertEqual(res.label, "2 items")
        res.undo()
        self.assertEqual(self.have(), ["alpha", "pack"])


if __name__ == "__main__":
    unittest.main()
