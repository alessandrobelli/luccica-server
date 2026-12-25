"""Run from the repository root with:  python -m unittest discover tests"""

import errno
import hashlib
import io
import json
import os
import struct
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest import mock

from raccontami_sync import library
from raccontami_sync.library import Library, LibraryError

STORY = "3fa94c0b12de"
NOW = 1_000_000
WEEK = 7 * 24 * 3600
# a Windows line ending and bytes that are not UTF-8: any change on the way would show
TEXT, SYNC, AUDIO = b"Una riga\r\nun'altra \xff\xfe", b'{"units": []}', b"\x00sound\r\n\x1a" * 50


def sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def entry(content: bytes, **more) -> dict:
    return {"sha256": sha(content), "bytes": len(content), **more}


def manifest(at: int = 1000, audio: bytes = AUDIO, **more) -> dict:
    return {"id": STORY, "updatedAt": at, "device": "phone", "deviceName": "Phone", "title": "Un libro", "lang": "it", "kind": "audiobook",
            "files": {"text": entry(TEXT), "sync": entry(SYNC), "audio": entry(audio, name="audio.mp3")}, **more}


class LibraryCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "library"
        self.now = NOW
        self.library = self.open()

    def open(self) -> Library:
        return Library(self.root, clock=lambda: self.now)

    def source(self, content: bytes) -> Path:
        path = Path(self.tmp.name) / f"source-{sha(content)[:8]}"
        path.write_bytes(content)
        return path

    def give(self, *contents: bytes):
        for content in contents:
            self.library.attach(STORY, sha(content), self.source(content))

    def add(self, at: int = 1000, **more) -> dict:
        self.give(TEXT, SYNC, AUDIO)
        return self.library.put(STORY, manifest(at, **more))

    def stored(self, content: bytes) -> Path:
        return self.root / "stories" / STORY / "files" / sha(content)

    def damage(self, content: bytes, to: bytes = b""):
        """What a power cut does to the stored file: its bytes are wrong, whatever else was linked to it is not touched."""
        path = self.stored(content)
        path.unlink()
        path.write_bytes(to)

    def refused(self, call, *args) -> LibraryError:
        with self.assertRaises(LibraryError) as e:
            call(*args)
        return e.exception


class FilesTest(LibraryCase):
    def test_a_file_comes_back_byte_for_byte(self):
        self.give(TEXT)
        self.assertEqual(TEXT, self.library.file(STORY, sha(TEXT)).read_bytes())

    def test_bytes_with_another_hash_are_refused(self):
        self.assertEqual(422, self.refused(self.library.attach, STORY, sha(TEXT), self.source(AUDIO)).status)

    def test_bytes_with_another_hash_leave_nothing_behind(self):
        self.refused(self.library.attach, STORY, sha(TEXT), self.source(AUDIO))
        self.assertEqual([], [p for p in self.root.rglob("*") if p.is_file()])

    def test_a_file_from_the_same_drive_is_linked_not_copied(self):
        source = self.source(AUDIO)
        self.library.attach(STORY, sha(AUDIO), source)
        self.assertTrue(os.path.samefile(source, self.stored(AUDIO)))

    def test_a_file_that_cannot_be_linked_is_copied(self):
        with mock.patch("os.link", side_effect=OSError("another drive")):
            self.give(AUDIO)
        self.assertEqual(AUDIO, self.stored(AUDIO).read_bytes())

    def test_a_linked_file_stays_when_its_source_is_deleted(self):
        source = self.source(AUDIO)
        self.library.attach(STORY, sha(AUDIO), source)
        source.unlink()
        self.assertEqual(AUDIO, self.library.file(STORY, sha(AUDIO)).read_bytes())

    def test_a_file_the_library_has_needs_no_source(self):
        self.give(AUDIO)
        self.assertEqual(len(AUDIO), self.library.attach(STORY, sha(AUDIO), Path("gone"))["bytes"])

    def test_a_source_that_is_not_there_is_404(self):
        self.assertEqual(404, self.refused(self.library.attach, STORY, sha(AUDIO), Path(self.tmp.name) / "gone").status)

    def test_a_damaged_file_is_replaced_when_the_good_one_comes(self):
        self.give(AUDIO)
        self.damage(AUDIO, b"\x00" * len(AUDIO))
        self.give(AUDIO)
        self.assertEqual(AUDIO, self.stored(AUDIO).read_bytes())

    def test_a_replacement_does_not_write_through_a_link(self):
        job_audio = self.source(b"the audio of a job")
        self.stored(AUDIO).parent.mkdir(parents=True)
        os.link(job_audio, self.stored(AUDIO))  # a damaged file that is also a job's
        self.give(AUDIO)
        self.assertEqual((b"the audio of a job", AUDIO), (job_audio.read_bytes(), self.stored(AUDIO).read_bytes()))

    def test_a_good_file_is_not_replaced(self):
        self.give(AUDIO)
        before = os.stat(self.stored(AUDIO)).st_ino
        self.give(AUDIO)
        self.assertEqual(before, os.stat(self.stored(AUDIO)).st_ino)

    def test_a_file_is_flushed_to_the_drive_before_it_has_its_name(self):
        with mock.patch("os.fsync") as fsync:
            self.give(AUDIO)
        fsync.assert_called()

    def test_a_drive_that_refuses_to_flush_does_not_fail_the_file(self):
        with mock.patch("os.fsync", side_effect=OSError(errno.EINVAL, "not supported")):
            self.give(AUDIO)
        self.assertEqual(AUDIO, self.stored(AUDIO).read_bytes())

    def test_a_file_that_cannot_be_measured_is_503(self):
        self.give(AUDIO)
        here = lambda p: p.name == sha(AUDIO)  # noqa: E731
        with mock.patch.object(Path, "is_file", autospec=True, side_effect=here), \
                mock.patch.object(Path, "stat", autospec=True, side_effect=OSError(errno.EIO, "the drive")):
            self.assertEqual(503, self.refused(self.library.attach, STORY, sha(AUDIO), Path("gone")).status)

    def test_a_full_drive_is_507(self):
        full = OSError(errno.ENOSPC, "No space left on device")
        with mock.patch("os.link", side_effect=OSError("another drive")), mock.patch("shutil.copyfile", side_effect=full):
            self.assertEqual(507, self.refused(self.library.attach, STORY, sha(AUDIO), self.source(AUDIO)).status)

    def test_an_unknown_file_is_404(self):
        self.assertEqual(404, self.refused(self.library.file, STORY, sha(AUDIO)).status)

    def test_an_id_that_is_a_path_is_404(self):
        for bad in ("../../jobs", "..", "", STORY + "\n", "C:12345678", STORY.upper()):
            with self.subTest(bad):
                self.assertEqual(404, self.refused(self.library.file, bad, sha(TEXT)).status)

    def test_a_hash_that_is_a_path_is_404(self):
        for bad in ("../story.json", "", sha(TEXT) + "\n"):
            with self.subTest(bad):
                self.assertEqual(404, self.refused(self.library.file, STORY, bad).status)


