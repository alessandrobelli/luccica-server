"""The voices a text can be read with (raccontami_sync/voices.py) and their routes."""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

from raccontami_sync import languages, paths, voices

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_languages import APP_UNREACHABLE_MARKS  # noqa: E402
from test_uploads import MISSING, run_in_a_home  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
STEPS = (0.0, 0.34, 0.35, 0.69, 0.70, 1.0)


class StandardLibraryTest(unittest.TestCase):
    def test_the_module_needs_no_package(self):
        blocked = "import sys; sys.modules.update(dict.fromkeys(('numpy', 'torch', 'fastapi', 'soundfile', 'pydantic'))); import raccontami_sync.voices"
        done = subprocess.run([sys.executable, "-S", "-c", blocked], cwd=REPO, capture_output=True, text=True, check=False,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual((0, ""), (done.returncode, done.stderr))


class DescribeTest(unittest.TestCase):
    def every(self, gender):
        return [voices.describe(gender, d, s, p).lower() for d in STEPS for s in STEPS for p in STEPS]

    def test_no_voice_is_asked_to_crackle(self):
        said = " ".join(self.every("m") + self.every("f"))
        self.assertEqual([], [w for w in ("rough", "raspy", "gravelly", "hoarse") if w in said])

    def test_a_womans_voice_is_never_asked_to_be_deep(self):
        said = " ".join(self.every("f"))
        self.assertEqual([], [w for w in ("deep", "bass", "baritone", "low-pitched") if w in said])

    def test_every_voice_is_asked_to_be_clean(self):
        self.assertEqual([], [d for d in self.every("m") + self.every("f") if "clean studio recording" not in d])

    def test_no_broadcaster_is_named(self):
        said = self.every("m") + self.every("f") + [f"{k} {p['label']} {p['file']}".lower() for k, p in voices.PRESETS.items()]
        self.assertEqual([], [d for d in said if "bbc" in d])

    def test_each_slider_has_three_steps(self):
        self.assertEqual(27, len(set(self.every("m"))))

    def test_the_steps_change_at_035_and_070(self):
        said = [voices.describe("m", d, 0, 0) for d in STEPS]
        self.assertEqual([True, False, True, False, True], [a == b for a, b in zip(said, said[1:])])

    def test_the_lowest_man_is_deep(self):
        self.assertIn("deep", voices.describe("m", 1, 0, 0).lower())

    def test_a_number_out_of_range_counts_as_the_nearest(self):
        self.assertEqual(voices.describe("f", 1, 0, 1), voices.describe("f", 7, -3, 2))

    def test_another_gender_is_refused(self):
        self.assertRaises(ValueError, voices.describe, "x", 0.5, 0.5, 0.5)

    def test_not_a_number_is_refused(self):
        self.assertRaises(ValueError, voices.describe, "m", float("nan"), 0.5, 0.5)

    def test_a_voice_nobody_named_is_named_by_its_sliders(self):
        self.assertEqual("Deep Storyteller, unhurried (Male)", voices.auto_label("m", 1, 0, 0))

    def test_an_id_made_from_any_name_is_safe(self):
        for label in ("Nonna Pina!", "Ünïcode", "物語", "-" * 80, "a" * 80, ""):
            self.assertRegex(voices.new_id(label), voices.SAFE_ID)


class DescribedTest(unittest.TestCase):
    """A voice in somebody's own words."""

    def test_brackets_become_commas(self):
        # the design program puts the description in a pair of its own: one inside would end it early
        self.assertEqual("A deep voice, old, kind, and slow", voices.clean_description("A deep voice (old, kind) and slow"))

    def test_spaces_and_lines_become_one_space(self):
        self.assertEqual("a warm voice", voices.clean_description("  a \n warm\t voice "))

    def test_commas_at_the_ends_and_in_a_row_go(self):
        self.assertEqual("warm, slow", voices.clean_description("((warm)), , (slow),"))

    def test_a_character_no_command_line_takes_goes(self):
        self.assertEqual("a warm voice", voices.clean_description("a\0warm\ud800voice"))

    def test_300_characters_fit_also_with_a_comma_after_every_one(self):
        for text in ("x" * 300, "a," * 149 + "bc", "a(" * 149 + "bc"):
            self.assertEqual(300, len(voices.clean_description(text)))

    def test_more_or_nothing_is_refused(self):
        for text in ("x" * 301, "", "  ", "(),", "\0"):
            self.assertRaises(ValueError, voices.clean_description, text)

    def test_it_is_asked_to_be_clean(self):
        self.assertEqual("A warm voice, clean studio recording", voices.compose_description("A warm voice"))

    def test_it_is_not_asked_twice(self):
        for text in ("A voice, Studio Recording", "A voice in a CLEAN STUDIO"):
            self.assertEqual(text, voices.compose_description(text))

    def test_the_words_count_and_not_the_sliders(self):
        self.assertEqual(voices.compose_description("A warm voice"), voices.compose_description("A warm voice", "m", 1, 1, 1))

    def test_without_words_the_sliders_count(self):
        for none in (None, "", "  "):
            self.assertEqual(voices.describe("f", 1, 0, 0.5), voices.compose_description(none, "f", 1, 0, 0.5))

    def test_without_words_every_slider_is_needed(self):
        whole = {"gender": "f", "depth": 1, "style": 0, "pace": 0.5}
        for name in whole:
            self.assertRaises(ValueError, voices.compose_description, **{**whole, name: None})

    def test_it_is_named_by_its_first_words(self):
        for text, label in {"a warm, elderly Scottish storyteller with a soft voice": "Warm, elderly Scottish storyteller",
                            "The old sailor.": "Old sailor", "An owl": "Owl", "theatre actor;": "Theatre actor",
                            "extraordinarily knowledgeable grandmotherly storyteller": "Extraordinarily knowledgeable",
                            "": "Custom Voice", "a " + "x" * 41: "Custom Voice", "...": "Custom Voice"}.items():
            self.assertEqual(label, voices.label_from_description(text))


class EstimateTest(unittest.TestCase):
    def seconds(self, gpu=None, **more):
        return voices.estimate_design_seconds("voxcpm2", gpu, **more)

    def test_a_card_that_is_known(self):
        cards = {"NVIDIA GeForce RTX 5080": 45, "NVIDIA RTX 6000 Ada Generation": 45, "NVIDIA GeForce RTX 4080": 60, "NVIDIA L40S": 60,
                 "NVIDIA GeForce RTX 3080": 80, "NVIDIA L4": 80, "NVIDIA GeForce RTX 3060": 115, "Tesla T4": 115}
        self.assertEqual(cards, {name: self.seconds(name) for name in cards})

    def test_a_ti_is_not_taken_for_the_card_without(self):
        cards = {"RTX 5070 Ti": 60, "RTX 5070": 60, "RTX 4070 Ti": 60, "RTX 4070": 80, "RTX 4060 Ti": 80, "RTX 4060": 115}
        self.assertEqual(cards, {name: self.seconds(name) for name in cards})

    def test_another_card_goes_by_its_size(self):
        self.assertEqual([50, 75, 75, 115], [self.seconds("RTX 9999", sm_count=n, vram_gb=48) for n in (75, 74, 45, 44)])

    def test_without_its_size_by_its_memory(self):
        self.assertEqual([50, 75, 75, 115, 115], [self.seconds("RTX 9999", vram_gb=n) for n in (16, 15.9, 12, 11.9, None)])

    def test_without_a_card(self):
        self.assertEqual(240, self.seconds())

    def test_half_of_the_card_takes_longer(self):
        self.assertEqual(68, self.seconds("RTX 5080", gpu_share=50))  # 45 * 2 ** 0.6

    def test_below_a_quarter_it_grows_no_more(self):
        self.assertEqual(self.seconds("RTX 5080", gpu_share=25), self.seconds("RTX 5080", gpu_share=10))

    def test_one_job_at_a_time_makes_room_first(self):
        self.assertEqual(50, self.seconds("RTX 5080", one_job=True))

    def test_it_stays_below_the_time_a_design_is_stopped_after(self):
        self.assertEqual(290, self.seconds(gpu_share=50))

    def test_a_model_that_designs_none_has_none(self):
        self.assertIsNone(voices.estimate_design_seconds("qwen3", "RTX 5080"))

    def test_the_last_designs_count_more_than_the_card(self):
        self.assertEqual(90, self.seconds("RTX 5080", one_job=True, history=[{"seconds": s, "share": 100} for s in (30, 90, 200)]))

    def test_a_design_with_half_of_the_card_counts_as_one_with_all_of_it(self):
        half = [{"seconds": 100 * 2 ** 0.6, "share": 50}]
        self.assertEqual([100, 152], [self.seconds("RTX 5080", history=half, gpu_share=s) for s in (100, 50)])

    def test_the_last_designs_stay_within_the_limits_too(self):
        self.assertEqual([15, 290], [self.seconds(history=[{"seconds": s}]) for s in (5, 600)])

    def test_what_is_no_time_does_not_count(self):
        odd = [{"seconds": 0}, {"seconds": "9"}, {"seconds": True}, {"seconds": float("nan")}, {}, 7, None]
        self.assertEqual([45, 100], [self.seconds("RTX 5080", history=h) for h in (odd, odd + [{"seconds": 100, "share": "x"}])])


class ShippedTest(unittest.TestCase):
    """What the repository ships."""

    def test_the_file_beside_the_clips_says_the_same(self):
        self.assertEqual(voices.PRESETS, json.loads((paths.VOICES / "presets" / "voices.json").read_text(encoding="utf-8")))

    def test_every_clip_is_there(self):
        self.assertEqual([], [k for k, p in voices.PRESETS.items() if not (paths.VOICES / p["file"]).is_file()])

    def test_every_clip_is_48_khz_mono_16_bit(self):
        found = set()
        for p in voices.PRESETS.values():
            with wave.open(str(paths.VOICES / p["file"]), "rb") as w:
                found.add((w.getnchannels(), w.getsampwidth(), w.getframerate()))
        self.assertEqual({(1, 2, 48000)}, found)

    def test_every_clip_has_the_length_a_voice_needs(self):
        for name, p in voices.PRESETS.items():
            with wave.open(str(paths.VOICES / p["file"]), "rb") as w:
                self.assertTrue(7.5 <= w.getnframes() / w.getframerate() <= 15, name)


class Shelf(unittest.TestCase):
    """An empty data folder and a repository's voices folder with every shipped clip."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data, self.repo = Path(tmp.name) / "data", Path(tmp.name) / "voices"
        for p in voices.PRESETS.values():
            self.clip(self.repo / p["file"])
        self.data.mkdir()
        patch = mock.patch.object(paths, "VOICES", self.repo)
        patch.start()
        self.addCleanup(patch.stop)

    def clip(self, path, info=None):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"RIFF")
        if info is not None:
            (path.parent / "voices.json").write_text(json.dumps({path.stem: info}), encoding="utf-8")
        return path

    def custom(self, voice_id="custom-mine-abc123", **more):
        self.clip(self.data / "voices" / "custom" / f"{voice_id}.wav")
        return voices.save_custom(self.data, voice_id, {"label": "Mine", "gender": "f", "depth": 0.1, "style": 0.2, "pace": 0.3, **more})

    def ids(self, lang, base=None):
        return [v["id"] for v in voices.catalog(self.data, lang, base)]


class CatalogTest(Shelf):
    SHARED = ["doc-male", "doc-female", "deep-male", "normal-male", "warm-female", "normal-female"]

    def test_english_has_the_shared_voices_its_own_first(self):
        self.assertEqual(self.SHARED, self.ids("en"))

    def test_italian_has_its_narrator_first_then_the_shared_voices(self):
        self.assertEqual(["it-default"] + self.SHARED, self.ids("it"))

    def test_a_narrator_made_here_is_its_languages_default(self):
        self.clip(self.data / "narrators" / "voxcpm2_tr_ref.wav")
        first = voices.catalog(self.data, "tr")[0]
        self.assertEqual(("tr-default", "Turkish Narrator", True, True), (first["id"], first["label"], first["default"], first["builtin"]))

    def test_designed_voices_come_before_the_languages_own_clips(self):
        self.custom()
        self.clip(self.data / "voices" / "it" / "nonna.wav")
        self.assertEqual(["custom-mine-abc123", "nonna"], self.ids("it")[-2:])

    def test_a_designed_voice_reads_every_language(self):
        self.custom()
        self.assertIn("custom-mine-abc123", self.ids("en"))

    def test_a_languages_clip_is_only_for_that_language(self):
        self.clip(self.data / "voices" / "it" / "nonna.wav")
        self.assertNotIn("nonna", self.ids("en"))

    def test_a_clip_from_before_keeps_its_name_and_has_no_sliders(self):
        self.clip(self.data / "voices" / "it" / "nonna.wav", {"label": "Nonna", "gender": "f"})
        nonna = voices.public(voices.by_id(self.data, "it")["nonna"])
        del nonna["rev"]
        self.assertEqual({"id": "nonna", "label": "Nonna", "gender": "f", "depth": None, "style": None, "pace": None,
                          "description": None, "default": False, "builtin": False, "custom": False}, nonna)

    def test_a_clip_with_a_name_of_any_kind_is_still_a_voice(self):
        self.clip(self.data / "voices" / "it" / "La Nonna.wav")
        self.assertIn("La Nonna", self.ids("it"))

    def test_an_id_is_there_once_and_the_shipped_voice_keeps_it(self):
        self.clip(self.data / "voices" / "it" / "deep-male.wav")
        found = [v for v in voices.catalog(self.data, "it") if v["id"] == "deep-male"]
        self.assertEqual([True], [v["builtin"] for v in found])

    def test_a_voice_without_its_clip_is_left_out(self):
        (self.repo / "presets" / "deep-male.wav").unlink()
        self.assertNotIn("deep-male", self.ids("en"))

    def test_a_damaged_voices_json_counts_as_nothing_said(self):
        self.custom()
        (self.data / "voices" / "custom" / "voices.json").write_text("{", encoding="utf-8")
        self.assertIsNone(voices.by_id(self.data, "en")["custom-mine-abc123"]["gender"])

    def test_a_clip_given_in_voices_json_is_the_default(self):
        mine = self.clip(self.data / "mine.wav")
        first = voices.catalog(self.data, "en", {"voice": str(mine), "label": "My narrator"})[0]
        self.assertEqual(("en-default", "My narrator", False, str(mine)), (first["id"], first["label"], first["builtin"], first["voice"]))

    def test_the_built_in_voice_stays_beside_a_clip_given_in_voices_json(self):
        mine = self.clip(self.data / "mine.wav")
        self.assertIn("doc-male", self.ids("en", {"voice": str(mine)}))

    def test_the_voices_of_all_languages_have_no_default(self):
        self.assertFalse(any(v["default"] for v in voices.by_id(self.data).values()))


class RevTest(Shelf):
    def rev(self):
        return voices.by_id(self.data, "en")["deep-male"]["rev"]

    def test_it_changes_with_the_clip_also_at_the_same_length(self):
        clip, before = self.repo / "presets" / "deep-male.wav", self.rev()
        written = clip.stat().st_mtime_ns
        clip.write_bytes(b"FFIR")
        os.utime(clip, ns=(written + 10 ** 9, written + 10 ** 9))  # two writes in a row can get the same time
        self.assertNotEqual(before, self.rev())

    def test_the_clip_is_read_once(self):
        self.rev()
        with mock.patch.object(Path, "read_bytes", side_effect=AssertionError("read again")):
            self.assertRegex(self.rev(), "^[0-9a-f]{8}$")

    def test_a_clip_that_is_not_there_has_none(self):
        self.assertEqual("", voices.rev(self.data / "gone.wav"))


class DefaultTest(Shelf):
    def test_a_chosen_voice_comes_first(self):
        voices.write_default(self.data, "it", "warm-female")
        self.assertEqual("warm-female", self.ids("it")[0])

    def test_the_built_in_voice_is_still_offered_after_another_is_chosen(self):
        voices.write_default(self.data, "it", "warm-female")
        self.assertIn("it-default", self.ids("it"))

    def test_there_is_one_default(self):
        voices.write_default(self.data, "it", "warm-female")
        self.assertEqual(["warm-female"], [v["id"] for v in voices.catalog(self.data, "it") if v["default"]])

    def test_another_language_keeps_its_own(self):
        voices.write_default(self.data, "it", "warm-female")
        self.assertEqual("doc-male", self.ids("en")[0])

    def test_an_empty_choice_goes_back_to_the_built_in_voice(self):
        voices.write_default(self.data, "it", "warm-female")
        voices.write_default(self.data, "it", "")
        self.assertEqual({}, voices.read_defaults(self.data))

    def test_a_chosen_voice_that_is_gone_counts_as_none(self):
        voices.write_default(self.data, "it", "custom-gone-000000")
        self.assertEqual("it-default", self.ids("it")[0])

    def test_a_damaged_file_counts_as_none(self):
        (self.data / voices.DEFAULTS).write_text("[1]", encoding="utf-8")
        self.assertEqual({}, voices.read_defaults(self.data))


class LegacyIdTest(Shelf):
    """The ids of before the documentary voices were renamed."""

    def test_they_are_the_documentary_voices(self):
        self.assertEqual({"bbc-male": "doc-male", "bbc-female": "doc-female"}, voices.LEGACY_IDS)

    def test_another_id_stays_as_it_is(self):
        self.assertEqual("deep-male", voices.canonical_id("deep-male"))

    def test_a_default_saved_before_is_read(self):
        for old, new in voices.LEGACY_IDS.items():
            (self.data / voices.DEFAULTS).write_text(json.dumps({"it": old}), encoding="utf-8")
            self.assertEqual(({"it": new}, new), (voices.read_defaults(self.data), self.ids("it")[0]))

    def test_a_default_is_written_with_the_id_of_now(self):
        for old, new in voices.LEGACY_IDS.items():
            voices.write_default(self.data, "it", old)
            self.assertEqual({"it": new}, json.loads((self.data / voices.DEFAULTS).read_text(encoding="utf-8")))

    def test_no_designed_voice_can_have_one(self):
        for taken in [*voices.LEGACY_IDS, *voices.LEGACY_IDS.values()]:
            self.assertRaises(ValueError, voices.custom_clip, self.data, taken)

    def test_only_a_shipped_clip_that_is_gone_is_looked_for_elsewhere(self):
        old = next(o for o, n in voices.LEGACY_IDS.items() if voices.PRESETS[n]["file"].startswith("presets/"))
        mine = str(self.data / f"{old}.wav")
        self.assertEqual(mine, voices.renamed_clip(mine))


class TimingTest(Shelf):
    """How long the last designs took, as it is written down."""

    def read(self, gpu="RTX 5080"):
        return voices.read_design_timings(self.data, "voxcpm2", gpu)

    def record(self, *seconds, gpu="RTX 5080", **more):
        for s in seconds:
            voices.record_design_timing(self.data, "voxcpm2", gpu, s, **more)

    def test_the_last_eight_are_kept(self):
        self.record(*range(10, 20))
        self.assertEqual([float(n) for n in range(12, 20)], [e["seconds"] for e in self.read()])

    def test_each_has_its_share(self):
        self.record(61.26, gpu_share=50)
        self.assertEqual([{"seconds": 61.3, "share": 50}], self.read())

    def test_a_time_is_kept_within_reason(self):
        self.record(0.1, 9999)
        self.assertEqual([5.0, 600.0], [e["seconds"] for e in self.read()])

    def test_each_card_has_its_own(self):
        self.record(50)
        self.record(200, gpu=None)
        self.assertEqual(([50.0], [200.0], []), tuple([e["seconds"] for e in self.read(g)] for g in ("RTX 5080", None, "RTX 3060")))

    def test_a_damaged_file_counts_as_none_and_is_written_again(self):
        file = self.data / "voices" / voices.DESIGN_TIMINGS
        file.parent.mkdir()
        for text in ("{", "[1]", '{"voxcpm2|RTX 5080": 3}', '{"voxcpm2|RTX 5080": [3, {"seconds": "x"}]}'):
            file.write_text(text, encoding="utf-8")
            before = self.read()
            self.record(50)
            self.assertEqual(([], 1), (before, len(self.read())), text)


class DescriptionKeptTest(Shelf):
    def said(self, **more):
        self.custom(**more)
        return voices.public(voices.by_id(self.data, "en")["custom-mine-abc123"])["description"]

    def test_the_words_of_a_voice_are_told(self):
        self.assertEqual("A warm voice", self.said(description=" A warm voice "))

    def test_what_is_no_text_counts_as_not_said(self):
        self.assertEqual([None] * 4, [self.said(**more) for more in ({}, {"description": ""}, {"description": " "}, {"description": 3})])


class DeleteTest(Shelf):
    ID = "custom-mine-abc123"

    def test_its_clip_and_preview_are_deleted(self):
        self.custom()
        files = [self.data / "voices" / "custom" / f"{self.ID}.wav", self.clip(self.data / "voices" / ".previews" / f"{self.ID}.m4a")]
        voices.delete_custom(self.data, self.ID)
        self.assertEqual([], [f for f in files if f.exists()])

    def test_what_was_written_of_the_others_stays(self):
        self.custom()
        self.custom("custom-other-abc123")
        voices.delete_custom(self.data, self.ID)
        self.assertEqual(["custom-other-abc123"], list(json.loads((self.data / "voices" / "custom" / "voices.json").read_text(encoding="utf-8"))))

    def test_it_is_no_longer_a_default(self):
        self.custom()
        voices.write_default(self.data, "it", self.ID)
        voices.write_default(self.data, "en", "deep-male")
        voices.delete_custom(self.data, self.ID)
        self.assertEqual({"en": "deep-male"}, voices.read_defaults(self.data))

    def test_nothing_else_can_be_deleted(self):
        outside = self.clip(self.data / "voices" / "it" / "nonna.wav")
        asked = ("doc-male", "nonna", "../it/nonna", "..\\it\\nonna", "", "custom-gone-000000")
        self.assertEqual(([False] * 6, True), ([voices.delete_custom(self.data, i) for i in asked], outside.exists()))


class PreviewTest(Shelf):
    def setUp(self):
        super().setUp()
        self.runs = []

        def ffmpeg(argv, **_):
            self.runs.append(argv)
            Path(argv[-1]).write_bytes(b"m4a")

        patch = mock.patch.object(voices.subprocess, "run", ffmpeg)
        patch.start()
        self.addCleanup(patch.stop)

    def preview(self, lang="en", voice_id="deep-male"):
        return voices.preview(self.data, voices.by_id(self.data, lang)[voice_id])

    def test_it_is_made_once(self):
        self.preview()
        self.preview()
        self.assertEqual(1, len(self.runs))

    def test_it_is_made_again_when_the_clip_changes(self):
        self.preview()
        (self.repo / "presets" / "deep-male.wav").write_bytes(b"another clip")
        self.preview()
        self.assertEqual(2, len(self.runs))

    def test_the_same_id_in_another_language_is_another_clip(self):
        for lang in ("it", "es"):
            self.clip(self.data / "voices" / lang / "nonna.wav")
            self.preview(lang, "nonna")
        self.assertEqual(2, len(self.runs))

    def test_nothing_half_written_is_left(self):
        with mock.patch.object(voices.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "ffmpeg")):
            self.assertRaises(subprocess.CalledProcessError, self.preview)
        self.assertEqual([], list((self.data / "voices" / ".previews").iterdir()))


# the requests, tried in a Python of its own (run_in_a_home), with the voice models taken as installed and the design
# program replaced: no model is loaded. The app's lifespan does not run, so the narrations stay in line
_SETUP = r"""
import contextlib, json, os, subprocess, sys, threading
from pathlib import Path
from unittest import mock
from starlette.testclient import TestClient
from raccontami_sync import app as server, languages, narrate, voices

phone = TestClient(server.app, raise_server_exceptions=False, headers={"Authorization": "Bearer test"})
stranger = TestClient(server.app, raise_server_exceptions=False)
TEXT = {"lang": "en", "tokens": ["Once", "upon"], "paragraphs": [0]}
SLIDERS = {"lang": "en", "gender": "f", "depth": 1.0, "style": 0, "pace": 0.5}
installed = {"voxcpm2", "qwen3"}
narrate.installed_voices = lambda: set(installed)
designs, spoiled = [], {}
CARD = "NVIDIA GeForce RTX 5080"
real_hardware = server._gpu_hardware
server._gpu_hardware = lambda: {"gpu": CARD, "vramGb": 15.9, "smCount": 84, "computeCap": "12.0"}  # not the card of this computer
# in place of tools/design_voice.py: the clip to write, the one to copy, and whether to fail
PROGRAM = '''
import shutil, sys
from pathlib import Path
if sys.argv[3]:
    sys.exit("network connection refused, timed out")
print("stage: loading", "stage: generating 1/5", "take 1 (seed 7): clean", "stage: saving", sep=chr(10), flush=True)
Path(sys.argv[1]).parent.mkdir(parents=True, exist_ok=True)
shutil.copyfile(sys.argv[2], sys.argv[1])
'''


class Popen(subprocess.Popen):
    def __init__(self, argv, **more):
        if "design_voice.py" in str(argv[1]):
            designs.append({"argv": argv[2:], "threads": more["env"].get("OMP_NUM_THREADS")})
            argv = [sys.executable, "-c", PROGRAM, argv[3], str(voices.paths.VOICES / "voxcpm2_en_ref.wav"), "yes" if spoiled else ""]
        super().__init__(argv, **more)


subprocess.Popen = Popen


def answer(r):
    return [r.status_code, r.json()]


def narrate_with(**more):
    return answer(phone.post("/v1/narrations", json={**TEXT, **more}))


def meta(job):
    return json.loads((server.JOBS / job[1]["id"] / "meta.json").read_text(encoding="utf-8"))


def planned(job):
    # the clip the narration would be read with, as its plan has it
    folder = server.JOBS / job[1]["id"]
    with mock.patch.object(narrate, "_run_worker", side_effect=InterruptedError):
        try:
            narrate.run(None, folder, server.DATA, lambda *a: None)
        except InterruptedError:
            pass
    clip = Path(json.loads((folder / "plan.json").read_text(encoding="utf-8"))["voice"]["voice"]).stem
    (folder / "plan.json").unlink()
    return clip


def italian_key():
    return {k: v for k, v in narrate.voices(server.DATA)["it"].items() if k != "python"}
"""

_ROUTES = _SETUP + r"""
out = {"health": phone.get("/v1/health").json(), "list": answer(phone.get("/v1/voices")), "italian": [italian_key()]}
out["no_token"] = [stranger.get("/v1/voices").status_code, stranger.get("/v1/voices/doc-male/sample").status_code,
                   stranger.post("/v1/voices/design", json=SLIDERS).status_code,
                   stranger.put("/v1/voices/default", json={}).status_code, stranger.delete("/v1/voices/x").status_code]
sample = phone.get("/v1/voices/doc-female/sample")
out["sample"] = [sample.status_code, sample.headers["content-type"], len(sample.content) > 20_000, sample.content[4:8].decode("latin-1")]
out["bad_samples"] = [phone.get(f"/v1/voices/{i}/sample").status_code
                      for i in ("nobody", "..%2F..%2Ftoken", "..%5C..%5Ctoken", "doc-male.wav")]
out["bad_samples"].append(phone.get("/v1/voices/it-default/sample?lang=en").status_code)
out["bad_sample"] = answer(phone.get("/v1/voices/nobody/sample"))
out["bad_designs"] = {name: answer(phone.post("/v1/voices/design", content=json.dumps({**SLIDERS, **wrong}),
                                                headers={"Content-Type": "application/json"})) for name, wrong in {
    "lang": {"lang": "xx"}, "no_lang": {"lang": None}, "gender": {"gender": "x"}, "high": {"depth": 1.1}, "nan": {"pace": float("nan")},
    "true": {"style": True}, "text": {"style": "1"}, "label": {"label": "x" * 81}, "seed": {"seed": 1.5}, "seed_low": {"seed": -1}}.items()}
out["default_job"] = narrate_with()
out["empty_voice_job"] = narrate_with(voice="")
out["named_default_job"] = narrate_with(voice="doc-male")
out["other_job"] = narrate_with(voice="warm-female")
out["metas"] = [meta(out["default_job"]), meta(out["other_job"])]
out["bad_voices"] = {str(v)[:10]: narrate_with(voice=v) for v in ("nobody", "it-default", "x" * 61, None, 3)}
out["designed"] = answer(phone.post("/v1/voices/design", json={**SLIDERS, "label": "  Zia   Rosa ", "seed": 7}))
mine = out["designed"][1]["id"]
out["designs"] = designs[:]
out["in_health"] = [v["id"] for v in phone.get("/v1/health").json()["voices"]["it"]]
out["chosen"] = answer(phone.put("/v1/voices/default", json={"lang": "it", "voice": mine}))
out["narration_label"] = phone.get("/v1/health").json()["narration"]["it"]
out["orders"] = [[v["id"] for v in phone.get("/v1/health").json()["voices"]["it"]],
                 [v["id"] for v in phone.get("/v1/voices").json()["languages"]["it"]["voices"]]]
out["other_after_change"] = [phone.put("/v1/voices/default", json={"lang": "en", "voice": "deep-male"}).status_code, narrate_with(voice="warm-female")]
phone.put("/v1/voices/default", json={"lang": "en", "voice": "doc-male"})
out["default_named"] = narrate_with()
out["bad_defaults"] = [answer(phone.put("/v1/voices/default", json=b)) for b in
                       ({"lang": "it", "voice": "nobody"}, {"lang": "it"}, {"lang": "xx", "voice": ""}, {})]
# sent without a voice while the designed one is the default
phone.put("/v1/voices/default", json={"lang": "en", "voice": mine})
waiting = narrate_with(tokens=["Another", "story"])
state = server.jobs[waiting[1]["id"]]
out["waiting"] = {"meta": meta(waiting).get("voice"), "delete": answer(phone.delete(f"/v1/voices/{mine}"))}
phone.put("/v1/voices/default", json={"lang": "en", "voice": "deep-male"})
out["waiting"].update(meta_after=meta(waiting).get("voice"), planned_after=planned(waiting))
for state.state in ("queued", "running", "held"):
    out["waiting"][state.state] = phone.delete(f"/v1/voices/{mine}").status_code
state.state = "queued"
# the same as a server from before wrote it: no voice in meta.json
old = {k: v for k, v in meta(waiting).items() if k != "voice"}
(state.dir / "meta.json").write_text(json.dumps(old), encoding="utf-8")
out["old"] = {"planned": planned(waiting)}
phone.put("/v1/voices/default", json={"lang": "en", "voice": mine})
out["old"]["delete"] = phone.delete(f"/v1/voices/{mine}").status_code
phone.delete("/v1/jobs/" + waiting[1]["id"])
phone.put("/v1/voices/default", json={"lang": "en", "voice": "doc-male"})
job = narrate_with(voice=mine)
out["delete_in_use"] = answer(phone.delete(f"/v1/voices/{mine}"))
phone.delete("/v1/jobs/" + job[1]["id"])
out["delete"] = answer(phone.delete(f"/v1/voices/{mine}"))
out["delete_again"] = answer(phone.delete(f"/v1/voices/{mine}"))
out["delete_builtin"] = answer(phone.delete("/v1/voices/doc-male"))
out["delete_odd"] = phone.delete("/v1/voices/..%5Ctoken").status_code
out["default_after_delete"] = phone.get("/v1/voices").json()["languages"]["it"]["default"]
phone.put("/v1/voices/default", json={"lang": "it", "voice": "it-default"})
out["italian"].append(italian_key())
out["reset"] = answer(phone.put("/v1/voices/default", json={"lang": "it", "voice": ""}))
# RACCONTAMI_ONE_JOB: a job that has the card and does not say "running" yet
server.ONE_JOB, server.models.turn = True, threading.Lock()
before = len(designs)
with server.models.turn:
    out["busy_turn"] = answer(phone.post("/v1/voices/design", json=SLIDERS))
out["busy_turn_started"] = len(designs) - before
out["free_turn"] = [phone.post("/v1/voices/design", json=SLIDERS).status_code, server.models.turn.locked()]
spoiled["yes"] = 1
out["failed_turn"] = [phone.post("/v1/voices/design", json=SLIDERS).status_code, server.models.turn.locked()]
server.ONE_JOB, server.models.turn = False, contextlib.nullcontext()
out["failed"] = answer(phone.post("/v1/voices/design", json=SLIDERS))
with server._designing:
    out["busy_design"] = answer(phone.post("/v1/voices/design", json=SLIDERS))
running = next(iter(server.jobs.values()))
running.state = "running"
out["busy_job"] = answer(phone.post("/v1/voices/design", json=SLIDERS))
running.state = "queued"
with mock.patch.object(server, "_gpu_hardware", lambda: {"gpu": None, "vramGb": None, "smCount": None, "computeCap": None}):
    before = len(designs)
    out["processor"] = {"list": phone.get("/v1/voices").json()["languages"]["en"], "design": answer(phone.post("/v1/voices/design", json=SLIDERS)),
                        "job": answer(phone.post("/v1/voices/design-jobs", json=SLIDERS)), "started": len(designs) - before,
                        "default": phone.put("/v1/voices/default", json={"lang": "en", "voice": "deep-male"}).status_code}
    phone.put("/v1/voices/default", json={"lang": "en", "voice": ""})
installed.clear()
installed.add("qwen3")
out["qwen"] = {"list": answer(phone.get("/v1/voices")), "design": answer(phone.post("/v1/voices/design", json=SLIDERS)),
               "voice": narrate_with(voice="warm-female"), "health": phone.get("/v1/health").json()["voices"]}
installed.clear()
out["none"] = answer(phone.post("/v1/voices/design", json=SLIDERS))
installed.update(("voxcpm2", "qwen3"))
(server.DATA / "voices.json").write_text(json.dumps({"en": {"speaker": "ryan", "label": "Ryan"}}), encoding="utf-8")
out["ryan"] = narrate.voices(server.DATA)["en"]
print("RESULT " + json.dumps(out))
"""


@unittest.skipIf(MISSING, f"the app needs the server's Python environment (missing: {', '.join(MISSING)})")
class RoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = run_in_a_home(_ROUTES)

    def test_health_says_voices_can_be_chosen(self):
        self.assertIn("voiceChoice", self.out["health"]["capabilities"])

    def test_every_voice_has_a_rev(self):
        listed = [v for lang in self.out["list"][1]["languages"].values() for v in lang["voices"]]
        told = [v for known in self.out["health"]["voices"].values() for v in known] + listed + [self.out["designed"][1]]
        self.assertEqual([], [v for v in told if not re.fullmatch("[0-9a-f]{8}", v["rev"])])

    def test_health_has_every_field_of_a_voice(self):
        self.assertEqual({"id": "doc-male", "label": "Documentary (Male)", "gender": "m", "depth": 0.65, "style": 1.0, "pace": 0.55,
                          "description": None, "default": True, "builtin": True, "custom": False, "rev": voices.rev(paths.VOICES / "voxcpm2_en_ref.wav")},
                         self.out["health"]["voices"]["en"][-1])

    def test_no_path_of_the_server_is_told(self):
        self.assertNotIn(".wav", json.dumps([self.out["health"], self.out["list"], self.out["designed"]]))

    def test_the_list_has_the_voices_of_health_with_the_default_first(self):
        moved = {lang: known[-1:] + known[:-1] for lang, known in self.out["health"]["voices"].items()}
        self.assertEqual(moved, {k: v["voices"] for k, v in self.out["list"][1]["languages"].items()})

    def test_health_has_the_default_last_for_older_apps(self):
        # apps up to 0.9.3 give narrator 1 the default, unnamed, and narrator 2 the first voice of this list
        for lang, known in self.out["health"]["voices"].items():
            self.assertEqual([False] * (len(known) - 1) + [True], [v["default"] for v in known], lang)

    def test_a_chosen_default_is_last_in_health_and_first_in_the_list(self):
        mine = self.out["designed"][1]["id"]
        self.assertEqual((mine, mine), (self.out["orders"][0][-1], self.out["orders"][1][0]))

    def test_the_list_says_what_reads_a_language(self):
        english = self.out["list"][1]["languages"]["en"]
        self.assertEqual(("doc-male", "voxcpm2", True), (english["default"], english["engine"], english["canDesign"]))

    def test_the_list_says_what_designs_a_voice_and_about_how_long_it_takes(self):
        told, english = self.out["list"][1], self.out["list"][1]["languages"]["en"]
        self.assertEqual(("NVIDIA GeForce RTX 5080", "VoxCPM2", 45), (told["gpu"], english["designModel"], english["designEstimateSeconds"]))

    def test_every_route_needs_the_token(self):
        self.assertEqual([401] * 5, self.out["no_token"])

    def test_a_sample_is_an_mp4_file(self):
        self.assertEqual([200, "audio/mp4", True, "ftyp"], self.out["sample"])

    def test_a_sample_of_no_voice_is_404(self):
        self.assertEqual([404] * 5, self.out["bad_samples"])

    def test_a_design_that_does_not_fit_is_400(self):
        self.assertEqual({k: 400 for k in self.out["bad_designs"]}, {k: v[0] for k, v in self.out["bad_designs"].items()})

    def test_a_designed_voice_is_answered_as_a_voice(self):
        status, voice = self.out["designed"][0], dict(self.out["designed"][1])
        self.assertRegex(voice.pop("id"), r"^custom-zia-rosa-[0-9a-f]{6}$")
        del voice["rev"]
        self.assertEqual((200, {"label": "Zia Rosa", "gender": "f", "depth": 1.0, "style": 0.0, "pace": 0.5, "description": None, "default": False,
                                "builtin": False, "custom": True}), (status, voice))

    def test_the_design_program_gets_the_description_and_the_seed(self):
        argv = self.out["designs"][0]["argv"]
        self.assertEqual([f"--description={voices.describe('f', 1, 0, 0.5)}", "--seed", "7"], argv[2:])

    def test_the_design_program_leaves_the_processor_alone(self):
        self.assertEqual("2", self.out["designs"][0]["threads"])

    def test_a_design_that_does_not_fit_starts_nothing(self):
        self.assertEqual(1, len(self.out["designs"]))

    def test_a_designed_voice_is_offered_for_every_language(self):
        self.assertIn(self.out["designed"][1]["id"], self.out["in_health"])

    def test_a_server_without_a_card_designs_no_voice_and_says_why(self):
        found = self.out["processor"]
        self.assertEqual((400, 400, True, 0), (found["design"][0], found["job"][0], "graphics card" in found["design"][1]["detail"], found["started"]))

    def test_a_server_without_a_card_offers_no_design(self):
        english = self.out["processor"]["list"]
        self.assertEqual((False, None, None), (english["canDesign"], english["designModel"], english["designEstimateSeconds"]))

    def test_a_server_without_a_card_still_has_voices_to_choose_from(self):
        self.assertEqual((200, True), (self.out["processor"]["default"], len(self.out["processor"]["list"]["voices"]) > 1))

    def test_a_design_that_fails_is_500(self):
        self.assertEqual(500, self.out["failed"][0])

    def test_one_voice_is_designed_at_a_time(self):
        self.assertEqual(409, self.out["busy_design"][0])

    def test_no_voice_is_designed_while_a_job_runs(self):
        self.assertEqual(409, self.out["busy_job"][0])

    def test_a_design_does_not_wait_for_the_card_when_one_job_runs_at_a_time(self):
        self.assertEqual((409, 0), (self.out["busy_turn"][0], self.out["busy_turn_started"]))

    def test_a_design_gives_the_card_back(self):
        self.assertEqual([[200, False], [500, False]], [self.out["free_turn"], self.out["failed_turn"]])

    def test_a_design_without_a_language_is_told_so_in_plain_words(self):
        self.assertIn("that language", self.out["bad_designs"]["no_lang"][1]["detail"])

    def test_no_voice_is_designed_without_the_voice_model(self):
        self.assertEqual(409, self.out["none"][0])

    def test_a_chosen_default_is_answered_and_reads_the_language(self):
        mine = self.out["designed"][1]["id"]
        self.assertEqual(([200, {"lang": "it", "default": mine, "label": "Zia Rosa"}], "Zia Rosa"),
                         (self.out["chosen"], self.out["narration_label"]))

    def test_a_default_that_does_not_fit_is_400(self):
        self.assertEqual([400] * 4, [r[0] for r in self.out["bad_defaults"]])

    def test_a_reset_gives_the_built_in_voice(self):
        self.assertEqual([200, {"lang": "it", "default": "it-default", "label": "Italian Narrator"}], self.out["reset"])

    def test_the_italian_voice_is_said_as_before_in_a_narrations_id(self):
        # part of the hash of every Italian narration: a change here narrates finished books again
        before = {"engine": "voxcpm2", "voice": str(languages.SAMPLES_DIR / "voxcpm2_it_ref.wav"), "label": "VoxCPM2 (Italian narrator)"}
        self.assertEqual([before, before], self.out["italian"])

    def test_no_voice_and_an_empty_one_are_the_same_narration(self):
        self.assertEqual(self.out["default_job"][1]["id"], self.out["empty_voice_job"][1]["id"])

    def test_a_named_voice_is_another_narration(self):
        self.assertEqual(3, len({self.out[k][1]["id"] for k in ("default_job", "named_default_job", "other_job")}))

    def test_a_named_voice_is_the_same_narration_after_another_default(self):
        self.assertEqual([200, self.out["other_job"][1]["id"]], [self.out["other_after_change"][0], self.out["other_after_change"][1][1]["id"]])

    def test_the_built_in_voice_chosen_by_name_keeps_the_narrations(self):
        self.assertEqual(self.out["default_job"][1]["id"], self.out["default_named"][1]["id"])

    def test_the_job_keeps_its_voice_also_when_none_was_named(self):
        self.assertEqual(["doc-male", "warm-female"], [m.get("voice") for m in self.out["metas"]])

    def test_a_narration_sent_without_a_voice_keeps_the_default_of_then(self):
        mine, waiting = self.out["designed"][1]["id"], self.out["waiting"]
        self.assertEqual([mine] * 3, [waiting["meta"], waiting["meta_after"], waiting["planned_after"]])

    def test_the_default_a_waiting_narration_was_sent_with_is_kept(self):
        self.assertEqual(409, self.out["waiting"]["delete"][0])

    def test_it_is_kept_after_another_default_in_every_unfinished_state(self):
        self.assertEqual([409] * 3, [self.out["waiting"][s] for s in ("queued", "running", "held")])

    def test_a_waiting_narration_of_an_older_server_is_read_by_the_default_of_now(self):
        self.assertEqual({"planned": "deep-male", "delete": 409}, self.out["old"])

    def test_a_voice_the_language_does_not_have_is_400(self):
        self.assertEqual([400] * 5, [r[0] for r in self.out["bad_voices"].values()])

    def test_a_voice_an_unfinished_narration_needs_is_kept(self):
        self.assertEqual(409, self.out["delete_in_use"][0])

    def test_a_designed_voice_is_deleted_once(self):
        self.assertEqual([[200, {"deleted": self.out["designed"][1]["id"]}], 404], [self.out["delete"], self.out["delete_again"][0]])

    def test_a_language_goes_back_to_its_voice_when_the_chosen_one_is_deleted(self):
        self.assertEqual("it-default", self.out["default_after_delete"])

    def test_a_built_in_voice_cannot_be_deleted(self):
        self.assertEqual([400, 404], [self.out["delete_builtin"][0], self.out["delete_odd"]])

    def test_a_language_read_by_qwen_has_nothing_to_choose(self):
        self.assertEqual({"default": "", "engine": "qwen3", "canDesign": False, "designModel": None, "designEstimateSeconds": None, "voices": []}, self.out["qwen"]["list"][1]["languages"]["en"])

    def test_a_language_read_by_qwen_takes_no_voice(self):
        self.assertEqual([400, 400, {}], [self.out["qwen"]["design"][0], self.out["qwen"]["voice"][0], self.out["qwen"]["health"]])

    def test_a_speaker_chosen_in_voices_json_still_reads_english(self):
        self.assertEqual(("qwen3", "ryan"), (self.out["ryan"]["engine"], self.out["ryan"]["speaker"]))

    def test_no_error_holds_a_word_the_app_takes_for_an_unreachable_server(self):
        said = []

        def walk(x):
            if isinstance(x, dict):
                said.extend([x["detail"].lower()] if isinstance(x.get("detail"), str) else [])
                x = list(x.values())
            for v in x if isinstance(x, list) else []:
                walk(v)

        walk(self.out)
        self.assertGreater(len(said), 20)
        self.assertEqual([], [(m, s) for s in said for m in APP_UNREACHABLE_MARKS if m in s])


# a voice in words, over both routes; what the graphics card is
_WORDS = _SETUP + r"""
import time, types

import torch

HEAD = {"Content-Type": "application/json"}


def design(route="design", **body):
    r = answer(phone.post("/v1/voices/" + route, content=json.dumps({"lang": "en", **body}), headers=HEAD))
    while route == "design-jobs" and r[1].get("state") == "running":
        time.sleep(0.01)
        r = answer(phone.get("/v1/voices/design-jobs/" + r[1]["id"]))
    return r


def written(voice):
    return json.loads((server.DATA / "voices" / "custom" / "voices.json").read_text(encoding="utf-8"))[voice["id"]]


def estimate():
    return phone.get("/v1/voices").json()["languages"]["en"]["designEstimateSeconds"]


WORDS = "A warm,  old sailor (husky) with a story"
out = {"made": {}, "cold": estimate(), "times": []}
for route in ("design", "design-jobs"):
    before = len(voices.read_design_timings(server.DATA, "voxcpm2", CARD))
    made = out["made"][route] = {}
    for name, more in {"words": {"description": WORDS}, "blank": {"description": WORDS, "label": " ", "gender": "", "depth": None},
                       "named": {"description": WORDS, "label": "Old  Tom", "gender": "m", "pace": 0.2, "seed": 7},
                       "sliders": {**SLIDERS, "seed": 7}, "empty": {**SLIDERS, "description": "  ", "seed": 7}}.items():
        r = design(route, **more)
        voice = r[1]["voice"] if route == "design-jobs" else r[1]
        made[name] = {"status": r[0], "voice": voice, "written": written(voice), "argv": designs[-1]["argv"][2:]}
    out["times"].append(len(voices.read_design_timings(server.DATA, "voxcpm2", CARD)) - before)
out["warm"] = estimate()
before = len(designs)
out["bad"] = {route: {name: answer(phone.post("/v1/voices/" + route, content=json.dumps({"lang": "en", **body}), headers=HEAD)) for name, body in {
    "long": {"description": "x" * 301}, "nothing_left": {"description": "(),"}, "number": {"description": 3}, "list": {"description": ["x"]},
    "false": {**SLIDERS, "description": False}, "gender": {"description": WORDS, "gender": "x"}, "slider": {"description": WORDS, "depth": 1.1},
    "nan": {"description": WORDS, "pace": float("nan")}, "text": {"description": WORDS, "style": "1"}, "label": {"description": WORDS, "label": "x" * 81},
    "empty": {"description": ""}, "none": {"description": None}, "no_pace": {"gender": "f", "depth": 1, "style": 1}}.items()}
    for route in ("design", "design-jobs")}
out["bad_started"] = len(designs) - before
spoiled["yes"] = 1
before = voices.read_design_timings(server.DATA, "voxcpm2", CARD)
out["failed"] = [design(description=WORDS)[0], design("design-jobs", description=WORDS)[1]["state"]]
out["failed_times"] = voices.read_design_timings(server.DATA, "voxcpm2", CARD) == before
spoiled.clear()
with mock.patch.object(voices, "record_design_timing", side_effect=OSError("full")):
    out["not_timed"] = [design(description=WORDS)[0], design("design-jobs", description=WORDS)[1]["state"]]
server.gpu_share.write(server.GPU_SHARE_FILE, 50)
design(description=WORDS)
out["share"] = voices.read_design_timings(server.DATA, "voxcpm2", CARD)[-1]["share"]

# the card, as torch says it
card = types.SimpleNamespace(name=CARD, total_memory=16 * 1024 ** 3, multi_processor_count=84, major=12, minor=0)


def hardware(available, **asked):
    real_hardware.cache_clear()
    with mock.patch.multiple(torch.cuda, is_available=lambda: available, device_count=lambda: 1), \
            mock.patch.object(torch.cuda, "get_device_properties", **asked) as properties:
        return [real_hardware(), real_hardware(), properties.call_count]


out["card"] = hardware(True, return_value=card)
out["no_card"] = [hardware(False)[0], hardware(True, side_effect=RuntimeError)[0], hardware(True, side_effect=AssertionError)[0]]
print("RESULT " + json.dumps(out))
"""


@unittest.skipIf(MISSING, f"the app needs the server's Python environment (missing: {', '.join(MISSING)})")
class WordsTest(unittest.TestCase):
    """Each test looks at both routes: the one that waits for the voice and the one that does not."""

    CLEAN = "A warm, old sailor, husky, with a story"

    @classmethod
    def setUpClass(cls):
        cls.out = run_in_a_home(_WORDS)
        cls.made = list(cls.out["made"].values())

    def test_a_voice_is_made_from_words_alone(self):
        for made in self.made:
            voice = made["words"]["voice"]
            self.assertEqual((200, self.CLEAN, "Warm, old sailor, husky", None, None, None, None, True),
                             (made["words"]["status"], *(voice[k] for k in ("description", "label", "gender", "depth", "style", "pace", "custom"))))

    def test_the_design_program_gets_the_words(self):
        self.assertEqual([f"--description={self.CLEAN}, clean studio recording"] * 2, [made["words"]["argv"][0] for made in self.made])

    def test_only_what_was_said_is_written_down(self):
        for made in self.made:
            self.assertEqual({"label", "description", "lang", "seed"}, set(made["words"]["written"]))

    def test_an_empty_gender_or_slider_counts_as_not_said(self):
        for made in self.made:
            self.assertEqual(set(made["words"]["written"]), set(made["blank"]["written"]))

    def test_a_name_a_gender_and_a_slider_are_kept_beside_the_words(self):
        for made in self.made:
            self.assertEqual({"label": "Old Tom", "description": self.CLEAN, "gender": "m", "pace": 0.2, "lang": "en", "seed": 7}, made["named"]["written"])

    def test_the_words_make_the_voice_and_not_the_sliders(self):
        for made in self.made:
            self.assertEqual(made["words"]["argv"][0], made["named"]["argv"][0])

    def test_the_sliders_alone_work_as_before(self):
        for made in self.made:
            for name in ("sliders", "empty"):
                self.assertEqual(({"label": "Warm Storyteller (Female)", "gender": "f", "depth": 1.0, "style": 0.0, "pace": 0.5, "lang": "en", "seed": 7},
                                  None, f"--description={voices.describe('f', 1, 0, 0.5)}"),
                                 (made[name]["written"], made[name]["voice"]["description"], made[name]["argv"][0]))

    def test_words_that_do_not_fit_are_400_and_start_nothing(self):
        said = {route: {name: r[0] for name, r in bad.items()} for route, bad in self.out["bad"].items()}
        self.assertEqual(({route: dict.fromkeys(bad, 400) for route, bad in said.items()}, 0), (said, self.out["bad_started"]))

    def test_no_error_holds_a_word_the_app_takes_for_an_unreachable_server(self):
        said = [r[1]["detail"].lower() for bad in self.out["bad"].values() for r in bad.values()]
        self.assertEqual([], [(m, s) for s in said for m in APP_UNREACHABLE_MARKS if m in s])

    def test_each_voice_made_is_timed(self):
        self.assertEqual([5, 3], self.out["times"])  # the last 8 are kept

    def test_the_estimate_goes_by_the_card_then_by_the_last_designs(self):
        self.assertEqual((45, 15), (self.out["cold"], self.out["warm"]))

    def test_one_that_fails_is_not_timed(self):
        self.assertEqual(([500, "failed"], True), (self.out["failed"], self.out["failed_times"]))

    def test_a_time_that_cannot_be_written_down_does_not_spoil_the_voice(self):
        self.assertEqual([200, "done"], self.out["not_timed"])

    def test_a_time_is_written_down_with_the_share_of_the_card(self):
        self.assertEqual(50, self.out["share"])

    def test_the_card_is_asked_for_once(self):
        card = {"gpu": "NVIDIA GeForce RTX 5080", "vramGb": 16.0, "smCount": 84, "computeCap": "12.0"}
        self.assertEqual([card, card, 1], self.out["card"])

    def test_no_card_is_no_error(self):
        self.assertEqual([dict.fromkeys(("gpu", "vramGb", "smCount", "computeCap"))] * 3, self.out["no_card"])


# the design program followed while it runs: a small one in its place, in a folder that stands for the repository
_FOLLOW = r"""
import json, subprocess, sys, tempfile, threading, time
from pathlib import Path
from unittest import mock
from raccontami_sync import app as server, narrate, paths

real, started, lines = subprocess.Popen, [], []


class Popen(real):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        started.append(self)


START = "import sys, time; from pathlib import Path; clip = Path(sys.argv[2]); clip.write_bytes(b'RIFF')" + chr(10)
PROGRAMS = {
    # more errors than a pipe holds, and lines that are no stage
    "works": '''sys.stderr.write("a warning" * 50_000)
for line in ("stage: loading", "stage: dancing", "stage: generating", "stage: generating 1/5", "take 1 (seed 7): hiss", "stage: generating 2/5",
             "stage: cleaning", "take cleaned: yes", "Voice saved", "stage: saving", sys.argv[3], sys.argv[4], sys.argv[5]):
    print(line, flush=True)
''',
    "fails": 'print("take 1: bad", flush=True); sys.exit("network connection refused, timed out")',
    "writes_nothing": "clip.unlink()",
    "hangs": 'print("stage: loading", flush=True); time.sleep(60)',
    "goes_quiet": 'import os; os.close(1); os.close(2); time.sleep(60)',
}


def follow(program, seconds=60, on_stage=True, words="--seed=9 (a) voice"):
    stages, before = [], threading.active_count()
    lines.clear()
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "tools").mkdir()
        (Path(tmp) / "tools" / "design_voice.py").write_text(START + PROGRAMS[program], encoding="utf-8")
        clip, result = Path(tmp) / "clip.wav", {}

        def go():
            try:
                server._run_design("en", clip, words, 7, *([on_stage if callable(on_stage) else lambda *a: stages.append(a)] if on_stage else []))
                result["answer"] = "made"
            except server.HTTPException as e:
                result["answer"] = [e.status_code, e.detail]
            except ZeroDivisionError:
                result["answer"] = "raised"

        with mock.patch.object(paths, "REPO", Path(tmp)), mock.patch.object(narrate, "_voice_python", return_value=sys.executable), \
                mock.patch.object(server, "DESIGN_SECONDS", seconds), mock.patch.object(subprocess, "Popen", Popen), \
                mock.patch.object(server, "log", lines.append):
            began, t = time.monotonic(), threading.Thread(target=go, daemon=True)
            t.start()
            t.join(30)
        proc = started[-1]
        return {**result, "stages": stages, "log": lines[:], "clip": clip.exists(), "slow": time.monotonic() - began > 25,
                "left": [t.is_alive(), proc.poll() is None, not proc.stdout.closed, not proc.stderr.closed, threading.active_count() - before]}


