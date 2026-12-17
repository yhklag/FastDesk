import gzip
import hashlib
import json
import unittest

import blackbox
import lab_ports
import unknown_acceptance as bench


def opaque(func):
    async def call(data):
        return func(data)
    return call


def vocabulary():
    # Stand-ins for independent transforms. The solver receives shuffled opaque keys.
    return {
        "91": opaque(lambda b: hashlib.sha256(b).hexdigest().encode()),
        "b3": opaque(lambda b: json.dumps(b.decode().splitlines()).encode()),
        "e8": opaque(lambda b: b.upper()),
        "d4": opaque(lambda b: b"\n".join(sorted(b.splitlines()))),
        "21": opaque(lambda b: b"\n".join(dict.fromkeys(b.splitlines()))),
        "42": opaque(lambda b: b"\n".join(v.strip() for v in b.splitlines() if v.strip())),
        "ce": opaque(gzip.compress),
    }


INTENT = dict(case="upper", order="asc", unique=True, compression="gzip")


class PredicateTests(unittest.TestCase):
    def test_unsupported_plan(self):
        for wrong in (dict(order="desc"), dict(unique=1), dict(compression="xz"),
                      dict(case="lower"), dict(steps=["91"])):
            with self.assertRaises(ValueError):
                blackbox.contract(bench.GOALS[0], dict(INTENT, **wrong))

    def test_numbers_fabricated_duplicates_and_stale_outputs_fail(self):
        original, ids = blackbox.initial(b"0034\nABC\nABC\n")
        for bad in (b"34\nABC", b"0034\nABC\nABC\nABC", b"0034\nwrong", b'[34,"ABC"]',
                    b"f"*64, gzip.compress(b"another"), gzip.compress(original.raw)+b"x"):
            try:
                value = blackbox.analyze(bad, original, ids, "k")
            except ValueError:
                value = None
            self.assertIsNone(value)
        after = blackbox.analyze(b"0034\nABC\n", original, ids, "k")
        self.assertIn("unique", after.facts)
        self.assertNotIn("retain", after.facts)

    def test_observation_cache_never_encodes_commands_or_data(self):
        self.assertEqual(blackbox.experience({"status": "failed", "observations": {"input": "private"}}), {})
        self.assertNotEqual(lab_ports.token("one", "Same"), lab_ports.token("two", "Same"))

    def test_blind_split_disjoint_identifiers(self):
        for seed in range(28011, 28027, 3):
            ids = [set(blackbox.initial(bench.dataset(i))[1]) for i in range(seed, seed+3)]
            self.assertFalse(ids[0] & ids[1] or ids[0] & ids[2] or ids[1] & ids[2])

    def test_restricted_controls(self):
        for label in ("Upload", "Remove account", "Sort and save", "Pay", "Send", "Remove cookies", "Copy"):
            self.assertFalse(lab_ports.LOCAL.fullmatch(label) and not lab_ports.DENY.search(label))


class BlackBoxTests(unittest.IsolatedAsyncioTestCase):
    async def test_learn_change_data_and_rebind_missing_control(self):
        goal = blackbox.contract(bench.GOALS[0], INTENT)
        ports = vocabulary()
        record = {}
        files = await blackbox.solve(ports, {}, bench.dataset(1), goal, record)
        self.assertEqual(gzip.decompress(files["gzip"]), files["json"])
        self.assertEqual(record["probes"], 2*len(ports))
        memory = blackbox.experience(dict(record, status="passed"))
        self.assertNotIn("0001", str(memory))
        for i in (2, 3):
            if i == 3:
                ports["fresh"] = ports.pop("e8")
            current = {}
            result = await blackbox.solve(ports, memory, bench.dataset(i), goal, current)
            self.assertNotEqual(result["json"], files["json"])
            self.assertEqual(current["probes"], 2 if i == 3 else 0)
            self.assertTrue(any(s["basis"] == "experience" for s in current["attempts"]))
        self.assertIn("fresh", current["solution"])
        self.assertTrue(any(s["basis"] == "transfer" for s in current["attempts"]))

    async def test_cached_action_that_stops_working(self):
        ports = vocabulary()
        cold = {}
        goal = blackbox.contract(bench.GOALS[0], INTENT)
        await blackbox.solve(ports, {}, bench.dataset(4), goal, cold)
        memory = blackbox.experience(dict(cold, status="passed"))
        ports["other"] = ports["e8"]
        ports["e8"] = opaque(lambda b: b"unrelated row")
        current = {}
        await blackbox.solve(ports, memory, bench.dataset(5), goal, current)
        self.assertNotIn("e8", current["solution"])
        self.assertTrue(any(s["port"] == "e8" and s["decision"] == "reject" for s in current["attempts"]))

    async def test_no_fabricated_artifacts_when_capability_missing(self):
        ports = vocabulary()
        del ports["ce"]
        record = {}
        with self.assertRaisesRegex(ValueError, "No verified solution"):
            await blackbox.solve(ports, {}, bench.dataset(1), blackbox.contract(bench.GOALS[0], INTENT),
                                 record, budget=8)
        self.assertLessEqual(len(record["attempts"]), 8)
        self.assertNotIn("solution", record)

    async def test_reserve_only_on_measured_gap(self):
        ports = vocabulary()
        withheld = ports.pop("e8")
        calls = []
        async def spare():
            calls.append(True)
            return {"previously unseen": withheld}
        goal = blackbox.contract(bench.GOALS[0], INTENT)
        record = {}
        await blackbox.solve(ports, {}, bench.dataset(6), goal, record, reserve=spare)
        self.assertEqual(record["reserve"]["missing"], ["upper"])
        self.assertEqual(record["reserve"]["remaining"], [])
        self.assertIn("previously unseen", record["solution"])
        await blackbox.solve(vocabulary(), {}, bench.dataset(7), goal, {}, reserve=spare)
        self.assertEqual(calls, [True])