class ManifestTest(LibraryCase):
    def test_a_story_whose_files_are_there_is_kept(self):
        self.assertEqual("yours", self.add()["kept"])

    def test_a_manifest_without_its_files_says_which_are_missing(self):
        self.give(TEXT)
        self.assertEqual(["audio", "sync"], self.refused(self.library.put, STORY, manifest()).extra["missing"])

    def test_a_manifest_without_its_files_changes_nothing(self):
        self.add()
        self.refused(self.library.put, STORY, manifest(2000, audio=b"other"))
        self.assertEqual(1000, self.library.get(STORY)["updatedAt"])

    def test_a_newer_change_wins(self):
        self.add()
        self.library.put(STORY, manifest(2000, title="Nuovo"))
        self.assertEqual("Nuovo", self.library.get(STORY)["title"])

    def test_an_older_change_loses(self):
        self.add(2000, title="Nuovo")
        answer = self.library.put(STORY, manifest(1000, title="Vecchio"))
        self.assertEqual(("server", "Nuovo"), (answer["kept"], answer["story"]["title"]))

    def test_an_older_change_is_not_asked_for_its_files(self):
        self.add(2000)
        self.assertEqual("server", self.library.put(STORY, manifest(1000, audio=b"other"))["kept"])

    def test_the_same_manifest_sent_again_is_still_the_phones(self):
        self.add()
        self.assertEqual("yours", self.library.put(STORY, manifest())["kept"])

    def test_a_time_ahead_of_the_servers_clock_becomes_the_servers_time(self):
        self.assertEqual(NOW, self.add(NOW * 50)["story"]["updatedAt"])

    def test_the_same_manifest_again_with_a_file_gone_says_which(self):
        self.add()
        self.stored(AUDIO).unlink()
        self.assertEqual(["audio"], self.refused(self.library.put, STORY, manifest()).extra["missing"])

    def test_the_same_manifest_again_with_a_file_emptied_says_which(self):
        self.add()
        self.damage(AUDIO)
        self.assertEqual(["audio"], self.refused(self.library.put, STORY, manifest()).extra["missing"])

    def test_the_same_manifest_is_kept_once_the_file_is_sent_again(self):
        self.add()
        self.damage(AUDIO)
        self.give(AUDIO)
        self.assertEqual("yours", self.library.put(STORY, manifest())["kept"])

    def test_a_new_name_with_a_file_cut_short_says_which_and_is_kept_once_it_is_sent_again(self):
        self.add()
        self.damage(AUDIO, AUDIO[:10])
        renamed = manifest(2000, title="Nuovo")
        e = self.refused(self.library.put, STORY, renamed)
        self.assertEqual((409, ["audio"]), (e.status, e.extra["missing"]))
        self.give(AUDIO)
        self.assertEqual(("yours", AUDIO), (self.library.put(STORY, renamed)["kept"], self.stored(AUDIO).read_bytes()))

    def test_a_file_only_the_old_story_had_is_deleted(self):
        self.add()
        self.give(b"other")
        self.library.put(STORY, manifest(2000, audio=b"other"))
        self.assertFalse(self.stored(AUDIO).exists())

    def test_a_file_waiting_for_another_manifest_is_not_deleted(self):
        self.add()
        self.give(b"from the tablet, its manifest comes next")
        self.library.put(STORY, manifest(2000, title="Nuovo"))
        self.assertTrue(self.stored(b"from the tablet, its manifest comes next").exists())

    def test_a_file_being_downloaded_does_not_stop_a_change(self):
        self.add()
        self.give(b"other")
        with open(self.stored(AUDIO), "rb"):  # Windows does not delete an open file
            self.assertEqual("yours", self.library.put(STORY, manifest(2000, audio=b"other"))["kept"])

    def test_fields_the_server_does_not_know_are_given_back(self):
        self.assertEqual({"Cosimo": "it_m_2"}, self.add(cast={"Cosimo": "it_m_2"})["story"]["cast"])

    def test_the_text_key_is_the_key_of_the_reading_position(self):
        self.assertEqual(sha(TEXT)[:32], self.add(textKey="stale")["story"]["textKey"])

    def test_a_position_sent_back_with_a_story_is_not_kept(self):
        self.assertNotIn("position", self.add(position={"token": 5})["story"])

    def test_stories_are_still_there_after_a_restart(self):
        self.add()
        self.assertEqual("Un libro", self.open().get(STORY)["title"])

    def test_a_story_of_text_only_needs_only_its_text(self):
        self.give(TEXT)
        self.assertEqual("yours", self.library.put(STORY, manifest(kind="text", files={"text": entry(TEXT)}))["kept"])

    def test_an_unknown_story_is_404(self):
        self.assertEqual(404, self.refused(self.library.get, STORY).status)

    def test_the_sizes_add_up(self):
        self.add()
        self.assertEqual((1, len(TEXT) + len(SYNC) + len(AUDIO)), (self.library.summary()["stories"], self.library.summary()["bytes"]))

    def test_a_manifest_that_does_not_fit_is_400(self):
        files = manifest()["files"]
        bad = {
            "not an object": [],
            "another id": manifest(id="0" * 12),
            "no time": {k: v for k, v in manifest().items() if k != "updatedAt"},
            "true is not a time": manifest(True),
            "no device": manifest(device=""),
            "no title": manifest(title=None),
            "a language that is a path": manifest(lang="../it"),
            "an unknown kind": manifest(kind="film"),
            "a negative length": manifest(durationMs=-1),
            "no files": manifest(files=None),
            "no text": manifest(files={k: v for k, v in files.items() if k != "text"}),
            "no audio": manifest(files={k: v for k, v in files.items() if k != "audio"}),
            "audio in a story of text only": manifest(kind="text"),
            "an unknown file": manifest(files={**files, "pdf": entry(TEXT)}),
            "a hash that is a path": manifest(files={**files, "text": {"sha256": "../x", "bytes": 1}}),
            "an audio name that is a path": manifest(files={**files, "audio": entry(AUDIO, name="../../meta.json")}),
            "audio without a name": manifest(files={**files, "audio": entry(AUDIO)}),
            "a number JSON does not have": manifest(speed=float("nan")),
            "half an emoji": manifest(title="\ud83d"),
            "too long": manifest(note="x" * (library.MAX_MANIFEST + 1)),
        }
        for why, body in bad.items():
            with self.subTest(why):
                self.assertEqual(400, self.refused(self.library.put, STORY, body).status)

    def test_a_manifest_nested_too_deep_is_400(self):
        deep = []
        for _ in range(library.MAX_DEPTH + 1):
            deep = [deep]
        self.assertEqual(400, self.refused(self.library.put, STORY, manifest(extra=deep)).status)

    def test_a_manifest_nested_a_thousand_deep_is_400_not_a_crash(self):
        deep = {}
        for _ in range(3000):
            deep = {"a": deep}
        self.assertEqual(400, self.refused(self.library.put, STORY, manifest(extra=deep)).status)

    def test_a_manifest_nested_as_deep_as_allowed_is_kept(self):
        deep = 1
        for _ in range(library.MAX_DEPTH - 1):  # the manifest itself is the first level
            deep = [deep]
        self.give(TEXT, SYNC, AUDIO)
        self.assertEqual("yours", self.library.put(STORY, manifest(extra=deep))["kept"])

    def test_a_manifest_that_is_too_long_with_its_text_key_is_400(self):
        self.give(TEXT, SYNC, AUDIO)
        base = len(json.dumps(manifest(note=""), ensure_ascii=False).encode())
        self.assertEqual(400, self.refused(self.library.put, STORY, manifest(note="x" * (library.MAX_MANIFEST - 10 - base))).status)

    def test_a_manifest_just_under_the_limit_is_kept_and_survives_a_restart(self):
        self.give(TEXT, SYNC, AUDIO)
        base = len(json.dumps(manifest(note=""), ensure_ascii=False).encode())
        self.library.put(STORY, manifest(note="x" * (library.MAX_MANIFEST - 200 - base)))
        self.assertEqual([STORY], [s["id"] for s in self.open().stories()])

    def test_a_size_that_is_not_the_files_is_missing(self):
        self.give(TEXT)
        wrong = manifest(kind="text", files={"text": {"sha256": sha(TEXT), "bytes": 1}})
        self.assertEqual(["text"], self.refused(self.library.put, STORY, wrong).extra["missing"])


