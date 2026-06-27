#!/usr/bin/env python3
"""Package the bundled VS Code extension into a .vsix without Node/vsce.

The extension source lives in vspdb/vscode_extension/ (it ships inside the pip
package and is auto-installed by `python -m vspdb`). This script also builds a
standalone .vsix for publishing to the VS Code Marketplace / Open VSX.

A .vsix is an OPC (zip) package containing, at the root:
  - extension.vsixmanifest   (XML describing the extension)
  - [Content_Types].xml      (MIME types for the contained files)
  - extension/               (the actual extension files)

Usage:  python make_vsix.py     # writes dist/<name>-<version>.vsix
"""
import json
import os
import zipfile
from xml.sax.saxutils import escape

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "vspdb", "vscode_extension")
OUTDIR = os.path.join(ROOT, "dist")
PAYLOAD = ["package.json", "extension.js", "README.md"]

CONTENT_TYPES = """<?xml version="1.0" encoding="utf-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="json" ContentType="application/json"/>
  <Default Extension="js" ContentType="application/javascript"/>
  <Default Extension="md" ContentType="text/markdown"/>
  <Default Extension="vsixmanifest" ContentType="text/xml"/>
</Types>
"""


def manifest(pkg):
    repo = (pkg.get("repository") or {}).get("url", "")
    return f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011" xmlns:d="http://schemas.microsoft.com/developer/vsx-schema-design/2011">
  <Metadata>
    <Identity Language="en-US" Id="{escape(pkg['name'])}" Version="{escape(pkg['version'])}" Publisher="{escape(pkg['publisher'])}" />
    <DisplayName>{escape(pkg.get('displayName', pkg['name']))}</DisplayName>
    <Description xml:space="preserve">{escape(pkg.get('description', ''))}</Description>
    <Tags>{escape(','.join(pkg.get('keywords', [])))}</Tags>
    <Categories>{escape(','.join(pkg.get('categories', ['Other'])))}</Categories>
    <GalleryFlags>Public</GalleryFlags>
    <Properties>
      <Property Id="Microsoft.VisualStudio.Code.Engine" Value="{escape(pkg.get('engines', {}).get('vscode', '^1.60.0'))}" />
      <Property Id="Microsoft.VisualStudio.Code.ExtensionDependencies" Value="" />
      <Property Id="Microsoft.VisualStudio.Code.ExtensionPack" Value="" />
      <Property Id="Microsoft.VisualStudio.Services.Links.Source" Value="{escape(repo)}" />
    </Properties>
  </Metadata>
  <Installation>
    <InstallationTarget Id="Microsoft.VisualStudio.Code" />
  </Installation>
  <Dependencies/>
  <Assets>
    <Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true" />
    <Asset Type="Microsoft.VisualStudio.Services.Content.Details" Path="extension/README.md" Addressable="true" />
  </Assets>
</PackageManifest>
"""


def main():
    with open(os.path.join(SRC, "package.json")) as f:
        pkg = json.load(f)
    os.makedirs(OUTDIR, exist_ok=True)
    out = os.path.join(OUTDIR, f"{pkg['name']}-{pkg['version']}.vsix")

    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("extension.vsixmanifest", manifest(pkg))
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        for name in PAYLOAD:
            path = os.path.join(SRC, name)
            if os.path.exists(path):
                z.write(path, f"extension/{name}")

    print(f"wrote {out}")
    print("install locally with:  code --install-extension", out)


if __name__ == "__main__":
    main()