out = {name: follow(name, 1 if name in ("hangs", "goes_quiet") else 60) for name in PROGRAMS}
out["unasked"] = follow("works", on_stage=None)
out["raises"] = follow("hangs", on_stage=lambda *a: 1 / 0)
with mock.patch.object(narrate, "_voice_python", return_value="no such program"), mock.patch.object(server, "log", lines.append):
    try:
        server._run_design("en", Path("no such clip.wav"), "words", 7)
    except server.HTTPException as e:
        out["missing"] = [e.status_code, e.detail]
print("RESULT " + json.dumps(out))
"""


@unittest.skipIf(MISSING, f"the app needs the server's Python environment (missing: {', '.join(MISSING)})")
class FollowTest(unittest.TestCase):
    """The server while the design program runs."""

    FAILED = [500, "The voice could not be made. Try again; the server's log says why."]

    @classmethod
    def setUpClass(cls):
        cls.out = run_in_a_home(_FOLLOW)

    def test_every_stage_is_told_and_nothing_else(self):
        self.assertEqual(("made", [["loading", None, None], ["generating", 1, 5], ["generating", 2, 5], ["cleaning", None, None], ["saving", None, None]]),
                         (self.out["works"]["answer"], self.out["works"]["stages"]))

    def test_how_clean_each_take_was_is_logged(self):
        self.assertEqual(["  take 1 (seed 7): hiss", "  take cleaned: yes"], self.out["works"]["log"])

    def test_nobody_has_to_ask_for_the_stages(self):
        self.assertEqual("made", self.out["unasked"]["answer"])

    def test_one_that_fails_or_writes_no_clip_is_500(self):
        self.assertEqual([self.FAILED] * 3, [self.out["fails"]["answer"], self.out["writes_nothing"]["answer"], self.out["missing"]])

    def test_the_log_says_why(self):
        said = [self.out[name]["log"][-1].partition("designed: ")[2] for name in ("fails", "writes_nothing", "hangs")]
        self.assertEqual(["network connection refused, timed out", "no clip was written", "stopped after 1 s"], said)

    def test_one_that_takes_too_long_is_stopped(self):
        for name in ("hangs", "goes_quiet"):
            self.assertEqual((self.FAILED, False), (self.out[name]["answer"], self.out[name]["slow"]), name)

    def test_one_that_fails_leaves_no_clip(self):
        self.assertEqual([False] * 3, [self.out[name]["clip"] for name in ("fails", "hangs", "goes_quiet")])

    def test_no_program_pipe_or_thread_is_left(self):
        for name in ("works", "fails", "writes_nothing", "hangs", "goes_quiet", "raises"):
            self.assertEqual([False, False, False, False, 0], self.out[name]["left"], name)

    def test_an_error_of_the_one_who_is_told_stops_the_program(self):
        self.assertEqual(("raised", False), (self.out["raises"]["answer"], self.out["raises"]["slow"]))


# the ids of before, and the voices designed in the background: the same, with _run_design replaced by one that waits
_JOBS = _SETUP + r"""
import time, types