CODE = '{"version": 1, "blocks": [{"from": 3, "text": "if (è) {\\n}"}]}'.encode()


class CodeTest(LibraryCase):
    """The blocks of code of a book: a file a story may have, and the only one the server looks into."""

    def with_code(self, code: bytes = CODE, at: int = 1000, **more) -> dict:
        return manifest(at, files={**manifest()["files"], "code": entry(code)}, **more)

    def add_code(self, code: bytes = CODE, at: int = 1000) -> dict:
        self.give(TEXT, SYNC, AUDIO, code)
        return self.library.put(STORY, self.with_code(code, at))

    def test_a_story_with_code_is_kept(self):
        self.assertEqual("yours", self.add_code()["kept"])

    def test_a_story_of_text_only_may_have_code(self):
        self.give(TEXT, CODE)
        story = manifest(kind="text", files={"text": entry(TEXT), "code": entry(CODE)})
        self.assertEqual("yours", self.library.put(STORY, story)["kept"])

    def test_the_code_comes_back_byte_for_byte(self):
        self.add_code()
        self.assertEqual(CODE, self.library.file(STORY, sha(CODE)).read_bytes())

    def test_the_list_says_which_code_a_story_has(self):
        self.add_code()
        self.assertEqual(entry(CODE), self.library.stories()[0]["files"]["code"])

    def test_a_story_without_code_does_not_name_it(self):
        self.add()
        self.assertNotIn("code", self.library.stories()[0]["files"])

    def test_the_code_counts_in_the_size(self):
        self.add_code()
        self.assertEqual(sum(map(len, (TEXT, SYNC, AUDIO, CODE))), self.library.summary()["bytes"])

    def test_a_story_with_code_is_still_there_after_a_restart(self):
        self.add_code()
        self.assertEqual(entry(CODE), self.open().get(STORY)["files"]["code"])

    def test_code_that_was_not_sent_is_missing(self):
        self.give(TEXT, SYNC, AUDIO)
        self.assertEqual(["code"], self.refused(self.library.put, STORY, self.with_code()).extra["missing"])

    def test_code_that_does_not_fit_is_400(self):
        bad = {
            "not JSON": b"if (x) {",
            "empty": b"",
            "a list": b"[]",
            "a text": b'"code"',
            "null": b"null",
            "not UTF-8": b'{"a": "\xff"}',
            "UTF-16": '{"a": 1}'.encode("utf-16"),
            "a number JSON does not have": b'{"a": NaN}',
            "nested too deep to read": b'{"a": ' + b"[" * 200_000 + b"]" * 200_000 + b"}",
        }
        self.give(TEXT, SYNC, AUDIO, *bad.values())
        for why, code in bad.items():
            with self.subTest(why):
                self.assertEqual(400, self.refused(self.library.put, STORY, self.with_code(code)).status)

    def test_code_that_does_not_fit_changes_nothing(self):
        self.add_code()
        self.give(b"[]")
        self.refused(self.library.put, STORY, self.with_code(b"[]", 2000))
        self.assertEqual(entry(CODE), self.library.get(STORY)["files"]["code"])

    def test_code_of_the_largest_size_is_kept(self):
        self.assertEqual("yours", self.add_code(b'{"a": "' + b"x" * (library.MAX_CODE - 9) + b'"}')["kept"])

    def test_code_over_the_largest_size_is_400_before_it_is_sent(self):
        story = self.with_code()
        story["files"]["code"]["bytes"] = library.MAX_CODE + 1
        self.assertEqual(400, self.refused(self.library.put, STORY, story).status)

    def test_code_that_says_it_is_smaller_than_it_is_is_missing(self):
        self.give(TEXT, SYNC, AUDIO, CODE)
        story = self.with_code()
        story["files"]["code"]["bytes"] = 1
        self.assertEqual(["code"], self.refused(self.library.put, STORY, story).extra["missing"])

    def test_code_damaged_on_the_drive_is_asked_for_again(self):
        self.give(TEXT, SYNC, AUDIO, CODE)
        self.damage(CODE, b"\x00" * len(CODE))
        e = self.refused(self.library.put, STORY, self.with_code())
        self.assertEqual((409, ["code"]), (e.status, e.extra["missing"]))

    def test_code_damaged_on_the_drive_is_kept_once_it_is_sent_again(self):
        self.give(TEXT, SYNC, AUDIO, CODE)
        self.damage(CODE, b"\x00" * len(CODE))
        self.assertEqual("yours", self.add_code()["kept"])

    def test_the_same_story_again_with_its_code_cut_short_says_so(self):
        self.add_code()
        self.damage(CODE, CODE[:5])
        self.assertEqual(["code"], self.refused(self.library.put, STORY, self.with_code()).extra["missing"])

    def test_new_code_replaces_the_old(self):
        self.add_code()
        self.add_code(b"{}", 2000)
        self.assertEqual((False, True), (self.stored(CODE).exists(), self.stored(b"{}").exists()))

    def test_a_change_without_the_code_deletes_it(self):
        self.add_code()
        self.library.put(STORY, manifest(2000))
        self.assertFalse(self.stored(CODE).exists())

    def test_the_code_of_a_deleted_story_is_deleted(self):
        self.add_code()
        self.library.remove(STORY, "everywhere", 2000, "tablet")
        self.assertFalse(self.stored(CODE).exists())

    def test_the_code_of_a_story_is_never_cleaned_up(self):
        self.add_code()
        self.library.cleanup(WEEK, now=10 ** 12)
        self.assertTrue(self.stored(CODE).exists())


