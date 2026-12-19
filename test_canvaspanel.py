"""Safety and dynamic menu planning for native canvas transform dialogs."""

import unittest
from unittest.mock import Mock, patch

import ensemble
import surfacechoice as sc


class ImagePanelTests(unittest.TestCase):
    menu = "Transform > Flip/Rotate"

    def test_only_scoped_group_admits_separator(self):
        labels = [self.menu, "File > Save"]
        self.assertTrue(sc.panel_label(self.menu))
        self.assertTrue(sc.panel_label("Image > Rotate & Flip..."))
        for name in ["File > Flip/Rotate", "Edit > Flip/Rotate settings",
                     "Transform > Flip/Rotate/import", "https://flip/rotate", "C:/Flip/Rotate"]:
            self.assertFalse(sc.panel_label(name))
        self.assertEqual(sc._panel_entry(labels), tuple(labels))
        self.assertIsNone(sc._panel_entry(labels + [self.menu]))
        self.assertIsNone(sc._panel_entry(labels + ["File > Save"]))
        self.assertIsNone(sc._panel_entry([self.menu, "File > Save Project As"]))

    def test_proposal_requires_fresh_document_and_supported_target(self):
        state = dict(view="editor", windows=[("one", (500, 500))], capability=dict(visible="source"),
                     items={"x": "command " + self.menu, "y": "command File > Save"})
        self.assertTrue(sc.propose(state, ["flip"], []))
        self.assertFalse(sc.propose(state, ["gray"], []))
        self.assertFalse(sc.propose(dict(state, windows=state["windows"] * 2), ["mirror"], []))
        self.assertFalse(sc.propose(dict(state, project=True), ["ccw"], []))
        self.assertFalse(sc.propose(state, ["ccw"], [dict(actions=["Flip"])]))

    def test_angle_presets_and_composition_use_available_controls(self):
        def radio(name, **overrides):
            return dict(dict(kind="RadioButton", name=name, enabled=True), **overrides)
        opts = sc._panel_options([radio("90 Degrees "), radio("180°"), radio("270 degrees"),
                                  radio("Flip Horizontal"), radio("Mirror Vertically"), radio("Other")])
        self.assertEqual(set(opts), {"cw", "ccw", "half", "mirror", "flip"})
        available = {key: row["name"] for key, row in opts.items()}
        for key in opts:
            self.assertEqual(sc._orientation(available, [key], [])["expect"], key)
        opts = sc._panel_options([radio("90°"), radio("90 degrees"), radio("Flip horizontal", enabled=False),
                                  radio("180°", kind="Text"), radio("15 degrees"), radio("Flip vertical")])
        self.assertEqual(set(opts), {"flip"})
        two = {"flip": "Flip vertical", "mirror": "Mirror horizontal"}
        step = sc._orientation(two, ["half"], [])
        self.assertFalse(step["final"])
        self.assertTrue(sc._orientation(two, ["half"], step["probe"])["final"])

    def test_unowned_panel_stops_without_click(self):
        bridge = Mock()
        with (patch.object(sc.relay, "active"), patch.object(ensemble, "present", return_value=[2]),
              patch.object(sc.gui, "GetWindow", return_value=3), patch.object(sc.gui, "PostMessage") as send,
              patch.object(sc.time, "sleep"), self.assertRaisesRegex(ValueError, "Unexpected transform popup")):
            sc._panel_move(Mock(), 1, bridge, ["cw"], [], dict(actions=[]))
        bridge.call.assert_not_called()
        send.assert_not_called()

    def test_mdi_expansion_requires_one_visible_matching_document(self):
        with (patch.object(sc.gui, "IsWindowVisible", return_value=True),
              patch.object(sc.gui, "GetParent", side_effect=lambda w: 1 if w == 2 else 2),
              patch.object(sc.gui, "GetWindowText", return_value="active.png"),
              patch.object(sc.gui, "GetWindowLong", return_value=0),
              patch.object(sc.roam, "children") as children, patch.object(sc.roam, "pid", return_value=8),
              patch.object(sc.gui, "PostMessage") as send, patch.object(sc.time, "sleep")):
            children.return_value = [(2, "MDIClient", 0, ""), (3, "view", 0, ""), (4, "view", 0, "")]
            sc._expand_document(Mock(pid=8), 1, "active.png")
            children.return_value.pop()
            sc._expand_document(Mock(pid=8), 1, "inactive.png")
            send.assert_not_called()
            sc._expand_document(Mock(pid=8), 1, "active.png")
        send.assert_called_once_with(2, 0x225, 3, 0)
