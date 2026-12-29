"""Run from the repository root with:  python -m unittest discover tests

The jobs of several readers: who may put one on hold and continue it, and what each is told about a book two of them
have sent. Tried through the app's own routes; the speech models are stand-ins."""

import unittest

from test_unfinished import APP_UNREACHABLE_MARKS
from test_uploads import MISSING, run_in_a_home

_SETUP = r"""
import json, threading, time, types
from starlette.testclient import TestClient
import raccontami_sync.app as server
from raccontami_sync import narrate, unfinished
from raccontami_sync.jsonfile import read_json, write_json


def client(token):
    return TestClient(server.app, raise_server_exceptions=False, headers={"Authorization": f"Bearer {token}"})


def answer(r):
    return [r.status_code, r.json().get("detail") or r.json().get("state")]


out, me = {}, client("test")
anna, bruno = (client(me.post("/v1/readers", json={"name": n}).json()["pairing"]["token"]) for n in ("Anna", "Bruno"))
marks = {r.id: r.mark for r in server.readers.all()}
"""

_HOLD = _SETUP + r"""
count = 0


def job(state="queued", kind="narrate", by=(anna,)):
    # a job of its own, as each of [by] has sent it
    global count
    count += 1
    j = server.JobState(f"n{count:019d}", kind)
    j.dir.mkdir(parents=True)
    write_json(j.dir / "meta.json", {"lang": "en", "tokens": ["one", "two"], "paragraphs": [0]})
    j.state = j.stage = state
    j.save()
    server.jobs[j.id] = j
    for who in by:
        send(j, who)
    return j


def send(j, who):
    server._sent(j, server.readers.who(who.headers["Authorization"].encode()))


def hold(who, j):
    return answer(who.post(f"/v1/jobs/{j.id}/hold"))


def go_on(who, j):
    return answer(who.post(f"/v1/jobs/{j.id}/continue"))


def can(who, j):
    found = next(x for x in who.get("/v1/jobs").json() if x["id"] == j.id)["can"]
    return [found["hold"], found["continue"]]


def on_disk(j):
    return read_json(j.dir / "status.json").get("heldBy")


j = job()
out["own"] = [can(anna, j), hold(anna, j), on_disk(j) == marks["anna"], can(anna, j), go_on(anna, j), on_disk(j), can(anna, j)]
j = job("running")
out["own_running"] = [hold(anna, j)[0], j.hold, j.held_by == marks["anna"], go_on(anna, j)[0], j.hold, j.held_by]
out["running_sync"] = hold(anna, job("running", "sync"))[0]
out["done"] = [hold(anna, job("done"))[0], go_on(anna, job("done"))[0]]
j = job(by=(bruno,))
out["anothers"] = [hold(anna, j)[0], go_on(anna, j)[0], j.state]
out["unknown"] = [me.post("/v1/jobs/nope/hold").status_code, me.post("/v1/jobs/nope/continue").status_code]

shared = job(by=(anna, bruno))
out["shared"] = [can(anna, shared), hold(anna, shared), shared.state, can(me, shared), hold(me, shared)[0]]
with_first = job(by=(me, anna))
out["shared_with_the_first"] = hold(anna, with_first)[0]
j = job()
j.power_off = True
out["power_off"] = [can(anna, j), hold(anna, j), j.state]

j = job()
hold(me, j)
out["first_holds"] = [on_disk(j), can(anna, j), go_on(anna, j), j.state, go_on(me, j)[0], j.state]
j = job("running")
hold(me, j)
out["first_holds_running"] = [hold(anna, j)[0], j.held_by, go_on(anna, j)[0], j.hold]
j = job()
hold(anna, j)
out["first_takes_over"] = [hold(me, j)[0], on_disk(j), go_on(anna, j)[0]]
j = job("running")
hold(anna, j)
out["first_takes_over_running"] = [hold(me, j)[0], j.held_by, go_on(anna, j)[0]]
j = job()
hold(anna, j)
me.post("/v1/hold")
out["hold_all_takes_over"] = [on_disk(j), go_on(anna, j)[0]]
j = job()
hold(anna, j)
me.post("/v1/continue")
out["continue_all"] = [j.state, j.held_by]

j = job("failed")
(j.dir / "pieces").mkdir()
(j.dir / "pieces" / "00000.wav").write_bytes(b"x")
out["failed"] = [can(anna, j), go_on(anna, j)[0]]

# somebody else sends the book that is on hold
j = job()
hold(anna, j)
send(j, anna)
out["sent_again_by_who_paused"] = j.state
send(j, bruno)
out["sent_by_another"] = [j.state, on_disk(j)]
j = job("running")
hold(anna, j)
send(j, bruno)
out["sent_by_another_while_it_stops"] = [j.hold, j.held_by]
j = job()
hold(me, j)
send(j, bruno)
out["sent_by_another_on_a_first_readers_hold"] = j.state
j = job(by=(anna, bruno))
bruno.delete(f"/v1/jobs/{j.id}")
out["alone_again"] = hold(anna, j)[0]
j = job(by=(anna, bruno))
me.delete("/v1/readers/bruno")
out["the_other_was_removed"] = hold(anna, j)[0]
j = job(by=(me, anna))
hold(me, j)
me.delete(f"/v1/jobs/{j.id}")
out["first_left_held"] = [j.state, j.held_by, anna.post(f"/v1/jobs/{j.id}/continue").status_code]
out["still_admin"] = [anna.post(p, json={"on": True}).status_code for p in ("/v1/hold", "/v1/continue", f"/v1/jobs/{j.id}/power-off")]

# a hold taken back while the voice is being stopped for it: the narration goes on, it has not failed
server.jobs.clear()
j, runs = job(), []


def run(models, folder, data, progress, stop, on_release, note):
    runs.append(1)
    if len(runs) == 1:
        server.put_on_hold(j, marks["anna"])
        assert stop()
        send(j, me)
        raise RuntimeError("The voice stopped with an error")
    return types.SimpleNamespace(to_json=lambda: {}, stats={}, duration=1.0)


server.narrate.run = run
while not server.narrations.empty():
    server.narrations.get()
server.narrations.put(j.id)
threading.Thread(target=server._narration_worker, daemon=True).start()
end = time.time() + 20
while j.state not in ("done", "failed") and time.time() < end:
    time.sleep(0.02)
out["taken_back"] = [j.state, len(runs), j.held_by]

# a continue that arrives right when the worker hits the except branch cannot leave the job held with held_by=None
import queue
server.narrations = queue.Queue()
server.jobs.clear()
j = job()
runs = []
entered, proceed = threading.Event(), threading.Event()


def run_race(models, folder, data, progress, stop, on_release, note):
    runs.append(1)
    if len(runs) == 1:
        server.put_on_hold(j, marks["anna"])
        assert stop()
        entered.set()
        proceed.wait(5)
        raise RuntimeError("The voice stopped with an error")
    return types.SimpleNamespace(to_json=lambda: {}, stats={}, duration=1.0)


server.narrate.run = run_race
server.narrations.put(j.id)
threading.Thread(target=server._narration_worker, daemon=True).start()
entered.wait(5)
proceed.set()
res = anna.post(f"/v1/jobs/{j.id}/continue")
end = time.time() + 20
while j.state not in ("done", "failed", "held") and time.time() < end:
    time.sleep(0.02)
out["hold_race"] = [res.status_code, j.state, j.held_by]

# a start
server.narrations = queue.Queue()  # the worker above stays on the old one
answers = {}
server.HIDDEN, server.unfinished.interactive = False, lambda: True
server.unfinished.choose = lambda found, seconds: answers
for name, choice in (("left", None), ("go_on", "continue"), ("held", "hold")):
    server.jobs.clear()
    j = job()
    hold(anna, j)
    if choice:
        answers[j.id] = choice
    server.jobs.clear()
    server._load_existing()
    j = server.jobs[j.id]
    out["start_" + name] = [j.state, j.held_by == marks["anna"], on_disk(j) == marks["anna"], j.held_by, go_on(anna, j)[0] if name == "held" else None]

# automatic hidden tray start-up hold: held by no one, so the first sender who taps continue resumes it
server.narrations = queue.Queue()
server.jobs.clear()
j_auto = job(by=(me, anna))
server.HIDDEN, server.tray.why_not = True, lambda: None
server.jobs.clear()
server._load_existing()
j_auto = server.jobs[j_auto.id]
out["auto_start_hold"] = [j_auto.state, j_auto.held_by, on_disk(j_auto), can(anna, j_auto), can(me, j_auto), go_on(anna, j_auto)[0], j_auto.state]

# legacy held status file without heldBy: resumable by Anna; owner taking it over makes it primary-only
server.HIDDEN, server.unfinished.interactive = False, lambda: False
server.jobs.clear()
j_legacy = job("held")
out["legacy_held"] = [j_legacy.held_by, can(anna, j_legacy), go_on(anna, j_legacy)[0], j_legacy.state]
server.jobs.clear()
j_take = job("held")
out["first_takes_over_none"] = [hold(me, j_take)[0], on_disk(j_take), can(anna, j_take), go_on(anna, j_take)[0]]
print("RESULT " + json.dumps(out))
"""


