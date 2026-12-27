"""Keep the desktop and standalone AstrBot distributions in sync."""
import json
from pathlib import Path
import re
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from packaging_windows import build


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name).resolve()
        self.plugin = build.ROOT / build.PLUGIN

    def test_plugin_contents_and_privacy(self):
        icons = "angry annoyed confused embarrassed happy sad scared surprised".split()
        files = {"main.py", "emotion_label.py", "interactions.py", "_conf_schema.json", "metadata.yaml",
                 "README.md", "LICENSE"}
        files.update(f"emotion_icons/{name}.png" for name in icons)
        root = self.out / "source"
        for name in files:
            dest = root / build.PLUGIN / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.plugin / name, dest)
        for extra in ("local-settings.json", "settings.json", "connection.log", ".env", "emotion_icons/extra.png"):
            (root / build.PLUGIN / extra).write_bytes(b"private test data")
        with patch.object(build, "ROOT", root):
            package = build.build_plugin(self.out)
            with self.assertRaises(FileExistsError):
                build.build_plugin(self.out)
        with ZipFile(package) as archive:
            self.assertIsNone(archive.testzip())
            self.assertCountEqual(archive.namelist(), [f"{build.PLUGIN}/{name}" for name in files])
            for name in files:
                self.assertEqual(archive.read(f"{build.PLUGIN}/{name}"), (self.plugin / name).read_bytes())
        self.assertIn(package.name, (build.ROOT / "README.md").read_text(encoding="utf-8"))
        self.assertIn(package.name, (self.plugin / "README.md").read_text(encoding="utf-8"))

    def test_distribution_licenses(self):
        resources = set(build.resources())
        license_text = (build.ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertTrue(license_text.startswith("# PolyForm Noncommercial License 1.0.0"))
        self.assertIn("https://polyformproject.org/licenses/noncommercial/1.0.0", license_text)
        self.assertIn("## Noncommercial Purposes", license_text)
        self.assertEqual((self.plugin / "LICENSE").read_text(encoding="utf-8"), license_text)
        for path in (build.ROOT / "LICENSE", self.plugin / "LICENSE", build.ROOT / "docs/art-license.md"):
            self.assertIn(path, resources)
        for folder in (build.ROOT, self.plugin):
            guide = (folder / "README.md").read_text(encoding="utf-8")
            self.assertIn("[PolyForm Noncommercial 1.0.0](LICENSE)", guide)
            self.assertIn("非商业使用", guide)
            self.assertIn("CC BY-NC-SA 4.0", guide)
            self.assertIn("ZipZipPipe", guide)

    def test_preview_points_to_the_installed_launcher(self):
        import ui_panels

        panel = Mock(access=None, active_mode=None, next_mode=None, mode_buttons={})
        for frozen, launcher in [(True, "Xiaoke.exe"), (False, "Start-Live.vbs")]:
            with patch("sys.frozen", frozen, create=True), patch.object(ui_panels, "show_error") as error:
                ui_panels.SettingsPanel.set_access_draft(panel, None)
                hint = panel.sheet.itemconfigure.call_args.kwargs["text"]
                self.assertIn(launcher, hint)
                ui_panels.SettingsPanel.choose_mode(panel, "astrbot")
                error.assert_called_once_with("离线预览", hint, parent=panel)

    def test_icon_manifest_rejects_invalid_entries(self):
        listing = self.out / "assets.txt"
        entries = [p for p in build.ASSET_LIST.read_text(encoding="utf-8").splitlines()
                   if p.startswith(build.ICON_PREFIX)]
        for changed in (entries[:-1], entries + [entries[0]],
                        entries[:-1] + [build.ICON_PREFIX + "extra.png"],
                        entries[:-1] + [build.ICON_PREFIX + "../extra.png"]):
            with self.subTest(entries=changed), patch.object(build, "ASSET_LIST", listing):
                listing.write_text("\n".join(changed), encoding="utf-8")
                with self.assertRaises(ValueError):
                    build.build_plugin(self.out)
        self.assertFalse(list(self.out.glob("*.zip")))

    def test_plugin_guide_covers_config(self):
        guide = (self.plugin / "README.md").read_text(encoding="utf-8")
        schema = json.loads((self.plugin / "_conf_schema.json").read_bytes())
        fields = re.findall(r"^\| `(\w+)` \|", guide, re.MULTILINE)
        self.assertCountEqual(fields, schema.keys())
        for name, definition in schema.items():
            row = next(line for line in guide.splitlines() if line.startswith(f"| `{name}` |"))
            for value in [definition["default"], *definition.get("options", [])]:
                if value != "":
                    self.assertIn(f"`{value}`", row)

    def test_desktop_guide_resources(self):
        items = list(build.resources())
        self.assertEqual(len(items), len(set(items)))
        docs = [build.ROOT / "README.md", self.plugin / "README.md", *(build.ROOT / "docs").glob("*.md")]
        for doc in docs:
            self.assertIn(doc, items)
            dest = self.out / doc.relative_to(build.ROOT)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(doc, dest)
        build.portable_docs(self.out)
        bundled = {self.out / path.relative_to(build.ROOT) for path in items}
        for doc in self.out.rglob("*.md"):
            contents = doc.read_text(encoding="utf-8")
            for link in re.findall(r'(?:\]\(|<img src=")([^"\s)]+)', contents):
                if link.startswith(("#", "https://", "http://")):
                    continue
                target = (doc.parent / link.partition("#")[0]).resolve()
                self.assertTrue(target in bundled, f"{doc.name}: {link}")
                if doc.parent.name == build.PLUGIN:
                    self.assertTrue(target.is_relative_to(doc.parent))


if __name__ == "__main__":
    unittest.main()
