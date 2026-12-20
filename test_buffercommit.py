import unittest

from PIL import Image

import buffercommit


class SaveBarTests(unittest.TestCase):
    def test_painted_heading_requires_menu_neighbors(self):
        heading = ("File", 24, 14)
        valid = [heading, ("Edit", 64, 13), ("View", 120, 15)]
        self.assertEqual(buffercommit._heading(valid), heading)
        self.assertIsNone(buffercommit._heading([heading, ("Edit", 64, 13)]))
        self.assertIsNone(buffercommit._heading(valid + [("File", 320, 12)]))
        self.assertIsNone(buffercommit._heading([heading, ("Edit", 64, 13), ("Help", 120, 48)]))

    def test_motion_or_ambiguous_ocr_requires_fresh_localization(self):
        image = Image.new("RGB", (720, 540))
        box = (2, 30, 502, 60)
        strip = image.crop(box)
        controls = {0: ("File", 28, 45, "ocr", None), 1: ("View", 119, 46, "ocr", None),
                    2: ("Help", 236, 44, "ocr", None)}

        def confirmed(rows, size=image.size):
            return buffercommit.same_heading(image, rows, size, box, strip, "File", 25, 13)

        self.assertTrue(confirmed(controls))
        self.assertFalse(confirmed(controls, (720, 550)))
        self.assertFalse(confirmed({0: controls[0], 1: controls[1]}))
        self.assertFalse(confirmed({**controls, 0: ("File", 44, 45, "ocr", None)}))
        self.assertFalse(confirmed({**controls, 3: ("File", 80, 45, "ocr", None)}))
        self.assertFalse(confirmed({**controls, 1: ("View", 119, 46, "item", None)}))
        image.putpixel((71, 83), (1, 2, 3))
        self.assertTrue(confirmed(controls))
        image.putpixel((71, 48), (1, 2, 3))
        self.assertFalse(confirmed(controls))

    def test_save_requires_unique_enabled_exact_command(self):
        save = dict(kind="MenuItem", name="&Save\tCtrl+S", enabled=True)
        save_as = dict(save, name="Save as...")
        self.assertIs(buffercommit._save_item([save, save_as]), save)
        for wrong in ("Save all", "Save…", "Save as", "Close & save", "Save online"):
            self.assertIsNone(buffercommit._save_item([dict(save, name=wrong)]))
        self.assertIsNone(buffercommit._save_item([save, dict(save, enabled=False)]))
        self.assertIsNone(buffercommit._save_item([dict(save, enabled=False)]))
