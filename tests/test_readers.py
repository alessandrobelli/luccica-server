"""The readers of a server, each with a token and stories of their own (readers.py): the list, the command line,
and what each may see and do through the server's routes."""

import contextlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

from raccontami_sync import readers as r
from raccontami_sync.gate import Gate
from raccontami_sync.jsonfile import read_json, write_json
from test_uploads import MISSING, run_in_a_home

BOOK = "0123456789abcdef"
REPO = Path(__file__).resolve().parents[1]
WINDOWS = os.name == "nt"


class InAFolder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="raccontami-readers-")
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "data"
        self.said = []
        self.readers = self.open()

    def open(self, **env) -> r.Readers:
        return r.Readers(self.data, "the-server-token", env=env, log=self.said.append)

    def who(self, token: str, readers=None):
        found = (readers or self.readers).who(f"Bearer {token}".encode())
        return found and found.id

    def refused(self, status: int, what, *given):
        with self.assertRaises(r.ReaderError) as e:
            what(*given)
        self.assertEqual(status, e.exception.status)


class TokensTest(InAFolder):
    def test_the_server_token_is_the_primary_reader(self):
        self.assertEqual("primary", self.who("the-server-token"))

    def test_a_new_reader_has_a_token_of_their_own(self):
        self.assertEqual("anna", self.who(self.readers.add("Anna").token))

    def test_a_wrong_token_is_nobody(self):
        self.readers.add("Anna")
        self.assertIsNone(self.who("wrong"))

    def test_an_odd_header_is_nobody(self):
        self.assertIsNone(self.readers.who(b"\xff\xfe"))

    def test_every_token_is_compared_also_after_one_that_fits(self):
        for name in ("Anna", "Bruno", "Carla"):
            self.readers.add(name)
        with mock.patch.object(r.secrets, "compare_digest", return_value=True) as compared:
            self.readers.who(b"Bearer the-server-token")
        self.assertEqual(4, compared.call_count)

    def test_a_token_that_is_taken_is_drawn_again(self):
        anna = self.readers.add("Anna")
        with mock.patch.object(r.secrets, "token_urlsafe", side_effect=[anna.token, "the-server-token", "x" * 32]):
            self.assertEqual("x" * 32, self.readers.add("Bruno").token)

    def test_a_rotated_token_works_and_the_old_one_does_not(self):
        old = self.readers.add("Anna").token
        new = self.readers.rotate("anna").token
        self.assertEqual((None, "anna"), (self.who(old), self.who(new)))

    def test_a_removed_reader_is_nobody(self):
        token = self.readers.add("Anna").token
        self.readers.remove("anna")
        self.assertIsNone(self.who(token))

    def test_a_change_from_the_command_line_holds_for_a_running_server(self):
        running = self.open()
        running.all()
        token = self.readers.add("Anna").token
        self.assertEqual("anna", self.who(token, running))

    def test_two_changes_in_the_same_instant_are_both_seen(self):
        self.readers.add("Anna")
        first = self.readers.rotate("anna").token
        real, frozen = Path.stat, self.readers.file.stat()  # a drive whose clock is coarse
        with mock.patch.object(Path, "stat", autospec=True, side_effect=lambda p, **k: frozen if p == self.readers.file else real(p, **k)):
            second = self.readers.rotate("anna").token
            self.assertEqual((None, "anna"), (self.who(first), self.who(second)))


    def test_two_changes_in_the_same_instant_are_both_seen_by_a_running_server(self):
        self.readers.add("Anna")
        running, real, frozen = self.open(), Path.stat, self.readers.file.stat()
        with mock.patch.object(Path, "stat", autospec=True, side_effect=lambda p, **k: frozen if p == self.readers.file else real(p, **k)):
            first = self.readers.rotate("anna").token
            seen = [self.who(first, running)]
            second = self.readers.rotate("anna").token
            seen += [self.who(first, running), self.who(second, running)]
        self.assertEqual(["anna", None, "anna"], seen)