@unittest.skipIf(MISSING, f"the app needs the server's Python environment (missing: {', '.join(MISSING)})")
class HoldTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = run_in_a_home(_HOLD)

    def test_a_reader_pauses_and_continues_what_only_they_sent(self):
        self.assertEqual([[True, False], [200, "held"], True, [False, True], [200, "queued"], None, [True, False]], self.out["own"])

    def test_a_reader_pauses_and_continues_their_running_narration(self):
        self.assertEqual([200, True, True, 200, False, None], self.out["own_running"])

    def test_a_running_sync_cannot_be_held(self):
        self.assertEqual(409, self.out["running_sync"])

    def test_a_finished_job_can_be_neither_held_nor_continued(self):
        self.assertEqual([409, 409], self.out["done"])

    def test_the_job_of_another_is_not_there(self):
        self.assertEqual([404, 404, "queued"], self.out["anothers"])

    def test_an_unknown_job_is_404(self):
        self.assertEqual([404, 404], self.out["unknown"])

    def test_a_book_two_wait_for_is_held_by_the_first_reader_only(self):
        self.assertEqual([[False, False], 409, "queued", [True, False], 200],
                         [self.out["shared"][0], self.out["shared"][1][0], *self.out["shared"][2:]])

    def test_a_book_the_first_reader_sent_too_goes_on(self):
        self.assertEqual(409, self.out["shared_with_the_first"])

    def test_a_book_the_computer_turns_off_after_goes_on(self):
        self.assertEqual([[False, False], 409, "queued"], [self.out["power_off"][0], self.out["power_off"][1][0], self.out["power_off"][2]])

    def test_only_the_first_reader_ends_their_own_hold(self):
        found = self.out["first_holds"]
        self.assertEqual(["primary", [False, False], 403, "held", 200, "queued"], [*found[:2], found[2][0], *found[3:]])

    def test_the_first_readers_hold_stays_theirs_while_the_voice_stops(self):
        self.assertEqual([200, "primary", 403, True], self.out["first_holds_running"])

    def test_the_first_reader_takes_a_pause_over(self):
        self.assertEqual([[200, "primary", 403]] * 2, [self.out["first_takes_over"], self.out["first_takes_over_running"]])

    def test_so_does_holding_everything(self):
        self.assertEqual(["primary", 403], self.out["hold_all_takes_over"])

    def test_continuing_everything_ends_every_pause(self):
        self.assertEqual(["queued", None], self.out["continue_all"])

    def test_a_reader_continues_their_failed_narration(self):
        self.assertEqual([[False, True], 200], self.out["failed"])

    def test_who_paused_a_book_and_sends_it_again_keeps_it_paused(self):
        self.assertEqual("held", self.out["sent_again_by_who_paused"])

    def test_a_pause_never_stops_the_next_one_who_sends_the_book(self):
        self.assertEqual([["queued", None], [False, None]], [self.out["sent_by_another"], self.out["sent_by_another_while_it_stops"]])

    def test_the_first_readers_hold_stays_when_somebody_sends_the_book(self):
        self.assertEqual("held", self.out["sent_by_another_on_a_first_readers_hold"])

    def test_a_reader_who_is_alone_with_a_book_again_can_pause_it(self):
        self.assertEqual([200, 200], [self.out["alone_again"], self.out["the_other_was_removed"]])

    def test_everything_at_once_stays_with_the_first_reader(self):
        self.assertEqual([403] * 3, self.out["still_admin"])

    def test_a_hold_taken_back_while_the_voice_stops_is_no_failure(self):
        self.assertEqual(["done", 2, None], self.out["taken_back"])

    def test_a_continue_racing_the_workers_hold_does_not_strand_the_job(self):
        code, state, held_by = self.out["hold_race"]
        self.assertEqual(200, code)
        self.assertFalse(state == "held" and held_by is None, self.out["hold_race"])

    def test_when_the_first_reader_leaves_a_shared_held_job_it_goes_on(self):
        self.assertEqual(["queued", None, 200], self.out["first_left_held"])

    def test_who_paused_is_known_after_a_start_that_leaves_it(self):
        self.assertEqual(["held", True, True], self.out["start_left"][:3])

    def test_what_is_answered_at_the_start_is_the_first_readers(self):
        self.assertEqual([["queued", False, False, None], ["held", False, False, "primary", 403]],
                         [self.out["start_go_on"][:4], self.out["start_held"]])

    def test_an_automatic_start_hold_can_be_resumed_by_whoever_sent_it_first(self):
        self.assertEqual(["held", None, None, [False, True], [False, True], 200, "queued"], self.out["auto_start_hold"])

    def test_a_legacy_held_job_with_no_owner_can_be_resumed_by_the_sender(self):
        self.assertEqual([None, [False, True], 200, "queued"], self.out["legacy_held"])

    def test_the_first_reader_can_take_over_a_no_one_hold(self):
        self.assertEqual([200, "primary", [False, False], 403], self.out["first_takes_over_none"])

    def test_no_refusal_reads_as_an_unreachable_server(self):
        said = [self.out[k][n][1].lower() for k, n in (("shared", 1), ("power_off", 1), ("first_holds", 2))]
        self.assertEqual([], [(m, s) for s in said for m in APP_UNREACHABLE_MARKS if m in s])


