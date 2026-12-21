"""The installer's file names: Luccica-Server-Setup.exe, and a copy under the old name Raccontami-Server-Setup.exe
so links to it keep working. The workflow can only run on GitHub, so these read its files."""

import importlib.util
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WORKFLOW = (REPO / ".github" / "workflows" / "installer.yml").read_text(encoding="utf-8")
NEW, OLD = "Luccica-Server-Setup.exe", "Raccontami-Server-Setup.exe"


def env(name: str) -> str:
    return re.search(rf"^  {name}: (\S+)", WORKFLOW, re.M).group(1)


def uploads() -> list[str]:
    """The paths of every upload-artifact step, in order."""
    steps = WORKFLOW.split("uses: actions/upload-artifact@v4")[1:]
    return [re.search(r"path: (\|\n(?:\s+\S.*\n)+|.+)", step).group(1) for step in steps]


class NamesTest(unittest.TestCase):
    def test_inno_setup_writes_the_new_name(self):
        iss = (REPO / "installer" / "raccontami.iss").read_text(encoding="utf-8")
        self.assertEqual(NEW, re.search(r"^OutputBaseFilename=(\S+)", iss, re.M).group(1) + ".exe")

    def test_the_workflow_builds_the_new_name(self):
        self.assertEqual(NEW, env("INSTALLER"))

    def test_the_workflow_keeps_the_old_name(self):
        self.assertEqual(OLD, env("OLD_INSTALLER"))

    def test_the_unsigned_downloads_have_both_names(self):
        paths = "\n".join(p for p in uploads() if "installer/output/" in p)
        self.assertEqual(["INSTALLER", "OLD_INSTALLER"], re.findall(r"\$\{\{ env\.(\w+) \}\}", paths))

    def test_the_signed_download_has_both_names(self):
        signed = next(p for p in uploads() if "installer/signed/" in p)
        self.assertEqual(["INSTALLER", "OLD_INSTALLER"], re.findall(r"\$\{\{ env\.(\w+) \}\}", signed))

    def test_the_old_name_is_copied_from_the_signed_file(self):
        check = WORKFLOW.index("Get-AuthenticodeSignature $exe")
        self.assertGreater(WORKFLOW.index(r"Copy-Item $exe installer\signed\$env:OLD_INSTALLER"), check)

    def test_signpath_signs_the_new_name(self):
        xml = (REPO / "installer" / "signpath-artifact-configuration.xml").read_text(encoding="utf-8")
        self.assertEqual([NEW], re.findall(r'<pe-file path="([^"]+)"', xml))

    def test_the_readme_links_the_new_name(self):
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"/releases/download/installer/{NEW}", readme)


class NoWindowShortcutTest(unittest.TestCase):
    """The shortcut in the server's folder that starts it without a window: one name from the installer and from
    install-windows.ps1, which stays ASCII (Windows PowerShell reads it as ANSI) and so spells the accent as a code."""

    SCRIPT = (REPO / "install" / "install-windows.ps1").read_bytes()
    ISS = (REPO / "installer" / "raccontami.iss").read_text(encoding="utf-8")

    def name_in_the_script(self) -> str:
        spelled = re.search(r'^\$hiddenName = "(.+)"', self.SCRIPT.decode("ascii"), re.M).group(1)
        return re.sub(r"\$\(\[char\]0x([0-9A-F]+)\)", lambda m: chr(int(m.group(1), 16)), spelled)

    def test_the_script_is_ascii(self):
        self.assertEqual([], [b for b in self.SCRIPT if b > 127])

    def test_the_script_and_the_installer_give_the_same_name(self):
        self.assertIn('Name: "{app}\\' + self.name_in_the_script().removesuffix(".lnk") + '";', self.ISS)

    def test_the_new_name(self):
        self.assertEqual("Lùccica server (no window).lnk", self.name_in_the_script())

    def test_the_script_removes_the_old_name_the_installer_removes(self):
        old = re.search(r'^\$hiddenOldName = "([^"]+)"', self.SCRIPT.decode("ascii"), re.M).group(1)
        self.assertIn('Type: files; Name: "{app}\\' + old + '"', self.ISS)


@unittest.skipIf(importlib.util.find_spec("yaml") is None, "reading the workflow needs PyYAML")
class WorkflowTest(unittest.TestCase):
    def test_the_workflow_is_valid_yaml_with_its_steps(self):
        import yaml

        steps = yaml.safe_load(WORKFLOW)["jobs"]["build"]["steps"]
        self.assertIn("The old name, a copy of the same file", [s.get("name") for s in steps])


if __name__ == "__main__":
    unittest.main()
