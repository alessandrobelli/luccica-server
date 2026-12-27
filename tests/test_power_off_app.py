"""Run from the repository root with:  python -m unittest discover tests

The server's side of "Turn off the PC when this book finishes": that the workers, hold, delete and the start ask
power_off.py at the right moments. The shutdown command and the speech models are stand-ins."""

import unittest

from test_uploads import MISSING, run_in_a_home

# tried in a Python of its own (run_in_a_home). The stand-in for the command goes in first: nothing here can turn a
# computer off
_APP = """
import json, subprocess, threading, time, types
from raccontami_sync import app as server, power_off
from raccontami_sync.jsonfile import write_json

calls = []
server.power.run = lambda argv, **_: calls.append(argv) or subprocess.CompletedProcess(argv, 0)
power_off.available = lambda platform=None: True


class At_once:  # stands in for threading.Timer: no test waits a minute
    def __init__(self, seconds, then):
        self.then = then

    def start(self):
        self.then()

    def cancel(self):
        pass


server.power.timer = At_once


def job(jid, state, kind="narrate", on=False, on_fail=False):
    j = server.JobState(jid, kind)
    j.dir.mkdir(parents=True, exist_ok=True)
    write_json(j.dir / "meta.json", {"lang": "en", "tokens": ["a"], "paragraphs": [0]})
    j.state = j.stage = state
    j.power_off, j.power_off_on_fail = on, on_fail
    j.save()
    server.jobs[jid] = j
    return j


def fresh():
    server.jobs.clear()
    calls.clear()


def fail(*a, **k):
    raise RuntimeError("boom")


def worked(kind, run, jid):
    \"\"\"How often the computer is turned off when a chosen job goes through its worker.\"\"\"
    fresh()
    j = job(jid, "queued", kind, on=True)
    (j.dir / "audio.wav").write_bytes(b"x")
    line = server.work if kind == "sync" else server.narrations
    (server.pipeline if kind == "sync" else server.narrate).run = run
    line.put(jid)
    end = time.time() + 30
    while (j.power_off or j.state in ("queued", "running")) and time.time() < end:
        time.sleep(0.05)
    time.sleep(0.2)
    return len(calls)


def done(*a, **k):
    return types.SimpleNamespace(to_json=lambda: {}, stats={}, duration=1.0)


threading.Thread(target=server._worker, daemon=True).start()
threading.Thread(target=server._narration_worker, daemon=True).start()
out = {"sync_done": worked("sync", done, "s1"), "sync_failed": worked("sync", fail, "s2"),
       "narration_done": worked("narrate", done, "n1"), "narration_failed": worked("narrate", fail, "n2")}

fresh(); job("n3", "done", on=True); server.put_on_hold(job("n4", "queued"))
out["last_one_held"] = len(calls)
fresh(); job("n3", "done", on=True); job("n4", "queued"); server.delete_job("n4")
out["last_one_deleted"] = len(calls)
fresh(); chosen = job("n5", "running", on=True, on_fail=True); server.put_on_hold(chosen)
out["running_one_held"] = [chosen.power_off, len(calls)]
fresh(); job("n6", "queued", on=True, on_fail=True); server.delete_job("n6")
out["chosen_deleted"] = len(calls)

# a start: the jobs are read again from their folders
import shutil, queue
shutil.rmtree(server.JOBS, ignore_errors=True); server.JOBS.mkdir()
server.work, server.narrations = queue.Queue(), queue.Queue()  # the workers above stay on the old ones
fresh(); job("n7", "queued", on=True, on_fail=True); job("n8", "done", on=True)
server.jobs.clear()
server.HIDDEN, server.unfinished.interactive = False, lambda: False
server._load_existing()
out["restart"] = [server.jobs["n7"].power_off_on_fail, server.jobs["n8"].power_off, len(calls)]
print("RESULT " + json.dumps(out))
"""


@unittest.skipIf(MISSING, f"the app needs the server's Python environment (missing: {', '.join(MISSING)})")
class AppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = run_in_a_home(_APP)

    def test_a_finished_sync_turns_off(self):
        self.assertEqual(1, self.out["sync_done"])

    def test_a_failed_sync_does_not(self):
        self.assertEqual(0, self.out["sync_failed"])

    def test_a_finished_narration_turns_off(self):
        self.assertEqual(1, self.out["narration_done"])

    def test_a_failed_narration_does_not(self):
        self.assertEqual(0, self.out["narration_failed"])

    def test_holding_the_last_job_waited_for_turns_off(self):
        self.assertEqual(1, self.out["last_one_held"])

    def test_deleting_the_last_job_waited_for_turns_off(self):
        self.assertEqual(1, self.out["last_one_deleted"])

    def test_holding_the_chosen_narration_cancels_at_once(self):
        self.assertEqual([False, 0], self.out["running_one_held"])

    def test_deleting_the_chosen_job_does_not_turn_off(self):
        self.assertEqual(0, self.out["chosen_deleted"])

    def test_a_start_with_work_left_keeps_the_choices(self):
        self.assertEqual([True, True, 0], self.out["restart"])


if __name__ == "__main__":
    unittest.main()