waits, begun, fault = threading.Event(), threading.Event(), []
BAD_WORDS = "network connection refused, timed out"


def made(lang, clip, description, seed, on_stage=None):
    if on_stage:
        on_stage("generating", 2, 5)
    begun.set()
    waits.wait(20)
    if fault:
        raise fault[0]
    clip.parent.mkdir(parents=True, exist_ok=True)
    clip.write_bytes((voices.paths.VOICES / "voxcpm2_en_ref.wav").read_bytes())


server._run_design = made
clips = server.DATA / "voices" / "custom"


def start(**more):
    return answer(phone.post("/v1/voices/design-jobs", json={**SLIDERS, **more}))


def follow(job):
    return answer(phone.get("/v1/voices/design-jobs/" + job[1]["id"]))


def end(job):
    waits.set()
    for _ in range(1000):
        now = follow(job)
        if now[1].get("state") != "running":
            return now
        time.sleep(0.01)
    return now


def taken():
    return [server._designing.locked(), server.ONE_JOB and server.models.turn.locked()]


def fails(why):
    fault[:] = [why]
    job = end(start())
    fault.clear()
    return {"job": job, "taken": taken()}


def a_day(one_job):
    server.ONE_JOB, server.models.turn = one_job, threading.Lock() if one_job else contextlib.nullcontext()
    day = {}
    with mock.patch.object(server.models, "unload_whisper") as unload:
        waits.clear()
        begun.clear()
        job = day["started"] = start(label="Zia Rosa", seed=7)
        begun.wait(20)
        day.update(running=follow(job), taken=taken(), busy=[start(), answer(phone.post("/v1/voices/design", json=SLIDERS))])
        day.update(ended=end(job), taken_after=taken(), unloads=unload.call_count)
        day["listed"] = [v["id"] for v in phone.get("/v1/voices").json()["languages"]["it"]["voices"]]
        day["crash"] = fails(RuntimeError(BAD_WORDS))
        day["told"] = fails(server.HTTPException(status_code=500, detail=server.DESIGN_FAILED))
        there = len(list(clips.glob("*.wav")))
        with mock.patch.object(voices, "save_custom", side_effect=OSError(BAD_WORDS)):
            job = end(start())
            day["unsaved"] = {"job": job, "taken": taken(), "clips": len(list(clips.glob("*.wav"))) - there}
        known = len(server._design_jobs)
        with mock.patch.object(server, "threading", types.SimpleNamespace(Thread=mock.Mock(side_effect=RuntimeError(BAD_WORDS)))):
            day["unstarted"] = {"job": start(), "taken": taken(), "jobs": len(server._design_jobs) - known}
        day["again"] = end(start())[1]["state"]
    return day


