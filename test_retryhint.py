"""Regression checks for menu paths with recreated popup handles."""

import unittest

import retryhint


def menu(key, view, items):
    return dict(key=key, view=view, size=[320, 180], items=items)


def trace(*labels):
    return [dict(before=i, after=i+1, actions=[label]) for i, label in enumerate(labels)]


class RetryHintTests(unittest.TestCase):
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
