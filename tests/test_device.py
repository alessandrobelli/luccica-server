"""What the models run on (device.py), with a stand-in for PyTorch: these also run where it is not installed."""

import importlib.util
import sys
import types
import unittest
from unittest import mock

from raccontami_sync import device


class FakeTorch(types.ModuleType):
    """As much of torch as device.py asks for."""

    def __init__(self, cuda=False, mps=False, cards=1, broken=False):
        super().__init__("torch")
        self.emptied = []

        def properties(_index):
            if broken:
                raise RuntimeError("Found no NVIDIA driver on your system")
            return types.SimpleNamespace(name="NVIDIA Test 16", total_memory=16 * 1024 ** 3,
                                         multi_processor_count=84, major=12, minor=0)

        self.cuda = types.SimpleNamespace(is_available=lambda: cuda, device_count=lambda: cards,
                                          get_device_properties=properties,
                                          empty_cache=lambda: self.emptied.append("cuda"))
        self.backends = types.SimpleNamespace(mps=types.SimpleNamespace(is_available=lambda: mps))
        self.mps = types.SimpleNamespace(empty_cache=lambda: self.emptied.append("mps"))


def torch_with(**what):
    return mock.patch.dict(sys.modules, {"torch": FakeTorch(**what)})


class PickTest(unittest.TestCase):
    def test_auto_takes_the_nvidia_card_first(self):
        with torch_with(cuda=True, mps=True):
            self.assertEqual("cuda", device.pick({}))

    def test_auto_takes_the_apple_card_without_an_nvidia_one(self):
        with torch_with(mps=True):
            self.assertEqual("mps", device.pick({}))

    def test_auto_takes_the_processor_without_a_card(self):
        with torch_with():
            self.assertEqual("cpu", device.pick({"RACCONTAMI_DEVICE": "auto"}))

    def test_an_older_torch_without_mps_is_no_error(self):
        with torch_with():
            del sys.modules["torch"].backends
            self.assertEqual("cpu", device.pick({}))

    def test_the_setting_wins_over_the_card_there_is(self):
        with torch_with(cuda=True):
            self.assertEqual("cpu", device.pick({"RACCONTAMI_DEVICE": " CPU "}))

    def test_a_card_asked_for_by_name_is_taken_at_its_word(self):
        with torch_with():
            self.assertEqual(["cuda", "mps"], [device.pick({"RACCONTAMI_DEVICE": d}) for d in ("cuda", "mps")])

    def test_a_typo_is_refused_with_the_choices(self):
        with self.assertRaisesRegex(ValueError, "auto, cuda, mps, cpu"):
            device.pick({"RACCONTAMI_DEVICE": "gpu"})


class PrecisionTest(unittest.TestCase):
    def test_half_precision_is_only_for_nvidia_cards(self):
        self.assertEqual({"cuda": True, "mps": False, "cpu": False}, {d: device.use_fp16(d) for d in ("cuda", "mps", "cpu")})

    def test_whisper_runs_on_the_processor_of_a_mac(self):
        self.assertEqual({"cuda": "cuda", "mps": "cpu", "cpu": "cpu"}, {d: device.for_whisper(d) for d in ("cuda", "mps", "cpu")})


class Scores:
    def __init__(self, where):
        self.device = types.SimpleNamespace(type=where)

    def cpu(self):
        return Scores("cpu")


class AlignEmissionsTest(unittest.TestCase):
    def test_the_scores_leave_an_apple_card(self):
        self.assertEqual("cpu", device.align_emissions(Scores("mps")).device.type)

    def test_they_stay_on_an_nvidia_card(self):
        em = Scores("cuda")
        self.assertIs(em, device.align_emissions(em))

    def test_they_stay_on_the_processor(self):
        em = Scores("cpu")
        self.assertIs(em, device.align_emissions(em))


class EmptyCacheTest(unittest.TestCase):
    def emptied(self, dev):
        with torch_with(cuda=True, mps=True):
            device.empty_cache(dev)
            return sys.modules["torch"].emptied

    def test_each_card_empties_its_own(self):
        self.assertEqual([["cuda"], ["mps"]], [self.emptied("cuda"), self.emptied("mps")])

    def test_the_processor_has_nothing_to_empty(self):
        self.assertEqual([], self.emptied("cpu"))

    def test_the_processor_does_not_even_need_torch(self):
        with mock.patch.dict(sys.modules, {"torch": None}):  # importing it would raise
            self.assertIsNone(device.empty_cache("cpu"))

    def test_a_torch_without_the_apple_function_is_no_error(self):
        with torch_with(mps=True):
            del sys.modules["torch"].mps
            self.assertIsNone(device.empty_cache("mps"))


