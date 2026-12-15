"""
`ago vscode`: install the bundled VS Code extension (vscode_ext/).

Builds a .vsix in pure Python (it is a zip with a manifest) and installs it
with the editor's CLI (`code`, `code-insiders`, `codium`, `cursor`).  When no
CLI is on PATH, the extension is copied unpacked into the editor's
extensions folder, which VS Code also picks up on its next start.

The installed extension's default `ago.command` is set to however this
compiler was invoked, so diagnostics work even when `ago` isn't on PATH.
"""

from __future__ import annotations

import argparse
import json
import shlex
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

EDITORS = {
    # cli name: unpacked extensions dir (fallback)
    "code": "~/.vscode/extensions",
    "code-insiders": "~/.vscode-insiders/extensions",
    "codium": "~/.vscode-oss/extensions",
    "cursor": "~/.cursor/extensions",
}

SKIP = {".vscodeignore", "node_modules", ".git", "test"}


def _ago_command(home: Path) -> str:
    """How the editor should invoke this compiler."""
    found = shutil.which("ago")
    if found:
        return "ago"
    main_py = home / "main.py"
    return f"{shlex.quote(sys.executable)} {shlex.quote(str(main_py))}"


def _manifest(pkg: dict) -> str:
    ident = escape(pkg["name"])
    publisher = escape(pkg["publisher"])
    version = escape(pkg["version"])
    name = escape(pkg.get("displayName", pkg["name"]))
    desc = escape(pkg.get("description", ""))
    engine = escape(pkg["engines"]["vscode"])
    icon = escape(pkg["icon"]) if pkg.get("icon") else ""
    return f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011">
  <Metadata>
    <Identity Language="en-US" Id="{ident}" Version="{version}" Publisher="{publisher}" />
    <DisplayName>{name}</DisplayName>
    <Description xml:space="preserve">{desc}</Description>
    <Categories>Programming Languages</Categories>
    <Properties>
      <Property Id="Microsoft.VisualStudio.Code.Engine" Value="{engine}" />
      <Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value="workspace" />
    </Properties>{f"""
    <Icon>extension/{icon}</Icon>""" if icon else ""}
  </Metadata>
  <Installation>
    <InstallationTarget Id="Microsoft.VisualStudio.Code" />
  </Installation>
  <Dependencies />
  <Assets>
    <Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true" />{f"""
    <Asset Type="Microsoft.VisualStudio.Services.Icons.Default" Path="extension/{icon}" Addressable="true" />""" if icon else ""}
  </Assets>
</PackageManifest>
"""


CONTENT_TYPES = """<?xml version="1.0" encoding="utf-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension=".json" ContentType="application/json" />
  <Default Extension=".js" ContentType="application/javascript" />
  <Default Extension=".md" ContentType="text/markdown" />
  <Default Extension=".png" ContentType="image/png" />
  <Default Extension=".svg" ContentType="image/svg+xml" />
  <Default Extension=".vsixmanifest" ContentType="text/xml" />
</Types>
"""


def _files(src: Path):
    for p in sorted(src.rglob("*")):
        if p.is_file() and not (set(p.relative_to(src).parts) & SKIP):
            yield p


def _package_json(src: Path, ago_cmd: str) -> dict:
    pkg = json.loads((src / "package.json").read_text())
    props = pkg["contributes"]["configuration"]["properties"]
    props["ago.command"]["default"] = ago_cmd
    return pkg


def build_vsix(src: Path, out: Path, ago_cmd: str) -> Path:
    pkg = _package_json(src, ago_cmd)
    out.parent.mkdir(parents=True, exist_ok=True)
    def add(z: zipfile.ZipFile, name: str, data) -> None:
        # Fixed timestamp: the Nix store dates every file 1970, which ZIP
        # cannot represent (and a fixed date makes the package reproducible).
        info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        z.writestr(info, data)

    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        add(z, "[Content_Types].xml", CONTENT_TYPES)
        add(z, "extension.vsixmanifest", _manifest(pkg))
        for f in _files(src):
            rel = f.relative_to(src).as_posix()
            if rel == "package.json":
                add(z, "extension/package.json", json.dumps(pkg, indent=2))
            else:
                add(z, f"extension/{rel}", f.read_bytes())
    return out


def install_unpacked(src: Path, ext_dir: Path, ago_cmd: str) -> Path:
    pkg = _package_json(src, ago_cmd)
    dest = ext_dir / f"{pkg['publisher']}.{pkg['name']}-{pkg['version']}"
    # remove older copies of this extension
    if ext_dir.exists():
        for old in ext_dir.glob(f"{pkg['publisher']}.{pkg['name']}-*"):
            shutil.rmtree(old, ignore_errors=True)
    for f in _files(src):
        target = dest / f.relative_to(src)
        target.parent.mkdir(parents=True, exist_ok=True)
        # copy contents only: store files are read-only and dated 1970
        shutil.copyfile(f, target)
    (dest / "package.json").write_text(json.dumps(pkg, indent=2))
    return dest


def main(argv: list[str], home: Path, cache: Path) -> int:
    ap = argparse.ArgumentParser(
        prog="ago vscode", description="Install the Ago extension for VS Code."
    )
    ap.add_argument("--editor", choices=sorted(EDITORS), help="editor CLI to use (default: first found)")
    ap.add_argument("--vsix", metavar="PATH", help="only build the .vsix at PATH, don't install")
    ap.add_argument("--uninstall", action="store_true", help="remove the extension")
    args = ap.parse_args(argv)

    src = home / "vscode_ext"
    if not (src / "package.json").exists():
        print(f"error: extension sources not found in {src}", file=sys.stderr)
        return 1
    pkg = json.loads((src / "package.json").read_text())
    ext_id = f"{pkg['publisher']}.{pkg['name']}"
    ago_cmd = _ago_command(home)

    if args.vsix:
        out = build_vsix(src, Path(args.vsix).resolve(), ago_cmd)
        print(f"built {out}")
        return 0

    editors = [args.editor] if args.editor else list(EDITORS)
    cli = next((e for e in editors if shutil.which(e)), None)

    if args.uninstall:
        if cli:
            r = subprocess.run([cli, "--uninstall-extension", ext_id])
            return r.returncode
        for e in editors:
            for old in Path(EDITORS[e]).expanduser().glob(f"{ext_id}-*"):
                shutil.rmtree(old, ignore_errors=True)
                print(f"removed {old}")
        return 0

    if cli:
        vsix = build_vsix(src, cache / f"{ext_id}-{pkg['version']}.vsix", ago_cmd)
        r = subprocess.run([cli, "--install-extension", str(vsix), "--force"])
        if r.returncode == 0:
            print(f"installed {ext_id} {pkg['version']} into {cli} (ago.command = {ago_cmd})")
            print("reload the editor window to activate it")
        return r.returncode

    editor = args.editor or "code"
    dest = install_unpacked(src, Path(EDITORS[editor]).expanduser(), ago_cmd)
    print(f"no `{editor}` command on PATH; copied the extension to {dest}")
    print("restart VS Code to load it (or use `ago vscode --vsix ago.vsix` and install that)")
    return 0