class PrimaryTest(InAFolder):
    def test_their_files_are_where_they_always_were(self):
        me = self.readers.get("primary")
        self.assertEqual([self.data / n for n in ("library", "positions.json", "notes", "groups.json")],
                         [me.library.root, me.positions.file, me.notes.folder, me.groups.file])

    def test_a_server_with_one_reader_writes_no_users_file(self):
        self.readers.all()
        self.assertFalse((self.data / "users.json").exists())

    def test_they_have_no_name_until_they_give_one(self):
        self.assertEqual("", self.readers.get("primary").name)

    def test_they_can_give_a_name_and_take_it_back(self):
        names = [self.readers.rename("primary", n).name for n in ("Ale", "")]
        self.assertEqual(["Ale", ""], names)

    def test_they_cannot_be_removed(self):
        self.refused(400, self.readers.remove, "primary")

    def test_their_token_is_not_changed_here(self):
        self.refused(400, self.readers.rotate, "primary")

    def test_the_token_is_the_one_in_token_txt(self):
        self.data.mkdir()
        (self.data / "token.txt").write_text("kept-from-before\n", encoding="utf-8")
        self.assertEqual("kept-from-before", r.primary_token({}, self.data))

    def test_the_token_of_the_settings_wins_and_writes_nothing(self):
        token = r.primary_token({"RACCONTAMI_TOKEN": "given"}, self.data)
        self.assertEqual(("given", False), (token, (self.data / "token.txt").exists()))

    def test_a_first_start_makes_the_token_and_keeps_it(self):
        self.assertEqual(r.primary_token({}, self.data), r.primary_token({}, self.data))

    def test_an_empty_token_file_is_refused(self):
        self.data.mkdir()
        (self.data / "token.txt").write_text(" \n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "token.txt is empty"):
            r.primary_token({}, self.data)

    def test_a_token_no_app_can_send_is_refused(self):
        with self.assertRaisesRegex(ValueError, "RACCONTAMI_TOKEN"):
            r.primary_token({"RACCONTAMI_TOKEN": "caffè"}, self.data)

    def test_a_token_file_in_another_encoding_is_refused_in_words(self):
        self.data.mkdir()
        (self.data / "token.txt").write_text("the-token", encoding="utf-16")  # what ">" of Windows PowerShell writes
        with self.assertRaisesRegex(ValueError, "plain letters"):
            r.primary_token({}, self.data)

    def test_a_token_of_spaces_in_the_settings_is_none(self):
        self.assertEqual(32, len(r.primary_token({"RACCONTAMI_TOKEN": "  "}, self.data)))


@unittest.skipIf(WINDOWS, "Windows has no such rights: the folder's own apply")
class RightsTest(InAFolder):
    def mode(self, name: str) -> int:
        return stat.S_IMODE((self.data / name).stat().st_mode)

    def test_only_the_owner_reads_the_tokens(self):
        r.primary_token({}, self.data)
        self.readers.add("Anna")
        self.assertEqual([0o600, 0o600], [self.mode("token.txt"), self.mode("users.json")])

    def test_a_file_others_could_read_is_closed_at_the_next_change(self):
        self.readers.add("Anna")
        (self.data / "users.json").chmod(0o644)
        self.readers.rotate("anna")
        self.assertEqual(0o600, self.mode("users.json"))

    def test_a_symlink_at_the_lock_file_is_refused(self):
        self.data.mkdir(exist_ok=True)
        outside = self.data.parent / "outside-target"
        (self.data / r.LOCK).symlink_to(outside)
        self.refused(503, self.readers.add, "Anna")
        self.assertFalse(outside.exists())


class NamesTest(InAFolder):
    def test_the_id_is_a_plain_folder_name(self):
        given = ["Zoë B.", "../../etc", "CON", "primary", "李", "a" * 80]
        self.assertEqual(["zoe-b", "etc", "con-2", "primary-2", "reader", "a" * 32], [self.readers.add(n).id for n in given])

    def test_names_that_give_the_same_id_get_different_ones(self):
        self.assertEqual(["anna", "anna-2"], [self.readers.add(n).id for n in ("Anna", "Anna!")])

    def test_a_name_is_one_short_line(self):
        self.assertEqual("Anna B. " + "x" * 52, self.readers.add("  Anna\n\tB.\x00\u202e " + "x" * 80).name)

    def test_a_name_is_needed(self):
        for name in ("", "  ", "\x00"):
            self.refused(400, self.readers.add, name)

    def test_a_name_must_be_a_text(self):
        for name in (None, 5, ["Anna"]):
            self.refused(400, self.readers.add, name)

    def test_two_readers_cannot_have_one_name(self):
        self.readers.add("Anna")
        self.refused(409, self.readers.add, "ANNA")

    def test_a_name_typed_with_other_characters_is_the_same_name(self):
        self.readers.add(unicodedata.normalize("NFC", "Zoë"))
        self.refused(409, self.readers.add, unicodedata.normalize("NFD", "Zoë"))

    def test_a_name_typed_with_other_characters_is_found(self):
        self.readers.add(unicodedata.normalize("NFC", "Zoë"))
        self.assertEqual("zoe", self.readers.find(unicodedata.normalize("NFD", "zoë")).id)

    def bob_who_was_anna(self):
        self.readers.add("Anna")
        self.readers.rename("anna", "Bob")
        self.readers.add("Anna")

    def test_an_id_that_is_now_another_readers_name_is_refused(self):
        self.bob_who_was_anna()
        self.refused(409, self.readers.find, "anna")

    def test_both_readers_are_still_found_by_what_is_only_theirs(self):
        self.bob_who_was_anna()
        self.assertEqual(["anna", "anna-2"], [self.readers.find(who).id for who in ("Bob", "anna-2")])

    def test_hand_edited_duplicate_names_are_refused_without_crashing(self):
        self.readers.add("Anna")
        data = read_json(self.readers.file)
        data["readers"].append({"id": "anna-2", "name": "Anna", "token": "t" * 32, "createdAt": 2})
        write_json(self.readers.file, data)
        self.refused(409, self.readers.find, "Anna")

    def test_a_reader_can_be_renamed_to_their_own_name_written_otherwise(self):
        self.readers.add("Anna")
        self.assertEqual("ANNA", self.readers.rename("anna", "ANNA").name)

    def test_there_is_a_limit(self):
        with mock.patch.object(r, "MAX_READERS", 1):
            self.readers.add("Anna")
            self.refused(409, self.readers.add, "Bruno")


class FoldersTest(InAFolder):
    def test_each_reader_has_files_of_their_own(self):
        anna = self.readers.add("Anna")
        home = self.data / "users" / "anna"
        self.assertEqual([home / n for n in ("library", "positions.json", "notes", "groups.json")],
                         [anna.library.root, anna.positions.file, anna.notes.folder, anna.groups.file])

    def test_the_folder_is_made_when_it_is_first_needed(self):
        anna = self.readers.add("Anna")
        before = (self.data / "users").exists()
        anna.positions.put(BOOK, 5, 1000, "phone")
        self.assertEqual((False, True), (before, (self.data / "users" / "anna" / "positions.json").exists()))

    def test_the_stores_are_the_same_at_every_request(self):
        self.readers.add("Anna")
        self.assertIs(self.readers.get("anna").library, self.readers.get("anna").library)

    def test_a_server_without_a_library_has_none_for_anybody(self):
        self.readers.add("Anna")
        self.assertIsNone(self.open(RACCONTAMI_LIBRARY="0").get("anna").library)

    def test_an_id_that_is_a_path_is_refused(self):
        for bad in ("..", "../x", "a/b", "a\\b", "C:", "", ".", "anna\n", "Anna", "con", "primary", "a" * 41):
            self.refused(404, self.readers.folder, bad)

    def test_removing_keeps_the_data(self):
        self.readers.add("Anna").positions.put(BOOK, 5, 1000, "phone")
        gone = self.readers.remove("anna")
        self.assertEqual((False, True), (gone, (self.data / "users" / "anna" / "positions.json").exists()))

    def test_removing_with_the_data_deletes_only_theirs(self):
        for name in ("Anna", "Bruno"):
            self.readers.add(name).positions.put(BOOK, 5, 1000, "phone")
        self.assertTrue(self.readers.remove("anna", delete_data=True))
        self.assertEqual(["bruno"], [f.name for f in (self.data / "users").iterdir()])

    def test_a_request_on_its_way_does_not_bring_a_removed_readers_folder_back(self):
        anna = self.readers.add("Anna")
        self.readers.remove("anna", delete_data=True)
        self.refused(401, lambda: anna.positions)
        self.assertFalse((self.data / "users" / "anna").exists())

    def test_a_removed_reader_does_not_get_the_files_of_the_next_one_with_their_id(self):
        with mock.patch.object(r.time, "time", side_effect=[1.0, 2.0]):
            old = self.readers.add("Anna")
            self.readers.remove("anna", delete_data=True)
            self.readers.add("Anna")
        self.refused(401, lambda: old.positions)

    def test_nobody_waits_while_the_files_are_deleted(self):
        self.readers.add("Anna").positions.put(BOOK, 5, 1000, "phone")
        answered = []

        def slow(folder, **_):  # another thread asks meanwhile, as another reader's request does
            t = threading.Thread(target=lambda: answered.append((self.who("the-server-token"), self.readers.add("Bruno").id)))
            t.start()
            t.join(5)

        with mock.patch.object(shutil, "rmtree", side_effect=slow):
            self.readers.remove("anna", delete_data=True)
        self.assertEqual([("primary", "bruno")], answered)

    def test_a_new_reader_does_not_get_the_folder_of_a_removed_one(self):
        self.readers.add("Anna").positions.put(BOOK, 5, 1000, "phone")
        self.readers.remove("anna")
        self.assertEqual("anna-2", self.readers.add("Anna").id)

    def test_a_new_reader_with_the_id_of_a_removed_one_is_somebody_else(self):
        with mock.patch.object(r.time, "time", side_effect=[1.0, 2.0]):
            old = self.readers.add("Anna")
            self.readers.remove("anna", delete_data=True)
            new = self.readers.add("Anna")
        self.assertEqual((old.id, False), (new.id, old.mark == new.mark))


class FileTest(InAFolder):
    GOOD = "g" * 32

    def ids(self, *entries):
        self.data.mkdir(exist_ok=True)
        write_json(self.data / "users.json", {"primaryName": "", "readers": list(entries)})
        return [x.id for x in self.open().all()][1:]

    def entry(self, **change):
        return {"id": "anna", "name": "Anna", "token": self.GOOD, "createdAt": 1, **change}

    def test_what_was_written_is_read_again(self):
        token = self.readers.add("Anna").token
        self.assertEqual("anna", self.who(token, self.open()))

    def test_a_reader_with_a_path_for_an_id_is_left_out(self):
        self.assertEqual([], self.ids(self.entry(id="../../x"), self.entry(id="primary"), self.entry(id=5)))

    def test_a_reader_with_the_server_token_is_left_out(self):
        self.data.mkdir()
        write_json(self.data / "users.json", {"readers": [self.entry(token="t" * 32)]})
        self.assertEqual(1, len(r.Readers(self.data, "t" * 32, env={}).all()))

    def test_of_two_readers_with_one_token_the_first_counts(self):
        self.assertEqual(["anna"], self.ids(self.entry(), self.entry(id="bruno", name="Bruno")))

    def test_an_empty_or_short_token_lets_nobody_in(self):
        self.assertEqual([], self.ids(self.entry(token=""), self.entry(token="abc"), self.entry(token=None)))

    def damage(self):
        self.readers.add("Anna")
        (self.data / "users.json").write_text('{"readers": [', encoding="utf-8")

    def test_a_damaged_file_does_not_lock_out_who_is_known(self):
        self.damage()
        self.assertEqual(["primary", "anna"], [x.id for x in self.readers.all()])

    def test_a_damaged_file_is_never_written_over(self):
        self.damage()
        self.refused(409, self.readers.add, "Bruno")
        self.refused(409, self.readers.remove, "anna")
        self.assertEqual('{"readers": [', (self.data / "users.json").read_text(encoding="utf-8"))

    def test_a_damaged_file_leaves_the_primary_reader_in(self):
        self.damage()
        self.assertEqual("primary", self.who("the-server-token", self.open()))


    def unreadable(self, times: int):
        """users.json open in another program, as Windows has it, at the next [times] looks."""
        real, left = Path.read_text, [times]

        def read(path, *args, **more):
            if path == self.readers.file and left[0]:
                left[0] -= 1
                raise PermissionError(13, "in use")
            return real(path, *args, **more)

        return mock.patch.object(Path, "read_text", autospec=True, side_effect=read)

    def test_a_file_in_use_locks_nobody_out(self):
        token = self.readers.add("Anna").token
        with self.unreadable(1):
            self.assertEqual("anna", self.who(token))

    def test_a_file_in_use_is_read_at_the_next_look(self):
        running = self.open()
        token = self.readers.add("Anna").token
        with self.unreadable(1):
            self.assertEqual([None, "anna"], [self.who(token, running), self.who(token, running)])

    def test_a_change_waits_for_a_file_in_use(self):
        self.readers.add("Anna")
        fresh = self.open()
        with self.unreadable(3):
            fresh.add("Bruno")
        self.assertEqual(["primary", "anna", "bruno"], [x.id for x in self.readers.all()])

    def test_a_file_that_stays_in_use_is_not_written_over(self):
        self.readers.add("Anna")
        before = self.readers.file.read_bytes()
        with self.unreadable(-1), mock.patch.object(r, "PAUSE", 0):
            self.refused(503, self.open().add, "Bruno")
        self.assertEqual(before, self.readers.file.read_bytes())

    def test_a_new_token_is_given_also_when_the_file_cannot_be_read_back(self):
        old = self.readers.add("Anna").token
        real = r.write_json

        def then_in_use(*args, **more):
            real(*args, **more)
            self.enterContext(self.unreadable(-1))

        with mock.patch.object(r, "write_json", side_effect=then_in_use):
            new = self.readers.rotate("anna").token
        self.assertEqual((False, None, "anna"), (old == new, self.who(old), self.who(new)))

    def test_a_write_waits_for_who_is_reading(self):
        with mock.patch.object(r, "write_json", side_effect=[PermissionError, PermissionError, None]) as write:
            self.readers.add("Anna")
        self.assertEqual(3, write.call_count)

    def test_a_list_that_is_no_list_of_readers_is_never_written_over(self):
        self.readers.add("Anna")
        self.readers.file.write_text("[]", encoding="utf-8")
        self.refused(409, self.readers.add, "Bruno")

    def test_looking_makes_no_file(self):
        self.readers.all()
        self.assertFalse(self.data.exists())

    def test_a_file_that_stays_unreadable_is_logged_once_until_it_is_read_again(self):
        said = []
        readers = self.open()
        readers.log = said.append
        token = readers.add("Anna").token
        with self.unreadable(-1), mock.patch.object(r.time, "monotonic", side_effect=[10.0, 11.0, 13.5, 20.0]):
            for _ in range(4):
                self.who(token, readers)
        self.assertEqual(1, len(said))
        self.assertEqual("anna", self.who(token, readers))
        with self.unreadable(-1), mock.patch.object(r.time, "monotonic", side_effect=[30.0, 34.0]):
            self.who(token, readers)
            self.who(token, readers)
        self.assertEqual(2, len(said))


# another program on the same data folder. It never goes through paths.py, which would find the real home folder
_OTHER = """
import sys
from pathlib import Path
from raccontami_sync.readers import Readers

readers, does = Readers(Path(sys.argv[1]), "the-server-token", env={}), sys.argv[2]
print("ready", flush=True)
sys.stdin.readline()
if does == "add":
    for n in range(int(sys.argv[4])):
        print(readers.add(f"{sys.argv[3]} {n}").token, flush=True)
elif does == "rotate":  # the next one when it is told to
    while True:
        print(readers.rotate("anna").token, flush=True)
        if not sys.stdin.readline():
            break
elif does == "rotate-fast":
    for _ in range(int(sys.argv[3])):
        readers.rotate("anna")
elif does == "look":  # as a busy server does, until its input ends
    import threading
    threading.Thread(target=lambda: (sys.stdin.read(), setattr(readers, "over", True)), daemon=True).start()
    fewest = 99
    while not hasattr(readers, "over"):
        fewest = min(fewest, len(readers.all()))
    print(fewest, flush=True)
"""


class SeveralProgramsTest(InAFolder):
    """The server and the command line change the same file: real programs, at the same time."""

    def start(self, *what) -> subprocess.Popen:
        p = subprocess.Popen([sys.executable, "-c", _OTHER, str(self.data), *map(str, what)], cwd=REPO, text=True, encoding="utf-8",
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.addCleanup(p.communicate)
        self.addCleanup(p.kill)
        self.assertEqual("ready\n", p.stdout.readline())
        return p

    def go(self, p: subprocess.Popen) -> None:
        p.stdin.write("\n")
        p.stdin.flush()

    def ended(self, p: subprocess.Popen) -> str:
        out, err = p.communicate(timeout=50)
        self.assertEqual((0, ""), (p.returncode, err))
        return out

    def test_no_reader_is_lost_when_several_add_at_once(self):
        adding = [self.start("add", name, 12) for name in ("Anna", "Bruno", "Carla", "Dario", "Elena")]
        for p in adding:
            self.go(p)
        given = {token for p in adding for token in self.ended(p).split()}
        self.assertEqual((60, given), (len(given), {x.token for x in self.readers.all()[1:]}))

    def test_an_old_token_never_works_after_a_new_one_was_given(self):
        old = self.readers.add("Anna").token
        watching = [self.start("look") for _ in range(2)]
        rotating = self.start("rotate")
        for p in (*watching, rotating):
            self.go(p)
        wrong = []
        for n in range(120):
            new = rotating.stdout.readline().strip()
            seen = (self.who(old), self.who(new))
            if seen != (None, "anna"):
                wrong.append((n, seen))
            old = new
            self.go(rotating)
        self.assertEqual([], wrong)
        self.assertEqual(["2", "2"], [self.ended(p).strip() for p in watching])

    def test_nobody_disappears_while_the_file_is_written(self):
        self.readers.add("Anna")
        rotating = self.start("rotate-fast", 200)
        self.go(rotating)
        fewest = 99
        while rotating.poll() is None:
            fewest = min(fewest, len(self.readers.all()))
        self.ended(rotating)
        self.assertEqual(2, fewest)

    def test_a_change_waits_for_the_one_another_program_is_making(self):
        self.data.mkdir()
        adding = self.start("add", "Anna", 1)
        with r._one_program(self.data):
            self.go(adding)
            with self.assertRaises(subprocess.TimeoutExpired):
                adding.wait(0.3)
        self.ended(adding)
        self.assertEqual(2, len(self.readers.all()))

    def test_a_program_that_never_lets_go_is_not_waited_for_for_ever(self):
        self.data.mkdir()
        with r._one_program(self.data), mock.patch.object(r, "LOCK_TRIES", 2):
            self.refused(503, self.readers.add, "Anna")

    def test_who_answers_while_another_program_holds_the_lock(self):
        token = self.readers.add("Anna").token
        failed = []
        with r._one_program(self.data), mock.patch.object(r, "LOCK_TRIES", 40):
            writer = threading.Thread(target=lambda: failed.append(self._try_add()))
            writer.start()
            time.sleep(0.1)
            started = time.monotonic()
            who = self.who(token)
            elapsed = time.monotonic() - started
        writer.join(5)
        self.assertEqual(("anna", True, [None]), (who, elapsed < 0.5, failed))

    def _try_add(self) -> None:
        self.readers.add("Bruno")


class SendersTest(InAFolder):
    def test_a_job_from_before_is_the_primary_readers(self):
        self.assertEqual(["primary"], r.senders(self.data))

    def test_who_sent_a_job_is_read_again(self):
        self.data.mkdir()
        r.write_senders(self.data, ["primary", "anna@1"])
        self.assertEqual(["primary", "anna@1"], r.senders(self.data))


class GateTest(unittest.IsolatedAsyncioTestCase):
    async def ask(self, header: bytes) -> int:
        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})

        sent = []

        async def send(message):
            sent.append(message)

        gate = Gate(app, token=lambda given: given in (b"Bearer a", b"Bearer b"), open_paths=(), default_limit=10, limits={})
        await gate({"type": "http", "path": "/x", "headers": [(b"authorization", header)]}, None, send)
        return sent[0]["status"]

    async def test_it_lets_in_everybody_the_readers_know(self):
        self.assertEqual([200, 200, 401], [await self.ask(h) for h in (b"Bearer a", b"Bearer b", b"Bearer c")])