out = {"many": a_day(False), "one": a_day(True)}


def view(**job):
    job = {"state": "running", "stage": None, "estimateSeconds": 45, "_started_at": 100.0, "_ended_at": None, **job}
    with mock.patch.object(server, "time", types.SimpleNamespace(monotonic=lambda: 110.9)):
        seen = server._design_job_view(job)
    return [seen["elapsedSeconds"], seen["etaSeconds"]]


out["views"] = {"starting": view(), "generating": view(stage="generating"), "cleaning": view(stage="cleaning"), "saving": view(stage="saving"),
                "nearly": view(estimateSeconds=12), "late": view(estimateSeconds=10), "unknown": view(estimateSeconds=None),
                "done": view(state="done", _ended_at=105.0), "failed": view(state="failed", _ended_at=105.0)}
with server.models.turn:
    out["turn_taken"] = [start(), server._designing.locked()]
out["turn_after"] = taken()
server.ONE_JOB, server.models.turn = False, contextlib.nullcontext()
out["no_token"] = [stranger.post("/v1/voices/design-jobs", json=SLIDERS).status_code, stranger.get("/v1/voices/design-jobs/v0").status_code]
out["unknown"] = answer(phone.get("/v1/voices/design-jobs/v0123456789abcdef"))
known = len(server._design_jobs)
out["bad"] = [start(lang="xx"), start(gender="x"), start(depth=1.1), start(label="x" * 81)]
server.ADDING["step"] = "narrator"
out["adding"] = [start(), taken()]
server.ADDING["step"] = None

