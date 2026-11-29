#!/usr/bin/env python3
"""Build the static, server-less demo site (for GitHub Pages) into ./site.

    python scripts/build_site.py            # then: python -m http.server -d site 8080

The site reuses the real form and dashboard from leadflow/web/static and the
real leadflow package (bundled into site/bundle.json). demo/demo.js runs it
in the browser with Pyodide and answers the pages' /api/ calls locally.
"""
import argparse
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "site")
STATIC = os.path.join(ROOT, "leadflow", "web", "static")


def rewrite_html(text):
    text = text.replace('href="/static/app.css">', 'href="app.css">\n  <link rel="stylesheet" href="demo.css">')
    text = text.replace('<script src="/static/', '<script src="demo.js"></script>\n  <script src="')
    text = text.replace('href="/ops"', 'href="ops.html"').replace('href="/"', 'href="index.html"')
    return text


PYODIDE_FILES = ("pyodide.js", "pyodide.asm.js", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pyodide", help="directory of an unpacked Pyodide release (npm package 'pyodide') "
                                          "to self-host; without it the demo loads Pyodide from the jsDelivr CDN")
    args = parser.parse_args()
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(OUT)
    for name in os.listdir(STATIC):
        src = os.path.join(STATIC, name)
        with open(src, encoding="utf-8") as fh:
            text = fh.read()
        if name.endswith(".html"):
            text = rewrite_html(text)
            assert "demo.js" in text, name
        with open(os.path.join(OUT, name), "w", encoding="utf-8") as fh:
            fh.write(text)
    for name in ("demo.js", "demo.css"):
        shutil.copy(os.path.join(ROOT, "demo", name), OUT)

    bundle = {}
    for dirpath, dirs, files in os.walk(os.path.join(ROOT, "leadflow")):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", "static")]
        for f in files:
            if f.endswith(".py"):
                full = os.path.join(dirpath, f)
                with open(full, encoding="utf-8") as fh:
                    bundle[os.path.relpath(full, ROOT).replace(os.sep, "/")] = fh.read()
    for rel in ("config/rules.json", "demo/demo_engine.py"):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
            bundle[rel] = fh.read()
    with open(os.path.join(OUT, "bundle.json"), "w", encoding="utf-8") as fh:
        json.dump(bundle, fh)
    if args.pyodide:
        os.makedirs(os.path.join(OUT, "pyodide"))
        for name in PYODIDE_FILES:
            shutil.copy(os.path.join(args.pyodide, name), os.path.join(OUT, "pyodide", name))
    open(os.path.join(OUT, ".nojekyll"), "w").close()
    print(f"Built {OUT} ({len(bundle)} source files bundled)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