def pictures_zip(listed=None, images=("p1.png",), extra=(), key=None, compression=zipfile.ZIP_DEFLATED) -> bytes:
    """A pictures archive for TEXT: its images, its pictures.json ([listed] replaces that file's bytes) and [extra]
    (name, bytes) entries."""
    if listed is None:
        listed = json.dumps({"version": 1, "textKey": sha(TEXT)[:32] if key is None else key,
                             "pictures": [{"file": name, "after": 3, "aspect": 1.5} for name in images]}).encode()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression) as z, warnings.catch_warnings():
        warnings.simplefilter("ignore")  # "Duplicate name", which one test is about
        for name in images:
            z.writestr(name, b"\x89PNG picture " + name.encode())
        if listed != b"":
            z.writestr("pictures.json", listed)
        for name, content in extra:
            z.writestr(name, content)
    return out.getvalue()


def said_size(content: bytes, name: str, size: int) -> bytes:
    """[content] with another unpacked size written for [name] in the list of files at the archive's end."""
    at = content.rindex(name.encode()) - 46  # its record in that list: the name comes 46 bytes in
    return content[:at + 24] + struct.pack("<I", size) + content[at + 28:]


class PicturesTest(LibraryCase):
    """The pictures of a book: a ZIP archive, looked into when a manifest first names it."""

    def with_pictures(self, content: bytes, at: int = 1000) -> dict:
        return manifest(at, files={**manifest()["files"], "pictures": entry(content)})

    def send(self, content: bytes, at: int = 1000) -> dict:
        self.give(TEXT, SYNC, AUDIO, content)
        return self.library.put(STORY, self.with_pictures(content, at))

    def status_of(self, content: bytes) -> int:
        self.give(TEXT, SYNC, AUDIO, content)
        return self.refused(self.library.put, STORY, self.with_pictures(content)).status

    def test_a_story_with_pictures_is_kept(self):
        self.assertEqual("yours", self.send(pictures_zip())["kept"])

    def test_pictures_that_are_only_stored_are_kept(self):
        self.assertEqual("yours", self.send(pictures_zip(compression=zipfile.ZIP_STORED))["kept"])

    def test_an_archive_that_does_not_fit_is_400(self):
        link = zipfile.ZipInfo("link.png")
        link.external_attr = 0o120777 << 16
        good = pictures_zip()
        listed = {"version": 1, "textKey": sha(TEXT)[:32], "pictures": []}
        bad = {
            "not a ZIP": b"pictures",
            "empty": b"",
            "cut short": good[:-10],
            "damaged inside": good.replace(b"PNG", b"GNP") if b"PNG" in good else
                              pictures_zip(compression=zipfile.ZIP_STORED).replace(b"PNG", b"GNP"),
            "no pictures.json": pictures_zip(listed=b""),
            "pictures.json that is not JSON": pictures_zip(listed=b"{"),
            "pictures.json that is a list": pictures_zip(listed=b"[]"),
            "NaN": pictures_zip(listed=b'{"version": NaN}'),
            "Infinity": pictures_zip(listed=json.dumps(listed)[:-1].encode() + b', "a": Infinity}'),
            "not UTF-8": pictures_zip(listed=b'{"a": "\xff"}'),
            "no version": pictures_zip(listed=json.dumps({**listed, "version": 0}).encode()),
            "another text": pictures_zip(key="0" * 32),
            "pictures that are no list": pictures_zip(listed=json.dumps({**listed, "pictures": {}}).encode()),
            "a picture without a file": pictures_zip(listed=json.dumps({**listed, "pictures": [{}]}).encode()),
            "a file that is not there": pictures_zip(listed=json.dumps({**listed, "pictures": [{"file": "no.png"}]}).encode()),
            "the list as a picture": pictures_zip(listed=json.dumps({**listed, "pictures": [{"file": "pictures.json"}]}).encode()),
            "a path up": pictures_zip(extra=[("../evil.png", b"x")]),
            "a folder": pictures_zip(extra=[("sub/img.png", b"x")]),
            "a path from the root": pictures_zip(extra=[("/evil.png", b"x")]),
            "a backslash": pictures_zip(extra=[("sub_img.png", b"x")]).replace(b"sub_img.png", b"sub\\img.png"),
            "a drive": pictures_zip(extra=[("C:evil.png", b"x")]),
            "a zero byte": pictures_zip(extra=[("evil_.png", b"x")]).replace(b"evil_.png", b"evil\0.png"),
            "no name": pictures_zip(extra=[("", b"x")]),
            "the same name twice": pictures_zip(extra=[("p1.png", b"x")]),
            "a link": pictures_zip(extra=[(link, b"target")]),
            "another compression": pictures_zip(compression=zipfile.ZIP_BZIP2),
            "larger than it says": said_size(pictures_zip(extra=[("big.png", b"x" * 5000)]), "big.png", 10),
            "smaller than it says": said_size(pictures_zip(extra=[("big.png", b"x" * 5000)]), "big.png", 9000),
        }
        self.give(TEXT, SYNC, AUDIO, *bad.values())
        for why, content in bad.items():
            with self.subTest(why):
                e = self.refused(self.library.put, STORY, self.with_pictures(content))
                self.assertEqual((400, True), (e.status, "pictures archive is invalid" in str(e)))

    def test_too_many_files_are_400(self):
        with mock.patch.object(library, "MAX_PICTURES_COUNT", 1):
            self.assertEqual(400, self.status_of(pictures_zip(images=("p1.png", "p2.png"))))

    def test_as_many_pictures_as_allowed_are_kept(self):
        with mock.patch.object(library, "MAX_PICTURES_COUNT", 2):
            self.assertEqual("yours", self.send(pictures_zip(images=("p1.png", "p2.png")))["kept"])

    def test_too_much_unpacked_is_400(self):
        with mock.patch.object(library, "MAX_PICTURES_UNCOMPRESSED", 1000):
            self.assertEqual(400, self.status_of(pictures_zip(extra=[("big.png", b"x" * 1001)])))

    def test_a_pictures_json_that_is_too_large_is_400(self):
        with mock.patch.object(library, "MAX_PICTURES_JSON", 10):
            self.assertEqual(400, self.status_of(pictures_zip()))

    def test_an_archive_over_the_largest_size_is_400_before_it_is_sent(self):
        story = self.with_pictures(pictures_zip())
        story["files"]["pictures"]["bytes"] = library.MAX_PICTURES + 1
        self.assertEqual(400, self.refused(self.library.put, STORY, story).status)

    def test_an_archive_damaged_on_the_drive_is_asked_for_again(self):
        content = pictures_zip()
        self.give(TEXT, SYNC, AUDIO, content)
        self.damage(content, b"\x00" * len(content))
        e = self.refused(self.library.put, STORY, self.with_pictures(content))
        self.assertEqual((409, ["pictures"]), (e.status, e.extra["missing"]))

    def test_a_change_without_the_pictures_deletes_them(self):
        content = pictures_zip()
        self.send(content)
        self.library.put(STORY, manifest(2000))
        self.assertFalse(self.stored(content).exists())

    def test_pictures_the_story_already_has_are_not_looked_into_again(self):
        content = pictures_zip()
        self.send(content)
        with mock.patch.object(Library, "_check_pictures") as check:
            self.library.put(STORY, self.with_pictures(content, 2000))
        check.assert_not_called()

    def test_changing_text_rechecks_unchanged_pictures_archive(self):
        content = pictures_zip()
        self.send(content)
        other_text = b"Different words for the story."
        self.give(other_text)
        e = self.refused(
            self.library.put,
            STORY,
            manifest(2000, files={**manifest()["files"], "text": entry(other_text), "pictures": entry(content)}),
        )
        self.assertEqual((400, True), (e.status, "pictures archive is invalid" in str(e)))
        self.assertEqual(1000, self.library.get(STORY)["updatedAt"])

    def test_an_archive_that_does_not_fit_changes_nothing(self):
        self.send(pictures_zip())
        self.give(b"[]")
        self.refused(self.library.put, STORY, self.with_pictures(b"[]", 2000))
        self.assertEqual(1000, self.library.get(STORY)["updatedAt"])