class CommandLineTest(unittest.TestCase):
    """python -m raccontami_sync.readers, with the server stopped."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="raccontami-readers-")
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "data"
        env = {k: v for k, v in os.environ.items() if not k.startswith("RACCONTAMI_")}
        env.update(RACCONTAMI_HOME=tmp.name, RACCONTAMI_TLS="0", RACCONTAMI_PUBLIC_URL="http://192.168.1.20:8765")
        for patch in (mock.patch.dict(os.environ, env, clear=True), mock.patch("raccontami_sync.paths.DATA", self.data)):
            patch.start()
            self.addCleanup(patch.stop)

    def run_it(self, *argv) -> tuple[int, str]:
        said = io.StringIO()
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            code = r.main(list(argv))
        return code, said.getvalue()

    def token(self, reader_id: str) -> str:
        return next(x["token"] for x in read_json(self.data / "users.json")["readers"] if x["id"] == reader_id)

    def test_list_shows_everybody_and_no_token(self):
        self.run_it("add", "Anna")
        said = self.run_it("list")[1]
        self.assertEqual((True, True, False), ("primary" in said, "Anna" in said, self.token("anna") in said))

    def test_add_shows_how_to_connect(self):
        said = self.run_it("add", "Anna")[1]
        self.assertIn(f"luccica://pair?v=1&a=http://192.168.1.20:8765&t={self.token('anna')}\n", said)

    def test_pair_without_a_name_is_for_the_first_reader(self):
        said = self.run_it("pair")[1]
        self.assertIn((self.data / "token.txt").read_text(encoding="utf-8"), said)

    def test_a_reader_called_primary_does_not_hide_the_first_one(self):
        self.run_it("add", "Primary")
        self.assertIn((self.data / "token.txt").read_text(encoding="utf-8"), self.run_it("pair")[1])

    def test_an_unclear_reader_is_not_removed(self):
        for argv in (("add", "Anna"), ("rename", "anna", "Bob"), ("add", "Anna")):
            self.run_it(*argv)
        code, said = self.run_it("remove", "anna")
        self.assertEqual((1, True, 2), (code, "anna-2" in said, len(read_json(self.data / "users.json")["readers"])))

    def test_an_empty_token_file_is_told_in_a_sentence(self):
        self.data.mkdir()
        (self.data / "token.txt").write_text("", encoding="utf-8")
        code, said = self.run_it("list")
        self.assertEqual((1, 1), (code, said.count("\n")))

    def test_a_reader_is_found_by_name_or_id(self):
        self.run_it("add", "Anna B.")
        self.assertEqual([0, 0, 0], [self.run_it("pair", who)[0] for who in ("anna-b", "Anna B.", "anna b.")])

    def test_rename_keeps_the_id(self):
        self.run_it("add", "Anna")
        self.run_it("rename", "Anna", "Anna Maria")
        self.assertEqual([("anna", "Anna Maria")], [(x["id"], x["name"]) for x in read_json(self.data / "users.json")["readers"]])

    def test_rotate_changes_the_token(self):
        self.run_it("add", "Anna")
        old = self.token("anna")
        said = self.run_it("rotate", "Anna")[1]
        self.assertEqual((False, True), (old == self.token("anna"), self.token("anna") in said))

    def test_remove_says_where_the_data_stays(self):
        self.run_it("add", "Anna")
        (self.data / "users" / "anna").mkdir(parents=True)
        self.assertIn(str(self.data / "users" / "anna"), self.run_it("remove", "Anna")[1])

    def test_remove_with_the_data_deletes_it(self):
        self.run_it("add", "Anna")
        (self.data / "users" / "anna").mkdir(parents=True)
        self.run_it("remove", "Anna", "--delete-data")
        self.assertFalse((self.data / "users" / "anna").exists())

    def test_what_cannot_be_done_ends_with_an_error_and_a_sentence(self):
        self.assertEqual((1, "There is no reader 'Nobody'. The command list shows them.\n"), self.run_it("pair", "Nobody"))

    def test_the_first_reader_cannot_be_removed(self):
        self.assertEqual(1, self.run_it("remove", "primary")[0])


# two readers and the first one, through the app's own routes
_ROUTES = """
import hashlib, json
from unittest import mock
from starlette.testclient import TestClient
import raccontami_sync.app as server