# the ids of before
out["old"] = {}
for old, new in voices.LEGACY_IDS.items():
    samples = [phone.get(f"/v1/voices/{i}/sample{lang}") for i in (old, new) for lang in ("", "?lang=it")]
    jobs = [narrate_with(voice=i, tokens=["Once", "upon", old]) for i in (new, old)]
    casts = [narrate_with(narrators=[[0, "Ann"]], cast={"Ann": i}, tokens=["Once", "more", old]) for i in (new, old)]
    chosen = answer(phone.put("/v1/voices/default", json={"lang": "it", "voice": old}))
    (server.DATA / voices.DEFAULTS).write_text(json.dumps({"it": old}), encoding="utf-8")
    listed = phone.get("/v1/voices").json()["languages"]["it"]
    told = phone.get("/v1/health").json()["voices"]["it"]
    written = {"voice": old, "cast": {"Ann": old}}
    reads = []
    for field, value in written.items():
        job = server.jobs[jobs[0][1]["id"]]
        (job.dir / "meta.json").write_text(json.dumps({"lang": "en", "voice": "deep-male", field: value}), encoding="utf-8")
        reads.append(server._reads_with(job, {"id": new, "voice": "no clip"}))
    out["old"][old] = {
        "samples": [s.status_code for s in samples], "same_sample": len({s.content for s in samples}), "ids": [j[1]["id"] for j in jobs],
        "cast_ids": [j[1]["id"] for j in casts], "cast": meta(casts[1])["cast"], "chosen": chosen, "first": [listed["default"], listed["voices"][0]["id"]],
        "last": [told[-1]["id"], told[-1]["default"]], "delete": answer(phone.delete(f"/v1/voices/{old}")), "reads": reads}