class ClockTest(LibraryCase):
    def test_a_change_after_the_clock_was_set_back_still_wins(self):
        self.add(500_000)
        self.now = 100_000
        self.library.put(STORY, manifest(600_000, title="Nuovo"))
        self.assertEqual(("Nuovo", 500_001), (self.library.get(STORY)["title"], self.library.get(STORY)["updatedAt"]))

    def test_a_change_in_the_same_tick_still_wins(self):
        self.now = 5000
        self.add(5000)
        self.library.put(STORY, manifest(5001, title="Nuovo"))
        self.assertEqual("Nuovo", self.library.get(STORY)["title"])

    def test_an_older_change_still_loses_when_the_clock_was_set_back(self):
        self.add(500_000)
        self.now = 100_000
        self.assertEqual("server", self.library.put(STORY, manifest(400_000, title="Vecchio"))["kept"])

    def test_a_change_after_a_delete_wins_when_the_clock_was_set_back(self):
        self.add(500_000)
        self.library.remove(STORY, "server", 500_000, "tablet")
        self.now = 100_000
        self.add(600_000)
        self.assertEqual(500_001, self.library.get(STORY)["updatedAt"])

    def test_a_change_older_than_the_delete_is_410_when_the_clock_was_set_back(self):
        self.add(500_000)
        self.library.remove(STORY, "server", 500_000, "tablet")
        self.now = 100_000
        self.assertEqual(410, self.refused(self.library.put, STORY, manifest(400_000)).status)

    def test_a_phone_that_repeats_its_manifest_does_not_move_the_time(self):
        self.add(NOW * 50)  # its clock is ahead: kept as the server's time
        self.assertEqual(NOW, self.library.put(STORY, manifest(NOW * 50))["story"]["updatedAt"])

    def test_a_delete_without_a_time_is_not_older_than_the_story_when_the_clock_was_set_back(self):
        self.add(500_000)
        self.now = 100_000
        self.assertEqual(500_000, self.library.remove(STORY, "server", None, "page")["at"])

    def test_a_delete_with_a_time_ahead_is_not_older_than_the_story_either(self):
        self.add(500_000)
        self.now = 100_000
        self.assertEqual(500_000, self.library.remove(STORY, "server", 9_999_999, "page")["at"])