BOOK = "0123456789abcdef"


def client(token):
    return TestClient(server.app, raise_server_exceptions=False, headers={"Authorization": f"Bearer {token}"})


out = {}
me = client("test")
out["health_before"] = me.get("/v1/health").json()
made = [me.post("/v1/readers", json={"name": n}) for n in ("Anna", "Bruno")]
out["made"] = [m.json() for m in made]
anna, bruno = (client(m.json()["pairing"]["token"]) for m in made)
everybody = {"me": me, "anna": anna, "bruno": bruno}
out["health"] = {n: c.get("/v1/health").json() for n, c in everybody.items()}
out["stranger"] = [client(t).get("/v1/health").status_code for t in ("wrong", "")]

# what is each reader's own
for token, c in zip((10, 20), (me, anna)):
    c.put(f"/v1/positions/{BOOK}", json={"token": token, "at": 1000, "device": "phone"})
out["positions"] = {n: [c.get(f"/v1/positions/{BOOK}").json().get("token"), list(c.get("/v1/positions").json()["books"])] for n, c in everybody.items()}
note = {"id": "n1", "start": 0, "end": 1, "quote": "q", "text": "t", "color": 0, "createdAt": 1, "updatedAt": 1}
out["put_notes"] = anna.put(f"/v1/notes/{BOOK}", json={"title": "Anna's", "notes": [], "deleted": [{"id": "n1", "at": 5}]}).status_code
out["notes"] = {n: [len(c.get("/v1/notes").json()["books"]), c.get(f"/v1/notes/{BOOK}").status_code] for n, c in everybody.items()}
out["delete_notes"] = [bruno.delete(f"/v1/notes/{BOOK}").status_code, anna.get(f"/v1/notes/{BOOK}").status_code]
anna.put("/v1/groups", json={"groups": [], "deleted": [{"id": "g1", "at": 5}]})
out["groups"] = {n: len(c.get("/v1/groups").json()["deleted"]) for n, c in everybody.items()}