_LABELS = _SETUP + r"""
narrate.voices = lambda data: {"en": {"engine": "qwen3", "speaker": "ryan", "label": "Ryan"}}
TEXT = {"lang": "en", "tokens": ["Once", "upon"], "paragraphs": [0]}


def told(who, path="/v1/jobs"):
    # the names in what a reader is shown: of the jobs with their words, or of the books
    r = who.get(path).json()
    if path == "/v1/books":
        return [[b["title"], b["device"]] for b in r["books"]]
    return [[j["details"]["title"], j["details"]["device"], j["about"].split('"')[1] if j["about"].startswith('"') else None] for j in r]


def everybody(path="/v1/jobs"):
    return {"me": told(me, path), "anna": told(anna, path), "bruno": told(bruno, path)}


def narration(who, **more):
    return who.post("/v1/narrations", json={**TEXT, **more}).json()["id"]


def sync(who, title, device, audio=b"sound " * 50, meta={"lang": "en", "tokens": ["one", "two"]}):
    return who.post("/v1/jobs", files={"audio": ("a.mp3", audio)}, data={"meta": json.dumps({**meta, "title": title, "device": device})}).json()["id"]


n = narration(anna, title="Anna's book", device="Anna's phone")
told(anna)  # what is worked out once must not be what the next one gets
narration(bruno, title="Bruno's book", device="Bruno's phone")
out["narration"] = everybody()
narration(anna, title="Anna's new name", device="Anna's phone")
out["renamed"] = everybody()
narration(me, title="Mine", device="PC")
out["first_too"] = everybody()
server.jobs.pop(n)

s = sync(anna, "Anna's sound", "Anna's phone")
sync(bruno, None, None)
out["without_a_name"] = everybody()
sync(bruno, "Bruno's sound", "Bruno's phone")
j = server.jobs[s]
out["sync"] = everybody()
j.state, j.error = "failed", "FileNotFoundError: C:\\Users\\somebody\\server-data\\jobs\\x"
out["errors"] = [c.get("/v1/jobs").json()[0]["error"] for c in (me, anna)]
sync(bruno, "Bruno's sound", "Bruno's phone")  # Retry: the job's folder is made again
out["retried"] = everybody()
j = server.jobs[s]
j.state = "done"
write_json(j.dir / "result.json", {"version": 3})
j.save()
out["books"] = everybody("/v1/books")

# the same audio with new words, from both
write_json(j.dir / "transcript.json", {})
new = {"lang": "en", "tokens": ["one", "two", "three"]}
t = anna.post(f"/v1/jobs/{s}/retext", json={**new, "title": "A3", "device": "AP"}).json()["id"]
bruno.post(f"/v1/jobs/{s}/retext", json={**new, "title": "B3", "device": "BP"})
server.jobs.pop(s)
out["retext"] = everybody()
server.jobs.clear()
alone = narration(me, title="Only mine", device="PC", tokens=["Only", "me"])
out["alone"] = read_json(server.JOBS / alone / "label.json")
out["page"] = me.get("/").headers.get("content-security-policy")
print("RESULT " + json.dumps(out))
"""


