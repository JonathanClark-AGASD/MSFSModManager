import unittest

import _sandbox  # noqa: F401
from msfsmodmanager import help as helpdoc


class HelpTopicsTest(unittest.TestCase):
    def test_every_topic_is_a_page_of_the_guide(self):
        pages = helpdoc.labels()
        for _, page in helpdoc.TOPICS:
            self.assertIn(page, pages)

    def test_messages(self):
        self.assertEqual(helpdoc.topic_for("no livery or package was found in this download"),
                         "2. Unpack the download")
        self.assertEqual(helpdoc.topic_for("not enough free space"), "")


if __name__ == "__main__":
    unittest.main()
