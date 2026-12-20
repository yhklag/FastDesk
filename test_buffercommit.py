import unittest

import buffercommit


class SaveBarTests(unittest.TestCase):
    def test_painted_heading_requires_menu_neighbors(self):
        heading = ("File", 24, 14)
        valid = [heading, ("Edit", 64, 13), ("View", 120, 15)]
        self.assertEqual(buffercommit._heading(valid), heading)
        self.assertIsNone(buffercommit._heading([heading, ("Edit", 64, 13)]))
        self.assertIsNone(buffercommit._heading(valid + [("File", 320, 12)]))
        self.assertIsNone(buffercommit._heading([heading, ("Edit", 64, 13), ("Help", 120, 48)]))

    def test_save_requires_unique_enabled_exact_command(self):
        save = dict(kind="MenuItem", name="&Save\tCtrl+S", enabled=True)
        save_as = dict(save, name="Save as...")
        self.assertIs(buffercommit._save_item([save, save_as]), save)
        for wrong in ("Save all", "Save…", "Save as", "Close & save", "Save online"):
            self.assertIsNone(buffercommit._save_item([dict(save, name=wrong)]))
        self.assertIsNone(buffercommit._save_item([save, dict(save, enabled=False)]))
        self.assertIsNone(buffercommit._save_item([dict(save, enabled=False)]))