@unittest.skipIf(MISSING, f"the app needs the server's Python environment (missing: {', '.join(MISSING)})")
class LabelsTest(unittest.TestCase):
    """The same book from two readers is one job, with the name and the device each has sent."""

    ANNA, BRUNO = ["Anna's book", "Anna's phone", "Anna's book"], ["Bruno's book", "Bruno's phone", "Bruno's book"]

    @classmethod
    def setUpClass(cls):
        cls.out = run_in_a_home(_LABELS)

    def test_each_reader_sees_their_own_name_and_device(self):
        self.assertEqual({"me": [self.ANNA], "anna": [self.ANNA], "bruno": [self.BRUNO]}, self.out["narration"])

    def test_a_new_name_is_for_who_gave_it_and_for_the_first_reader(self):
        new = ["Anna's new name", "Anna's phone", "Anna's new name"]
        self.assertEqual({"me": [new], "anna": [new], "bruno": [self.BRUNO]}, self.out["renamed"])

    def test_the_first_reader_sees_their_own_name_once_they_sent_it_too(self):
        self.assertEqual({"me": [["Mine", "PC", "Mine"]], "anna": [["Anna's new name", "Anna's phone", "Anna's new name"]],
                          "bruno": [self.BRUNO]}, self.out["first_too"])

    def test_who_sent_no_name_sees_none(self):
        self.assertEqual([[None, None, None]], self.out["without_a_name"]["bruno"])

    def test_it_is_the_same_for_a_sync(self):
        self.assertEqual([[["Anna's sound", "Anna's phone", "Anna's sound"]], [["Bruno's sound", "Bruno's phone", "Bruno's sound"]]],
                         [self.out["sync"]["anna"], self.out["sync"]["bruno"]])

    def test_one_who_sends_a_failed_book_again_does_not_rename_it_for_the_other(self):
        self.assertEqual(self.out["sync"], self.out["retried"])

    def test_the_books_are_named_the_same_way(self):
        self.assertEqual({"me": [["Anna's sound", "Anna's phone"]], "anna": [["Anna's sound", "Anna's phone"]],
                          "bruno": [["Bruno's sound", "Bruno's phone"]]}, self.out["books"])

    def test_it_is_the_same_for_new_words(self):
        self.assertEqual({"me": [["A3", "AP", "A3"]], "anna": [["A3", "AP", "A3"]], "bruno": [["B3", "BP", "B3"]]}, self.out["retext"])

    def test_a_server_with_one_reader_writes_what_it_always_did(self):
        self.assertEqual({"title": "Only mine", "device": "PC"}, self.out["alone"])

    def test_the_raw_error_is_for_the_first_reader_only(self):
        first, other = self.out["errors"]
        self.assertEqual((True, False, True), ("somebody" in first, "somebody" in other, "Retry" in other))

    def test_no_other_page_can_frame_the_servers(self):
        self.assertEqual("frame-ancestors 'none'", self.out["page"])


if __name__ == "__main__":
    unittest.main()