# the library: a story of Anna's
audio = b"sound " * 50
sha = hashlib.sha256(audio).hexdigest()


def sync(c, content, name="a.mp3"):
    return c.post("/v1/jobs", files={"audio": (name, content)}, data={"meta": json.dumps({"lang": "en", "tokens": ["one", "two"], "title": "T"})}).json()


# the jobs: Anna and Bruno send the same book, the first reader another one
shared, again, mine = sync(anna, audio), sync(bruno, audio), sync(me, b"other " * 50)
out["same_job"] = shared["id"] == again["id"]
out["jobs"] = {n: sorted(j["id"] for j in c.get("/v1/jobs").json()) == sorted(want) for n, c, want in
               (("me", me, [shared["id"], mine["id"]]), ("anna", anna, [shared["id"]]), ("bruno", bruno, [shared["id"]]))}
other = f"/v1/jobs/{mine['id']}"
text = {"lang": "en", "tokens": ["one"]}
out["others_job"] = [anna.get(other).status_code, anna.get(other + "/result").status_code, anna.get(other + "/audio").status_code,
                     anna.delete(other).status_code, anna.post(other + "/retext", json=text).status_code]
out["my_job_still"] = me.get(other).status_code
job = server.jobs[shared["id"]]
job.state = "done"
job.save()
out["take_audio"] = [bruno.post(f"/v1/library/s1/files/{sha}", json={"job": mine["id"]}).status_code,
                     bruno.post(f"/v1/library/abcdef0123456789/files/{sha}", json={"job": shared["id"]}).status_code]