class FoldersTest(LibraryCase):
    def test_a_story_comes_with_its_folder(self):
        self.add()
        self.assertEqual([(STORY, self.root / "stories" / STORY)], [(s["id"], d) for s, d in self.library.folders()])


class GoneTest(LibraryCase):
    def remove(self, at: int | None = 2000, where: str = "everywhere") -> dict:
        return self.library.remove(STORY, where, at, "tablet", "Tablet")

    def test_a_deleted_story_leaves_a_mark(self):
        self.add()
        self.assertEqual({"id": STORY, "at": 2000, "where": "everywhere", "device": "tablet", "deviceName": "Tablet", "title": "Un libro"},
                         self.remove())

    def test_a_deleted_story_is_410_with_its_mark(self):
        self.add()
        self.remove()
        e = self.refused(self.library.get, STORY)
        self.assertEqual((410, 2000), (e.status, e.extra["gone"]["at"]))

    def test_a_delete_without_a_time_is_at_the_time_of_the_server(self):
        self.add()
        self.assertEqual(NOW, self.remove(None)["at"])  # a browser's clock may be behind

    def test_the_files_of_a_deleted_story_are_deleted(self):
        self.add()
        self.remove()
        self.assertFalse((self.root / "stories" / STORY).exists())

    def test_a_file_being_downloaded_does_not_stop_a_delete(self):
        self.add()
        with open(self.stored(AUDIO), "rb"):
            self.assertEqual("everywhere", self.remove()["where"])

    def test_the_mark_is_still_there_after_a_restart(self):
        self.add()
        self.remove()
        self.assertEqual([STORY], [m["id"] for m in self.open().marks()])

    def test_a_story_changed_after_the_delete_was_decided_stays(self):
        self.add(3000)
        e = self.refused(self.remove, 2000)
        self.assertEqual((409, 3000), (e.status, e.extra["story"]["updatedAt"]))

    def test_an_older_manifest_does_not_bring_a_deleted_story_back(self):
        self.add()
        self.remove()
        self.assertEqual(410, self.refused(self.library.put, STORY, manifest(1500)).status)

    def test_a_newer_manifest_puts_the_story_back(self):
        self.add()
        self.remove()
        self.add(3000)
        self.assertEqual(([], 3000), (self.library.marks(), self.library.get(STORY)["updatedAt"]))

    def test_deleting_twice_gives_the_first_mark(self):
        self.add()
        self.remove(2000)
        self.assertEqual(2000, self.remove(2000)["at"])

    def test_a_story_removed_from_the_server_can_still_be_deleted_everywhere(self):
        self.add()
        self.remove(2000, "server")
        self.assertEqual("everywhere", self.remove(3000)["where"])

    def test_a_later_delete_on_the_server_does_not_take_everywhere_back(self):
        self.add()
        self.remove(2000, "everywhere")
        self.assertEqual("everywhere", self.remove(3000, "server")["where"])

    def test_everywhere_is_not_swallowed_by_a_later_mark_for_the_server(self):
        self.add()
        self.remove(3000, "server")
        self.assertEqual(("everywhere", 3000), tuple(self.remove(2000, "everywhere")[k] for k in ("where", "at")))

    def test_a_later_mark_keeps_the_title(self):
        self.add()
        self.remove(2000, "server")
        self.assertEqual("Un libro", self.remove(3000)["title"])

    def test_deleting_a_story_the_server_never_had_is_404(self):
        self.assertEqual(404, self.refused(self.remove).status)

    def test_a_delete_that_says_no_place_is_400(self):
        self.add()
        self.assertEqual(400, self.refused(self.remove, 2000, "somewhere").status)

    def test_a_delete_cut_short_by_a_stop_is_finished_at_the_next_start(self):
        self.add()
        with mock.patch("shutil.rmtree"), mock.patch.object(Path, "unlink"):  # stopped right after the mark was written
            self.remove()
        self.assertEqual([], self.open().stories())


