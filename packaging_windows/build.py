"""Build a new portable Windows folder without copying local settings."""
import argparse
from importlib import metadata
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]
ASSET_LIST = ROOT / "packaging_windows" / "asset-paths.txt"
PLUGIN = "astrbot_plugin_claude_pet"
PLUGIN_FILES = ("_conf_schema.json", "metadata.yaml", "main.py", "interactions.py", "emotion_label.py",
                "README.md", "LICENSE")
ICON_PREFIX = f"{PLUGIN}/emotion_icons/"


def plugin_paths():
    for name in PLUGIN_FILES:
        yield ROOT / PLUGIN / name
    icons = [name for name in ASSET_LIST.read_text(encoding="utf-8").splitlines() if name.startswith(ICON_PREFIX)]
    moods = ("angry", "annoyed", "confused", "embarrassed", "happy", "sad", "scared", "surprised")
    if sorted(icons) != sorted(f"{ICON_PREFIX}{mood}.png" for mood in moods):
        raise ValueError("Expected eight distinct plugin icons in the asset list")
    for name in icons:
        yield ROOT / name


def build_plugin(output):
    """Package only the reviewed plugin files. Never enumerate a live plugin directory."""
    paths = list(plugin_paths())
    for path in paths:
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError(f"Unexpected plugin path: {path.name}")
    metadata_text = (ROOT / PLUGIN / "metadata.yaml").read_text(encoding="utf-8")
    version = re.search(r"^version: (v\d+\.\d+\.\d+)$", metadata_text, re.MULTILINE)
    if not version or f"name: {PLUGIN}" not in metadata_text.splitlines():
        raise ValueError("Check the plugin name and version in metadata.yaml")
    target = output / f"{PLUGIN}-{version[1]}.zip"
    with zipfile.ZipFile(target, "x") as archive:
        for path in paths:
            entry = zipfile.ZipInfo(path.relative_to(ROOT).as_posix())
            entry.create_system = 0
            entry.external_attr = 32
            archive.writestr(entry, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    return target


def resources():
    for name in ("behaviors.json", "agent_link.py", "agent_client.py", "agy_interaction.py", "connection_probe.py",
                 "README.md", "LICENSE", "docs/art-license.md", "docs/windows-exe.md", "docs/agent-v1.md",
                 "docs/frontend-v1.md", "docs/frontend-v1.openapi.json",
                 "docs/connection-diagnostics.md", "docs/conversation.md", "docs/napcat-monitor.md",
                 "docs/usage.md", "docs/animation.md"):
        yield ROOT / name
    yield from plugin_paths()
    # Never sweep an installed directory for new files. Review additions explicitly.
    seen = set()
    for name in ASSET_LIST.read_text(encoding="utf-8").splitlines():
        if name.startswith(ICON_PREFIX):  # Already checked and included by plugin_paths.
            continue
        path = Path(name)
        if (path.drive or path.root or ".." in path.parts or name != path.as_posix()
                or name.casefold() in seen or not name.startswith((
                    "art/", "napcat_alert/portraits/"))
                or path.suffix not in {".png", ".webp", ".bmp", ".ico", ".json"}
                or (path.suffix == ".json" and name != "art/preview/motions.json"
                    and not name.endswith("/mouth_patches/frames.json"))):
            raise ValueError(f"Invalid asset path: {name!r}")
        seen.add(name.casefold())
        yield ROOT / path


def portable_docs(folder):
    # Retain links to bundled helpers. Other module references belong to the source archive.
    for doc in [folder / "README.md", *(folder / "docs").glob("*.md")]:
        def local_link(match):
            label, target = match.groups()
            if (doc.parent / target).is_file():
                return match[0]
            return f"{label}（源码 `{target.removeprefix('../')}`）"
        content = re.sub(r"\[([^\]\n]+)\]\(((?:\.\./)?[\w./-]+\.py)\)",
                         local_link, doc.read_text(encoding="utf-8"))
        doc.write_text(content, encoding="utf-8")


def verify(folder):
    host = folder / "XiaokeAgent.exe"
    def run(args, data):
        return subprocess.run([host, *args], input=json.dumps(data).encode()+b"\n",
                              capture_output=True, cwd=folder, timeout=20, check=True).stdout

    subprocess.run([host, "--self-test"], check=True, timeout=30)
    flags = ["-I", "-S", "-B"]
    if json.loads(run([*flags, folder / "agent_link.py", "--xiaoke-link", "claude"], {})) != {}:
        raise RuntimeError("Claude hook failed")
    result = json.loads(run([*flags, folder / "agy_interaction.py"], {"id": 1, "method": "tools/list"}))
    if not result["result"]["tools"]:
        raise RuntimeError("AGY tools unavailable")
    result = subprocess.run([host, folder / "agent_client.py", "--check"], capture_output=True, timeout=15)
    if result.returncode != 1 or json.loads(result.stdout).get("status") != "check_input_or_connection":
        raise RuntimeError("Unexpected client response without configuration")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path, help="New, empty output folder")
    parser.add_argument("--plugin-only", action="store_true", help="Build just the AstrBot plugin ZIP")
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists() or output.is_relative_to(ROOT / "art") or output.is_relative_to(ROOT / PLUGIN):
        parser.error("Choose a new directory outside art and the plugin folder")
    if not args.plugin_only and sys.platform != "win32":
        parser.error("Use Windows for the desktop build")
    output.mkdir(parents=True)
    if args.plugin_only:
        print(build_plugin(output))
        return
    with tempfile.TemporaryDirectory(prefix="xiaoke-build-") as temp:
        work = Path(temp)
        subprocess.run([sys.executable, "-B", "-m", "PyInstaller", "--log-level", "WARN",
                        "--workpath", work / "work", "--distpath", output,
                        ROOT / "packaging_windows" / "Xiaoke.spec"], cwd=ROOT,
                       env=dict(os.environ, PYINSTALLER_CONFIG_DIR=str(work / "cache")), check=True)
    folder = output / "Xiaoke"
    for source in resources():
        if source.resolve(strict=True) != source or source.name in {
                "local-settings.json", "display-settings.json", "napcat-monitor.json", "settings.json"}:
            raise ValueError(f"Unexpected resource {source.name}")
        target = folder / source.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    portable_docs(folder)
    print(build_plugin(folder))
    licenses = folder / "licenses"
    licenses.mkdir(exist_ok=True)
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", licenses / "Python.txt")
    for name in ("Pillow", "PyInstaller"):
        package = metadata.distribution(name)
        for file in package.files or ():
            if file.name.upper() in ("LICENSE", "LICENSE.TXT", "COPYING.TXT", "COPYING"):
                shutil.copyfile(package.locate_file(file), licenses / (name + "-" + file.name))
    verify(folder)
    print(folder / "Xiaoke.exe")


if __name__ == "__main__":
    main()