out["library_files"] = {n: any(f.is_file() for f in (server.DATA / where).rglob("*")) for n, where in
                        (("me", "library/stories"), ("anna", "users/anna/library/stories"), ("bruno", "users/bruno/library/stories"))}
out["books"] = {n: len(c.get("/v1/books").json()["books"]) for n, c in everybody.items()}

# deleting what two have sent
gone = f"/v1/jobs/{shared['id']}"
out["everyone_is_admin"] = anna.delete(gone + "?everyone=1").status_code
out["first_delete"] = [anna.delete(gone).status_code, anna.get(gone).status_code, bruno.get(gone).status_code]
out["restart"] = server.JobState(shared["id"]).senders == job.senders
out["last_delete"] = [bruno.delete(gone).status_code, me.get(gone).status_code, job.dir.exists()]
shared = sync(anna, audio)
out["page_delete"] = [me.delete(f"/v1/jobs/{shared['id']}").status_code, anna.get(f"/v1/jobs/{shared['id']}").status_code,
                      me.delete(f"/v1/jobs/{shared['id']}?everyone=1").status_code, anna.get(f"/v1/jobs/{shared['id']}").status_code]
out["one_reader_writes_nothing"] = not (server.JOBS / mine["id"] / "readers.json").exists()

# what only the first reader may do
ADMIN = [("GET", "/v1/readers"), ("POST", "/v1/readers"), ("PUT", "/v1/readers/bruno"), ("POST", "/v1/readers/bruno/rotate"),
         ("DELETE", "/v1/readers/bruno"), ("POST", "/v1/gpu-share"), ("POST", "/v1/languages/de/add"), ("POST", "/v1/languages/en/remove"),
         ("POST", f"/v1/jobs/{mine['id']}/power-off"), ("POST", "/v1/power-off/cancel"), ("POST", "/v1/hold"), ("POST", "/v1/continue"), ("POST", "/v1/server/stop")]
