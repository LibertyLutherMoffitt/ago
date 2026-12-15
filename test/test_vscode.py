"""`ago vscode` packaging and the extension smoke test."""

import json
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from src.AgoVSCode import build_vsix, install_unpacked

ROOT = Path(__file__).parent.parent.resolve()


def test_build_vsix(tmp_path):
    out = build_vsix(ROOT / "vscode_ext", tmp_path / "ago.vsix", "ago-test-cmd")
    with zipfile.ZipFile(out) as z:
        names = set(z.namelist())
        assert {"extension.vsixmanifest", "[Content_Types].xml", "extension/package.json",
                "extension/extension.js", "extension/syntaxes/ago.tmLanguage.json"} <= names
        assert not any(n.startswith("extension/test/") for n in names)
        pkg = json.loads(z.read("extension/package.json"))
    assert pkg["contributes"]["configuration"]["properties"]["ago.command"]["default"] == "ago-test-cmd"


def test_install_unpacked(tmp_path):
    dest = install_unpacked(ROOT / "vscode_ext", tmp_path, "ago")
    assert (dest / "extension.js").exists()
    assert dest.name.startswith("ago-dev.ago-lang-")


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_extension_smoke():
    r = subprocess.run(["node", str(ROOT / "vscode_ext" / "test" / "extension.test.js")],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr + r.stdout
