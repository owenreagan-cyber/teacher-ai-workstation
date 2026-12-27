"""When the classifier may run, with fake probes, a fake clock and a fake model."""
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime

from cos.files import classifier, model_pass
from cos.files.schedule import Deferred, Gate, model_slot
from cos.tools import CmdResult

SATURDAY = datetime(2027, 1, 9, 10, 0)
MONDAY = datetime(2027, 1, 11, 10, 0)


def probes(level="1\n", assertions="No assertions.\n"):
    def run(argv, timeout=5, cwd=None):
        out = level if "sysctl" in argv[0] else assertions
        return CmdResult(1, "") if out is None else CmdResult(0, out)
    return run


class GateTests(unittest.TestCase):
    def reason(self, now=SATURDAY, **kw):
        return Gate(run=probes(**kw), now=lambda: now).reason()

    def test_free_to_run(self):
        self.assertEqual(self.reason(), "")

    def test_class_hours_are_school_days_from_half_past_seven_to_half_past_three(self):
        for now, waits in ((MONDAY, True), (MONDAY.replace(hour=7, minute=29), False),
                           (MONDAY.replace(hour=7, minute=30), True), (MONDAY.replace(hour=15, minute=29), True),
                           (MONDAY.replace(hour=15, minute=30), False), (SATURDAY, False)):
            self.assertEqual(bool(self.reason(now)), waits, now)

    def test_memory_pressure_and_unknown_pressure_wait(self):
        for level in ("2\n", "4\n", None, ""):
            self.assertTrue(self.reason(level=level), level)

    def test_a_call_or_unknown_call_state_waits(self):
        for text in ("Resources: audio-in BuiltIn\n", "pid 5(zoom.us): PreventUserIdleDisplaySleep\n", None):
            self.assertTrue(self.reason(assertions=text), text)
        self.assertEqual(self.reason(assertions="Resources: audio-out\n"), "")

    def test_a_long_job_stops_when_a_call_starts_and_at_once_on_stop(self):
        state = {"clock": 0.0, "assertions": "none", "stop": False}

        def may_run():
            if state["stop"]:
                raise Deferred("stopped")
        gate = Gate(run=lambda argv, timeout=5: probes(assertions=state["assertions"])(argv),
                    now=lambda: SATURDAY, monotonic=lambda: state["clock"], may_run=may_run)
        gate.check()
        state["assertions"] = "audio-in"
        gate.beat()                                 # just checked: not probed again yet
        state["clock"] = 31.0
        with self.assertRaises(Deferred):
            gate.beat()
        state.update(stop=True, clock=31.5, assertions="none")
        with self.assertRaisesRegex(Deferred, "stopped"):
            gate.beat()


class Client:
    model = model_pass.MODEL

    def __init__(self):
        self.seen = []

    def chat(self, messages, fmt=None):
        self.seen.append(messages[0]["content"])
        return {"content": json.dumps({"subject": "Math", "resource_type": "Worksheet"})}, self.model


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="files-model-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.gate = Gate(run=probes(), now=lambda: SATURDAY)

    def rec(self, state, text="body"):
        return {"name": state + ".txt", "state": state, "text": text, "folder": None, "proposed_name": None}

    def test_a_suggestion_never_changes_what_may_move(self):
        records = [self.rec(classifier.NEEDS_REVIEW), self.rec(classifier.PROTECTED, ""),
                   self.rec(classifier.WITHHELD, ""), self.rec(classifier.PROPOSED)]
        client = Client()
        self.assertEqual(model_pass.suggest(records, client, self.gate, self.tmp, loaded=lambda: []), 1)
        self.assertEqual(len(client.seen), 1)
        self.assertEqual(records[0]["suggestion"], "Math · Worksheet")
        self.assertEqual((records[0]["state"], records[0]["folder"]), (classifier.NEEDS_REVIEW, None))

    def test_one_model_at_a_time(self):
        with self.assertRaises(Deferred):
            with model_slot(self.tmp, "a", lambda: ["another:70b"]):
                self.fail("ran beside another model")
        with model_slot(self.tmp, "a", lambda: ["a"]):
            with self.assertRaises(Deferred):
                with model_slot(self.tmp, "a", lambda: []):
                    self.fail("two jobs held the slot")

        def broken():
            raise OSError("no server")
        with self.assertRaises(Deferred):
            with model_slot(self.tmp, "a", broken):
                self.fail("ran without knowing what is loaded")


if __name__ == "__main__":
    unittest.main()
