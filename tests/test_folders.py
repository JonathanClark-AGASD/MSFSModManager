import os
import shutil
import tempfile
import unittest
from unittest import mock

import _sandbox  # noqa: F401
from msfsmodmanager import core


class FolderRiskTest(unittest.TestCase):
    def setUp(self):
        self.home = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home)
        env = mock.patch.dict(os.environ, {"HOME": self.home})
        env.start()
        self.addCleanup(env.stop)

    def mk(self, *parts):
        p = os.path.join(self.home, *parts)
        os.makedirs(p, exist_ok=True)
        return p

    def test_refused(self):
        for p in ("/", self.home, os.path.dirname(self.home), self.mk("Documents"), self.mk("Downloads"),
                  self.mk("Desktop"), "/run/media/someone/DRIVE", "/mnt/disk", "/media/someone/USB"):
            self.assertEqual(core.folder_risk(p), "refuse", p)

    def test_localised_documents(self):
        os.makedirs(os.path.join(self.home, ".config"))
        with open(os.path.join(self.home, ".config", "user-dirs.dirs"), "w") as fh:
            fh.write('XDG_DOCUMENTS_DIR="$HOME/Dokumente"\n')
        self.assertEqual(core.folder_risk(self.mk("Dokumente")), "refuse")

    def test_usual_and_unusual(self):
        self.assertEqual(core.folder_risk(self.mk("Sim", "Packages", "Community")), "")
        self.mk("Custom", "Official2024")
        self.assertEqual(core.folder_risk(self.mk("Custom", "Community")), "")
        self.assertEqual(core.folder_risk(self.mk("stuff", "Community")), "unusual")
        self.assertEqual(core.folder_risk(self.mk("Documents", "Community")), "unusual")

    def test_add_on_folders_are_never_trashed(self):
        community = self.mk("Sim", "Packages", "Community")
        for p in (community, community + "/", os.path.dirname(community), core.community2024_path(community)):
            with mock.patch.object(core, "community_path", return_value=community), \
                    mock.patch.object(core.shutil, "which", return_value=None):
                with self.assertRaisesRegex(core.InstallError, "add-on folder itself"):
                    core.trash(p)
        self.assertTrue(os.path.isdir(community))


if __name__ == "__main__":
    unittest.main()