class CleanupTest(LibraryCase):
    def later(self, library_: Library) -> int:
        return library_.cleanup(WEEK, now=10 ** 12)

    def test_files_no_story_names_are_deleted_after_a_week(self):
        self.give(b"never used")
        self.later(self.library)
        self.assertFalse(self.stored(b"never used").exists())

    def test_files_no_story_names_yet_are_kept_for_a_week(self):
        self.give(b"its manifest comes next")
        self.library.cleanup(WEEK)
        self.assertTrue(self.stored(b"its manifest comes next").exists())

    def test_the_files_of_a_story_are_never_cleaned_up(self):
        self.add()
        self.later(self.library)
        self.assertEqual(AUDIO, self.library.file(STORY, sha(AUDIO)).read_bytes())

    def test_the_files_of_a_story_whose_manifest_is_damaged_are_kept(self):
        self.add()
        (self.root / "stories" / STORY / "story.json").write_text("{cut sho", encoding="utf-8")
        self.later(self.open())
        self.assertTrue(self.stored(AUDIO).exists())

    def test_a_manifest_changed_by_hand_does_not_stop_the_server(self):
        self.add()
        (self.root / "stories" / STORY / "story.json").write_text(json.dumps({"title": "only this"}), encoding="utf-8")
        self.assertEqual([], self.open().stories())

    def test_a_story_whose_manifest_is_damaged_can_be_sent_again_without_its_files(self):
        self.add()
        (self.root / "stories" / STORY / "story.json").write_text("{cut sho", encoding="utf-8")
        self.assertEqual("yours", self.open().put(STORY, manifest())["kept"])