out["odd_default"] = phone.put("/v1/voices/default", json={"lang": "it", "voice": [1]}).status_code

running = next(iter(server.jobs.values()))
running.state = "running"
out["busy_job"] = [start(), taken()]
running.state = "queued"
installed.clear()
out["none"] = start()
out["none_kept"] = len(server._design_jobs) - known
server._design_jobs.clear()
server._design_jobs["runs"] = {"state": "running"}
server._design_jobs.update({str(n): {"state": "done" if n % 2 else "failed"} for n in range(60)})
server._prune_design_jobs()
out["pruned"] = list(server._design_jobs)
print("RESULT " + json.dumps(out))
"""


@unittest.skipIf(MISSING, f"the app needs the server's Python environment (missing: {', '.join(MISSING)})")
class DesignJobsTest(unittest.TestCase):
    """Each test looks at a server that runs several jobs at once and at one with RACCONTAMI_ONE_JOB=1."""

    @classmethod
    def setUpClass(cls):
        cls.out = run_in_a_home(_JOBS)
        cls.days = [(cls.out["many"], False), (cls.out["one"], True)]

    def test_it_is_answered_at_once(self):
        for day, _ in self.days:
            status, job = day["started"][0], dict(day["started"][1])
            self.assertRegex(job.pop("id"), "^v[0-9a-f]{16}$")
            self.assertEqual((200, "running", None, None, None), (status, *(job[k] for k in ("state", "voice", "error", "stage"))))

    def test_it_is_followed_while_it_runs(self):
        for day, _ in self.days:
            status, job = day["running"]
            self.assertEqual((200, day["started"][1]["id"], "running", None, None, "generating", 2, 5),
                             (status, *(job[k] for k in ("id", "state", "voice", "error", "stage", "attempt", "maxAttempts"))))

    def test_the_estimate_is_the_one_of_its_start(self):
        # by the card at first, then by the designs of the first day, which took no time
        self.assertEqual([[45] * 3, [15] * 3], [[day[when][1]["estimateSeconds"] for when in ("started", "running", "ended")] for day, _ in self.days])

    def test_every_answer_has_the_same_fields_and_not_the_clocks(self):
        fields = {"id", "state", "voice", "error", "stage", "attempt", "maxAttempts", "estimateSeconds", "elapsedSeconds", "etaSeconds"}
        for day, _ in self.days:
            self.assertEqual([fields] * 4, [set(job[1]) for job in (day["started"], day["running"], day["ended"], day["crash"]["job"])])

    def test_one_that_ended_is_at_no_stage(self):
        for day, _ in self.days:
            for job, eta in ((day["ended"][1], 0), (day["crash"]["job"][1], None)):
                self.assertEqual((None, None, None, eta), tuple(job[k] for k in ("stage", "attempt", "maxAttempts", "etaSeconds")))

    def test_the_time_left_goes_by_the_stage_and_the_estimate(self):
        self.assertEqual({"starting": [10, 35], "generating": [10, 35], "cleaning": [10, 5], "saving": [10, 2], "nearly": [10, 5], "late": [10, None],
                          "unknown": [10, None], "done": [5, 0], "failed": [5, None]}, self.out["views"])

    def test_it_ends_with_the_voice(self):
        for day, _ in self.days:
            job = day["ended"][1]
            self.assertEqual(("done", None, "Zia Rosa", True), (job["state"], job["error"], job["voice"]["label"], job["voice"]["custom"]))

    def test_the_voice_is_kept_and_no_path_is_told(self):
        for day, _ in self.days:
            voice = day["ended"][1]["voice"]
            self.assertEqual((True, set(voices.PUBLIC)), (voice["id"] in day["listed"], set(voice)))

    def test_the_card_is_taken_while_it_runs_and_given_back(self):
        for day, one_job in self.days:
            self.assertEqual(([True, one_job], [False, False]), (day["taken"], day["taken_after"]))

    def test_whisper_leaves_a_small_card(self):
        self.assertEqual([0, 1], [day["unloads"] for day, _ in self.days])

    def test_one_voice_is_designed_at_a_time(self):
        for day, _ in self.days:
            self.assertEqual([[409, {"detail": "Another voice is being designed: wait until it is done."}]] * 2, day["busy"])

    def test_one_that_fails_says_so_and_gives_the_card_back(self):
        for day, _ in self.days:
            for how in ("crash", "told", "unsaved"):
                job = day[how]["job"][1]
                self.assertEqual(("failed", None, [False, False]), (job["state"], job["voice"], day[how]["taken"]), how)

    def test_a_voice_that_could_not_be_written_down_leaves_no_clip(self):
        self.assertEqual([0, 0], [day["unsaved"]["clips"] for day, _ in self.days])

    def test_one_that_cannot_start_gives_the_card_back_and_is_forgotten(self):
        for day, _ in self.days:
            self.assertEqual((500, [False, False], 0), (day["unstarted"]["job"][0], day["unstarted"]["taken"], day["unstarted"]["jobs"]))

    def test_the_next_voice_can_be_designed_after_a_failure(self):
        self.assertEqual(["done", "done"], [day["again"] for day, _ in self.days])

    def test_a_card_that_is_taken_is_409_and_leaves_the_design_free(self):
        self.assertEqual((409, False, [False, False]), (self.out["turn_taken"][0][0], self.out["turn_taken"][1], self.out["turn_after"]))

    def test_a_job_that_runs_or_a_language_being_added_is_409(self):
        self.assertEqual([[409, [False, False]]] * 2, [[self.out[k][0][0], self.out[k][1]] for k in ("busy_job", "adding")])

    def test_one_that_does_not_fit_is_400_and_starts_nothing(self):
        self.assertEqual(([400] * 4, 0), ([r[0] for r in self.out["bad"]], self.out["none_kept"]))

    def test_without_the_voice_model_it_is_409(self):
        self.assertEqual(409, self.out["none"][0])

    def test_an_unknown_job_is_404(self):
        self.assertEqual([404, {"detail": "The server does not have this voice design job."}], self.out["unknown"])

    def test_both_routes_need_the_token(self):
        self.assertEqual([401, 401], self.out["no_token"])

    def test_the_last_50_that_ended_are_kept_and_all_that_run(self):
        self.assertEqual(["runs"] + [str(n) for n in range(10, 60)], self.out["pruned"])

    def test_no_error_holds_a_word_the_app_takes_for_an_unreachable_server(self):
        said = [day[how]["job"][1]["error"] for day, _ in self.days for how in ("crash", "told", "unsaved")]
        said += [day["unstarted"]["job"][1]["detail"] for day, _ in self.days] + [r[1]["detail"] for day, _ in self.days for r in day["busy"]]
        said += [r[1]["detail"] for r in (self.out["unknown"], self.out["none"], self.out["turn_taken"][0], self.out["busy_job"][0], *self.out["bad"])]
        self.assertEqual([], [(m, s) for s in said for m in APP_UNREACHABLE_MARKS if m in s.lower()])

    def old(self, what):
        return {new: self.out["old"][old][what] for old, new in voices.LEGACY_IDS.items()}

    def test_an_old_id_is_heard_as_the_voice_of_now(self):
        self.assertEqual([([200] * 4, 1)] * 2, list(zip(self.old("samples").values(), self.old("same_sample").values())))

    def test_an_old_id_is_the_same_narration(self):
        self.assertEqual([1] * 4, [len(set(ids)) for ids in (*self.old("ids").values(), *self.old("cast_ids").values())])

    def test_a_narration_is_written_down_with_the_id_of_now(self):
        self.assertEqual({new: {"Ann": new} for new in self.old("cast")}, self.old("cast"))

    def test_an_old_id_can_be_chosen_as_the_default(self):
        self.assertEqual({new: [200, {"lang": "it", "default": new, "label": voices.PRESETS[new]["label"]}] for new in self.old("chosen")},
                         self.old("chosen"))

    def test_a_default_saved_before_is_first_in_the_list_and_last_in_health(self):
        self.assertEqual({new: ([new, new], [new, True]) for new in self.old("first")},
                         {new: (first, self.old("last")[new]) for new, first in self.old("first").items()})

    def test_an_old_id_is_a_built_in_voice_that_cannot_be_deleted(self):
        self.assertEqual([400, 400], [r[0] for r in self.old("delete").values()])

    def test_an_unfinished_narration_that_has_an_old_id_needs_its_voice(self):
        self.assertEqual([[True, True]] * 2, list(self.old("reads").values()))

    def test_a_default_that_is_not_a_text_is_400(self):
        self.assertEqual(400, self.out["odd_default"])


@unittest.skipIf(importlib.util.find_spec("numpy") is None, "needs numpy")
class DesignTest(unittest.TestCase):
    """Which take tools/design_voice.py keeps, with a voice model that answers what it is told."""

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("design_voice", REPO / "tools" / "design_voice.py")
        cls.tool = importlib.util.module_from_spec(spec)
        with mock.patch.dict(os.environ):  # it sets where the models are
            spec.loader.exec_module(cls.tool)

    def take(self, noise_db, seconds=10.0):
        """A tone as loud as speech is next to its peaks, a pause every second, and noise of that loudness all through."""
        import numpy as np

        rate = self.tool.RATE
        t = np.arange(int(seconds * rate)) / rate
        tone = np.where(t % 1 < 0.7, 0.07 * np.sin(2 * np.pi * 150 * t), 0)
        tone[::rate] = 0.3
        return (tone + np.random.default_rng(1).normal(0, 10 ** (noise_db / 20), len(t))).astype(np.float32)

    def design(self, *takes, seed=7, denoised=lambda wav, sr: wav, **more):
        """[denoised]: what the hiss filter answers; as when there is no ffmpeg if not given."""
        model = mock.Mock()
        model.tts_model.sample_rate = self.tool.RATE
        model.generate.side_effect = takes
        self.seeds = mock.Mock()
        with mock.patch.dict(sys.modules, torch=self.seeds), mock.patch("builtins.print"), \
                mock.patch.object(self.tool, "denoise_hiss", side_effect=denoised) as self.denoise:
            return self.tool.design(model, "en", "a voice", seed, **more)

    def stages(self, *takes, denoised=lambda wav, sr: wav, argv=("--description=a voice",)):
        """The "stage: " lines of the whole program, and the description it designs."""
        said, made = [], {}
        model = mock.Mock()
        model.tts_model.sample_rate = self.tool.RATE
        model.generate.side_effect = lambda text: (made.update(text=text), said.append("MADE"), next(left))[2]
        left = iter(takes)
        voxcpm = mock.Mock()
        voxcpm.VoxCPM.from_pretrained.side_effect = lambda *a, **k: (said.append("LOADED"), model)[1]
        with mock.patch.dict(sys.modules, torch=mock.Mock(), voxcpm=voxcpm), \
                mock.patch("builtins.print", side_effect=lambda line, flush=False: said.append((line, flush))), \
                mock.patch.object(self.tool.languages, "snapshot"), mock.patch.object(self.tool, "save", side_effect=lambda *a: said.append("SAVED")), \
                mock.patch.object(self.tool, "denoise_hiss", side_effect=lambda *a: (said.append("CLEANED"), denoised(*a))[1]):
            self.tool.main(["en", "out.wav", *argv, "--seed", "7", "--max-tries", "2"])
        return [s if isinstance(s, str) else s[0] for s in said if isinstance(s, str) or (s[0].startswith("stage: ") and s[1])], made["text"]

    def test_each_stage_is_said_before_it_begins(self):
        self.assertEqual(["stage: loading", "LOADED", "stage: generating 1/2", "MADE", "stage: generating 2/2", "MADE", "stage: cleaning", "CLEANED",
                          "stage: saving", "SAVED"], self.stages(self.take(-50), self.take(-50))[0])

    def test_a_clean_take_has_no_stage_of_cleaning(self):
        self.assertEqual(["stage: loading", "LOADED", "stage: generating 1/2", "MADE", "stage: saving", "SAVED"], self.stages(self.take(-90))[0])

    def test_words_that_look_like_an_option_are_still_the_description(self):
        self.assertIn("(--seed=5, a voice)", self.stages(self.take(-90), argv=("--description=--seed=5, a voice",))[1])

    def test_the_noise_in_the_pauses_is_measured(self):
        self.assertAlmostEqual(-60, self.tool.pause_floor_db(self.take(-60), self.tool.RATE), delta=1)

    def pauses(self, *pauses):
        """Speech, and after each second of it a pause: (its seconds, the loudness of its noise)."""
        import numpy as np

        rate, noise = self.tool.RATE, np.random.default_rng(1)
        speech = 0.07 * np.sin(2 * np.pi * 150 * np.arange(rate) / rate)
        speech[0] = 0.3  # as loud next to its peaks as in take()
        parts = [speech]
        for seconds, db in pauses:
            parts += [noise.normal(0, 10 ** (db / 20), int(seconds * rate)), speech]
        return np.concatenate(parts).astype(np.float32)

    def test_one_silent_pause_does_not_hide_the_hiss_in_the_others(self):
        wav = self.pauses((0.5, -50), (0.5, -50), (1.5, -85), (0.5, -50), (0.5, -50))
        self.assertGreater(self.tool.pause_floor_db(wav, self.tool.RATE), -55)

    def test_a_clip_with_only_clean_pauses_is_clean(self):
        wav = self.pauses((0.5, -80), (0.5, -80), (1.5, -80), (0.5, -80), (0.5, -80))
        self.assertLessEqual(self.tool.pause_floor_db(wav, self.tool.RATE), -70)

    def test_one_pause_with_a_hiss_is_not_a_clean_take(self):
        one_hiss = self.pauses(*[(0.5, -90)] * 4, (0.5, -70), *[(0.5, -90)] * 2)
        self.assertEqual(8, self.design(one_hiss, self.take(-90))[1])

    def test_a_clip_of_silence_has_no_noise(self):
        import numpy as np

        self.assertEqual(-120.0, self.tool.pause_floor_db(np.zeros(self.tool.RATE), self.tool.RATE))

    def test_the_first_clean_take_is_kept(self):
        self.assertEqual(8, self.design(self.take(-50), self.take(-90), self.take(-95))[1])

    def test_each_take_has_the_next_seed(self):
        self.design(self.take(-50), self.take(-50), self.take(-90))
        self.assertEqual([7, 8, 9], [c.args[0] for c in self.seeds.manual_seed.call_args_list])

    def test_without_a_clean_take_the_quietest_is_kept(self):
        self.assertEqual(8, self.design(self.take(-45), self.take(-60), self.take(-50), max_tries=3)[1])

    def test_a_clean_take_of_the_wrong_length_is_not_enough(self):
        self.assertEqual(8, self.design(self.take(-90, 6.5), self.take(-50), max_tries=2)[1])

    def test_a_take_without_sound_is_made_again(self):
        self.assertEqual(8, self.design(self.take(-90) * 0, self.take(-90))[1])

    def test_no_take_that_reads_the_text_is_an_error(self):
        self.assertRaises(RuntimeError, self.design, *[self.take(-90, 2)] * 5)

    def test_a_kept_take_ends_in_silence(self):
        wav = self.design(self.take(-90))[0]
        self.assertEqual(0, abs(wav[-int(0.05 * self.tool.RATE):]).max())

    def test_a_clean_take_is_not_filtered(self):
        self.design(self.take(-90))
        self.denoise.assert_not_called()

    def test_a_clean_take_that_is_only_too_short_is_not_filtered(self):
        self.design(self.take(-90, 6.5), max_tries=1)
        self.denoise.assert_not_called()

    def test_without_a_clean_take_the_hiss_of_the_best_is_taken_out(self):
        clean = self.tool.finish(self.take(-90), self.tool.RATE)
        floor = self.design(self.take(-50), max_tries=1, denoised=lambda wav, sr: clean)[2]
        self.assertLess(floor, -80)

    def test_a_filtered_take_ends_in_silence(self):
        clean = self.take(-90)
        wav = self.design(self.take(-50), max_tries=1, denoised=lambda wav, sr: clean)[0]
        self.assertEqual(0, abs(wav[-int(0.05 * self.tool.RATE):]).max())

    def test_a_filter_that_does_not_help_is_not_used(self):
        worse = self.tool.finish(self.take(-45), self.tool.RATE)
        as_it_was = self.design(self.take(-60), max_tries=1)[2]
        self.assertEqual(as_it_was, self.design(self.take(-60), max_tries=1, denoised=lambda wav, sr: worse)[2])

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_the_filter_takes_the_hiss_out_of_the_pauses(self):
        noisy = self.take(-55)
        wav = self.tool.denoise_hiss(noisy, self.tool.RATE)
        self.assertLess(self.tool.pause_floor_db(wav, self.tool.RATE), self.tool.pause_floor_db(noisy, self.tool.RATE) - 10)

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_a_filtered_clip_is_as_long_as_before(self):
        noisy = self.take(-55)
        self.assertEqual(len(noisy), len(self.tool.denoise_hiss(noisy, self.tool.RATE)))

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_the_filter_does_not_move_or_cut_the_speech(self):
        import numpy as np

        noisy = self.take(-55)[:-self.tool.RATE // 2]  # ends in the middle of the tone
        wav = self.tool.denoise_hiss(noisy, self.tool.RATE)
        self.assertGreater(np.corrcoef(noisy[-2400:], wav[-2400:])[0, 1], 0.95)

    def test_without_ffmpeg_the_clip_stays_as_it_is(self):
        wav = self.take(-55)
        with mock.patch.object(self.tool.subprocess, "run", side_effect=FileNotFoundError):
            self.assertIs(wav, self.tool.denoise_hiss(wav, self.tool.RATE))

    def test_a_filter_that_fails_leaves_the_clip_as_it_is(self):
        wav = self.take(-55)
        with mock.patch.object(self.tool.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "ffmpeg")):
            self.assertIs(wav, self.tool.denoise_hiss(wav, self.tool.RATE))

    def test_a_filter_that_answers_nothing_leaves_the_clip_as_it_is(self):
        wav = self.take(-55)
        with mock.patch.object(self.tool.subprocess, "run", return_value=mock.Mock(stdout=b"")):
            self.assertIs(wav, self.tool.denoise_hiss(wav, self.tool.RATE))


if __name__ == "__main__":
    unittest.main()