body = {"name": "X", "share": 50, "on": True, "dryRun": True}
with mock.patch.object(server, "stop_server") as stop:
    out["admin"] = {f"{m} {p.replace(mine['id'], 'ID')}": anna.request(m, p, json=body).status_code for m, p in ADMIN}
    out["stopped_by_anna"] = stop.call_count
    out["others_hold"] = [anna.post(f"/v1/jobs/{mine['id']}/{do}").status_code for do in ("hold", "continue")]
    out["stop"] = [me.post("/v1/server/stop").json(), stop.call_count]
out["admin_words"] = anna.post("/v1/hold").json()["detail"]
OPEN = ["/v1/health", "/v1/jobs", "/v1/books", "/v1/voices", "/v1/languages", "/v1/positions", "/v1/notes", "/v1/groups", "/v1/library", "/v1/models"]
out["open"] = {p: anna.get(p).status_code for p in OPEN}
out["upload"] = anna.post("/v1/uploads", json={"size": 10, "name": "a.mp3"}).status_code
out["share_works_for_me"] = me.post("/v1/gpu-share", json={"share": 50}).json()

# managing them
out["renamed"] = [me.put("/v1/readers/primary", json={"name": "Ale"}).json()["name"], me.get("/v1/health").json()["reader"]]
out["bad_ids"] = [me.request(m, "/v1/readers/" + i, json={"name": "X"}).status_code for m in ("PUT", "DELETE") for i in ("..%5C..%5Cx", "%2e%2e", "nobody", "ANNA")]
out["bad_names"] = [me.post("/v1/readers", json=b).status_code for b in ({}, {"name": ""}, {"name": 5}, {"name": "anna"})]
old = out["made"][0]["pairing"]["token"]
new = me.post("/v1/readers/anna/rotate").json()["pairing"]["token"]
out["rotated"] = [client(old).get("/v1/health").status_code, client(new).get("/v1/positions").json()["books"][BOOK]["token"]]
out["primary_stays"] = [me.delete("/v1/readers/primary").status_code, me.post("/v1/readers/primary/rotate").status_code]
out["removed"] = [me.delete("/v1/readers/anna").json(), client(new).get("/v1/health").status_code, (server.DATA / "users" / "anna").exists()]
out["removed_with_data"] = [me.delete("/v1/readers/bruno?deleteData=1").json(), (server.DATA / "users" / "bruno").exists()]
out["list"] = me.get("/v1/readers").json()
log = server.LOG.read_text(encoding="utf-8")
out["token_in_log"] = [t in log for t in (old, new)]
out["primary_files"] = sorted(f.name for f in server.DATA.iterdir())
print("RESULT " + json.dumps(out))
"""


@unittest.skipIf(MISSING, f"the app needs the server's Python environment (missing: {', '.join(MISSING)})")
class RoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = run_in_a_home(_ROUTES)

    def test_a_server_with_one_reader_names_nobody(self):
        self.assertNotIn("reader", self.out["health_before"])

    def test_health_names_the_reader_as_a_text(self):
        self.assertEqual({"me": None, "anna": "Anna", "bruno": "Bruno"}, {n: h.get("reader") for n, h in self.out["health"].items()})

    def test_the_first_reader_is_named_once_they_have_a_name(self):
        self.assertEqual(["Ale", "Ale"], self.out["renamed"])

    def test_the_server_says_it_can_have_several_readers(self):
        self.assertIn("multiUser", self.out["health_before"]["capabilities"])

    def test_a_stranger_gets_nothing(self):
        self.assertEqual([401, 401], self.out["stranger"])

    def test_positions_are_each_readers_own(self):
        self.assertEqual({"me": [10, [BOOK]], "anna": [20, [BOOK]], "bruno": [None, []]}, self.out["positions"])

    def test_notes_are_each_readers_own(self):
        self.assertEqual({"me": [0, 404], "anna": [1, 200], "bruno": [0, 404]}, self.out["notes"])

    def test_nobody_deletes_the_notes_of_another(self):
        self.assertEqual([404, 200], self.out["delete_notes"])

    def test_groups_are_each_readers_own(self):
        self.assertEqual({"me": 0, "anna": 1, "bruno": 0}, self.out["groups"])

    def test_the_same_book_from_two_readers_is_one_job(self):
        self.assertTrue(self.out["same_job"])

    def test_each_reader_sees_the_jobs_they_sent_and_the_first_one_all(self):
        self.assertEqual({"me": True, "anna": True, "bruno": True}, self.out["jobs"])

    def test_the_job_of_another_is_not_there(self):
        self.assertEqual([[404] * 5, 200], [self.out["others_job"], self.out["my_job_still"]])

    def test_the_audio_of_another_cannot_be_taken_into_the_library(self):
        self.assertEqual([404, 200], self.out["take_audio"])

    def test_the_library_files_are_in_each_readers_folder(self):
        self.assertEqual({"me": False, "anna": False, "bruno": True}, self.out["library_files"])

    def test_the_books_are_the_readers_own_and_all_jobs_for_the_first(self):
        self.assertEqual({"me": 1, "anna": 1, "bruno": 1}, self.out["books"])

    def test_a_job_two_have_sent_stays_for_the_other(self):
        self.assertEqual([200, 404, 200], self.out["first_delete"])

    def test_who_still_has_a_job_is_known_after_a_restart(self):
        self.assertTrue(self.out["restart"])

    def test_the_last_one_who_has_a_job_deletes_it(self):
        self.assertEqual([200, 404, False], self.out["last_delete"])

    def test_the_first_reader_deletes_for_everyone_only_when_they_say_so(self):
        self.assertEqual([200, 200, 200, 404], self.out["page_delete"])

    def test_nobody_else_deletes_for_everyone(self):
        self.assertEqual(403, self.out["everyone_is_admin"])

    def test_the_first_readers_jobs_look_as_before(self):
        self.assertTrue(self.out["one_reader_writes_nothing"])

    def test_only_the_first_reader_manages_the_server(self):
        self.assertEqual({}, {route: status for route, status in self.out["admin"].items() if status != 403})

    def test_a_job_of_the_first_reader_is_not_there_to_hold(self):
        self.assertEqual([404, 404], self.out["others_hold"])

    def test_a_refused_stop_stops_nothing(self):
        self.assertEqual(0, self.out["stopped_by_anna"])

    def test_the_first_reader_can_stop_the_server(self):
        self.assertEqual([{"stopping": True}, 1], self.out["stop"])

    def test_the_refusal_does_not_read_as_an_unreachable_server(self):
        from test_unfinished import APP_UNREACHABLE_MARKS

        self.assertEqual([], [m for m in APP_UNREACHABLE_MARKS if m in self.out["admin_words"].lower()])

    def test_everything_a_phone_needs_works_for_every_reader(self):
        self.assertEqual({200}, {*self.out["open"].values(), self.out["upload"]})

    def test_the_first_reader_still_sets_the_share(self):
        self.assertEqual({"share": 50}, self.out["share_works_for_me"])

    def test_an_id_that_is_no_reader_is_not_found(self):
        self.assertEqual({404}, set(self.out["bad_ids"]) - {405})

    def test_a_name_that_does_not_fit_is_refused(self):
        self.assertEqual([400, 400, 400, 409], self.out["bad_names"])

    def test_a_new_token_has_the_same_books(self):
        self.assertEqual([401, 20], self.out["rotated"])

    def test_the_first_reader_can_be_neither_removed_nor_rotated(self):
        self.assertEqual([400, 400], self.out["primary_stays"])

    def test_a_removed_reader_is_out_and_their_data_stays(self):
        self.assertEqual([{"removed": "anna", "dataDeleted": False}, 401, True], self.out["removed"])

    def test_their_data_is_deleted_when_asked(self):
        self.assertEqual([{"removed": "bruno", "dataDeleted": True}, False], self.out["removed_with_data"])

    def test_the_list_has_the_first_reader_at_the_end(self):
        self.assertEqual([("primary", True)], [(x["id"], x["isPrimary"]) for x in self.out["list"]["readers"]])

    def test_a_new_reader_comes_with_what_their_phone_needs(self):
        anna = self.out["made"][0]
        self.assertEqual(("anna", "Anna", False, {"stories": 0, "bytes": 0}), tuple(anna[k] for k in ("id", "name", "isPrimary", "library")))
        self.assertTrue(anna["pairing"]["text"].endswith("&t=" + anna["pairing"]["token"]))

    def test_no_token_is_written_to_the_log(self):
        self.assertEqual([False, False], self.out["token_in_log"])

    def test_the_first_readers_files_are_where_they_were(self):
        self.assertLessEqual({"library", "positions.json", "jobs", "users.json"}, set(self.out["primary_files"]))


if __name__ == "__main__":
    unittest.main()