class WordsTest(LibraryCase):
    def test_no_message_holds_a_word_the_app_takes_for_an_unreachable_server(self):
        from test_unfinished import APP_UNREACHABLE_MARKS

        source = Path(library.__file__).read_text(encoding="utf-8")
        said = " ".join(line for line in source.splitlines() if "LibraryError(" in line or line.lstrip().startswith(('"', 'f"'))).lower()
        self.assertEqual([], [mark for mark in APP_UNREACHABLE_MARKS if mark in said])


class FolderTest(unittest.TestCase):
    def test_the_library_is_in_the_data_folder(self):
        self.assertEqual(Path("data") / "library", library.folder({}, Path("data")))

    def test_the_library_can_be_moved(self):
        self.assertEqual(Path("E:/books"), library.folder({"RACCONTAMI_LIBRARY": "E:/books"}, Path("data")))

    def test_the_library_can_be_turned_off(self):
        self.assertIsNone(library.folder({"RACCONTAMI_LIBRARY": "0"}, Path("data")))


# a stopped download goes on with Range: that is Starlette's work, checked here because the app depends on it
try:
    from starlette.applications import Starlette
    from starlette.responses import FileResponse
    from starlette.routing import Route
    from starlette.testclient import TestClient

    MISSING = ""
except (ImportError, RuntimeError) as e:
    MISSING = str(e)


@unittest.skipIf(MISSING, f"files are sent with the server's web packages ({MISSING})")
class RangeTest(LibraryCase):
    def test_a_download_goes_on_from_where_it_stopped(self):
        self.give(AUDIO)
        path = self.library.file(STORY, sha(AUDIO))
        client = TestClient(Starlette(routes=[Route("/f", lambda request: FileResponse(path))]))
        r = client.get("/f", headers={"Range": "bytes=100-"})
        self.assertEqual((206, AUDIO[100:]), (r.status_code, r.content))


if __name__ == "__main__":
    unittest.main()
