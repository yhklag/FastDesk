"""Regression checks for menu paths with recreated popup handles."""

import unittest

import retryhint


def menu(key, view, items):
    return dict(key=key, view=view, size=[320, 180], items=items)


def trace(*labels):
    return [dict(before=i, after=i+1, actions=[label]) for i, label in enumerate(labels)]


class RetryHintTests(unittest.TestCase):
    def test_redrawn_menu_recalls_abandoned_branch_but_forgets_after_edit(self):
        from PIL import Image
        old = menu(0, "editor", {"1": "MenuItem Edit @20,10", "2": "MenuItem Tools @68,11"})
        old["appearance"] = retryhint.appearance(Image.new("L", (64, 64), 110))
        now = dict(old, key=2, items={"4": "MenuItem Edit @21,10", "5": "MenuItem Tools @71,11"},
                   appearance=retryhint.appearance(Image.new("L", (64, 64), 112)))
        history = trace("Edit", "esc")
        views = {0: old, 1: menu(1, "popup", {}), 2: now}
        hint = retryhint.revisited(now, history, views)
        self.assertEqual((hint["avoid"], hint["prefer"]), (["4"], ["5"]))
        self.assertFalse(retryhint.revisited(dict(now, appearance="00"*96), history, views))
        history[-1]["preview_verified"] = True
        self.assertFalse(retryhint.revisited(now, history, views))

    def test_file_type_mismatch_rebinds_only_current_controls(self):
        pick = dict(view="popup", title="Save project", windows=[["#32770", [600, 440]]],
                    transition=dict(action=["Save"]), items={"2": "Button Cancel @51,112",
                                                              "4": "ocr Working (*.draft) @50,125"})
        cancel = retryhint.wrong_format("work.png", pick)
        self.assertEqual(cancel["actions"], [["click", "2"]])
        self.assertFalse(retryhint.wrong_format("work.draft", pick))
        self.assertFalse(retryhint.wrong_format("work.png", dict(pick, title="Open")))
        history = [dict(before=1, actions=["Cancel"], format_rejected=True)]
        state = menu(2, "editor", {"7": "Button Save @30,86", "6": "MenuItem Export @0,4"})
        self.assertEqual(retryhint.alternate("work.png", state, history, {1: pick}),
                         dict(reason="incompatible_format", avoid=["7"], prefer=["6"]))
        pick["items"]["3"] = "ocr Image (*.png) @22,77"
        self.assertFalse(retryhint.wrong_format("work.png", pick))
        self.assertFalse(retryhint.alternate("work.png", state, [], {1: pick}))

    def test_toggling_parent_hints_at_current_siblings_without_echoing_text(self):
        items = {"0": "MenuItem Private @12,8", "1": "MenuItem Other @75,8", "2": "MenuItem Below @110,38"}
        views = {0: menu(0, "editor", items), 1: menu(1, "editor", {**items, "3": "MenuItem Details @20,45"})}
        state = menu(2, "editor", {"9": items["0"], "7": items["1"], "1": items["2"]})
        self.assertEqual(retryhint.assess(state, trace("Private", "Private"), views),
                         dict(reason="closed_parent", avoid=["9"], prefer=["7"]))
        self.assertEqual(retryhint.assess(state, trace("Private", "Details"), views), {})

    def test_popup_route_needs_two_matching_round_trips_despite_handle_changes(self):
        views = {i: menu(i, "popup", {"0": "MenuItem Group @26,10", "1": "MenuItem More @26,32"})
                 if i % 2 == 0 else menu(i, "popup", {"0": "ocr Item @33,18"}) for i in range(5)}
        history = trace("Group", "Item", "Group", "Item")
        self.assertEqual(retryhint.assess(views[2], history[:2], views), {})
        self.assertEqual(retryhint.assess(views[4], history, views),
                         dict(reason="repeated_route", avoid=["0"], prefer=["1"]))
        views[1]["items"]["0"] = "ocr Different @33,18"
        self.assertEqual(retryhint.assess(views[4], history, views), {})

    def test_recovery_progress_and_broken_chains_reset_the_hint(self):
        views = {i: menu(i, "popup", {"0": "MenuItem Group @26,10", "1": "MenuItem More @26,32"})
                 for i in range(3)}
        for field in ("editor", "recovery", "rebound", "confirmed_audio", "preview_verified", "written"):
            history = trace("Group", "Group")
            history[0][field] = True
            self.assertEqual(retryhint.assess(views[2], history, views), {})
        self.assertEqual(retryhint.assess(views[2], trace("Group", "Group"), {0: views[0]}), {})

    def test_ambiguous_action_does_not_eliminate_another_target(self):
        views = {i: menu(i, "popup", {"1": "ocr Action @26,10", "2": "ocr Action @26,32"}) for i in range(3)}
        self.assertEqual(retryhint.assess(views[2], trace("Action", "Action"), views), {})