class CardTest(unittest.TestCase):
    def test_the_nvidia_card_has_a_name_and_memory(self):
        with torch_with(cuda=True):
            self.assertEqual(("NVIDIA Test 16", 16.0), (device.gpu_name("cuda"), device.vram_gb("cuda")))

    def test_the_processor_has_neither_even_beside_a_card(self):
        with torch_with(cuda=True):
            self.assertEqual((None, None), (device.gpu_name("cpu"), device.vram_gb("cpu")))

    def test_a_hidden_card_is_no_card(self):
        with torch_with(cuda=True, cards=0):
            self.assertIsNone(device.gpu_name("cuda"))

    def test_a_broken_driver_is_no_card(self):
        with torch_with(cuda=True, broken=True):
            self.assertIsNone(device.gpu_name("cuda"))

    def test_an_apple_card_has_a_name_and_no_memory_of_its_own(self):
        with torch_with(mps=True):
            self.assertEqual(("Apple GPU", None), (device.gpu_name("mps"), device.vram_gb("mps")))

    def test_the_estimates_know_nothing_about_a_processor(self):
        self.assertEqual({"gpu": None, "vramGb": None, "smCount": None, "computeCap": None}, device.hardware("cpu"))

    def test_the_estimates_know_the_nvidia_card(self):
        with torch_with(cuda=True):
            self.assertEqual({"gpu": "NVIDIA Test 16", "vramGb": 16.0, "smCount": 84, "computeCap": "12.0"}, device.hardware("cuda"))


@unittest.skipUnless(importlib.util.find_spec("numpy"), "narration needs the server's Python environment (missing: numpy)")
class VoiceModelTest(unittest.TestCase):
    """The narration worker, with stand-ins for the voice models: none is loaded."""

    def setUp(self):
        self.asked = {}

    def _modules(self, **more):
        test = self

        class VoxCPM:
            tts_model = types.SimpleNamespace(sample_rate=48000)

            @classmethod
            def from_pretrained(cls, _path, **options):
                test.asked = options
                return cls()

            def generate(self, **_):
                return [0.0]

        return {"voxcpm": types.SimpleNamespace(VoxCPM=VoxCPM), "device": device,
                "languages": types.SimpleNamespace(snapshot=lambda name: name), **more}

    def _load(self, voice, cfg, chosen, **modules):
        from raccontami_sync import narrate_worker

        with torch_with(cuda=True), mock.patch.dict(sys.modules, self._modules(**modules)), \
                mock.patch.dict("os.environ", {"RACCONTAMI_DEVICE": chosen}):
            sys.modules["torch"].float32 = "float32"
            return getattr(narrate_worker, voice)(cfg)

    def test_voxcpm2_is_compiled_on_an_nvidia_card(self):
        self._load("VoxCPM2Voice", {"voice": "ref.wav"}, "auto")
        self.assertEqual({"device": "cuda", "optimize": True}, {k: self.asked[k] for k in ("device", "optimize")})

    def test_voxcpm2_is_not_compiled_on_the_processor_even_beside_a_card(self):
        self._load("VoxCPM2Voice", {"voice": "ref.wav"}, "cpu")
        self.assertEqual({"device": "cpu", "optimize": False}, {k: self.asked[k] for k in ("device", "optimize")})

    def _qwen(self, name):
        test = self

        class Model:
            @classmethod
            def from_pretrained(cls, _path, **options):
                test.asked = {"model": name, **options}
                return cls()

            def generate_custom_voice(self, **_):
                import numpy as np

                return [np.zeros(10)], 24000

        return Model

    def _both_qwens(self):
        return {"faster_qwen3_tts": types.SimpleNamespace(FasterQwen3TTS=self._qwen("fast")),
                "qwen_tts": types.SimpleNamespace(Qwen3TTSModel=self._qwen("standard"))}

    def test_qwen_uses_its_fast_version_on_an_nvidia_card(self):
        self._load("QwenVoice", {"speaker": "a", "language": "English"}, "cuda", **self._both_qwens())
        self.assertEqual({"model": "fast"}, self.asked)

    def test_qwen_uses_its_standard_version_on_the_processor(self):
        self._load("QwenVoice", {"speaker": "a", "language": "English"}, "cpu", **self._both_qwens())
        self.assertEqual({"model": "standard", "device_map": "cpu", "torch_dtype": "float32"}, self.asked)

    def test_qwen_without_its_standard_version_says_what_it_needs(self):
        with self.assertRaisesRegex(RuntimeError, "needs an NVIDIA graphics card"):
            self._load("QwenVoice", {"speaker": "a", "language": "English"}, "cpu", qwen_tts=None)


if __name__ == "__main__":
    unittest.main()
