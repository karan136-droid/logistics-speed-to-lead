#!/usr/bin/env python3
"""Build the static site (for GitHub Pages) into ./site.

    python scripts/build_site.py            # then: python -m http.server -d site 8080

The site reuses the real form and dashboard from leadflow/web/static.

* Live mode (deploy/site.json has an "api_base", or --api-base is given): the
  pages at the site root call the deployed Python server, so submissions land
  in the real Google Sheet and real emails are sent (demo/live.js). The
  in-browser sandbox is still published under sandbox/.
* Sandbox only (no api_base): the real leadflow package is bundled into
  bundle.json and demo/demo.js runs it in the browser with Pyodide.
"""
import argparse
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "site")
STATIC = os.path.join(ROOT, "leadflow", "web", "static")


def rewrite_html(text, shim="demo.js", prefix=""):
    text = text.replace('href="/static/app.css">',
                        f'href="{prefix}app.css">\n  <link rel="stylesheet" href="{prefix}demo.css">')
    pre = '<script src="live-config.js"></script>\n  ' if shim == "live.js" else ""
    text = text.replace('<script src="/static/', f'{pre}<script src="{prefix}{shim}"></script>\n  <script src="{prefix}')
    text = text.replace('href="/ops"', 'href="ops.html"').replace('href="/"', 'href="index.html"')
    return text


PYODIDE_FILES = ("pyodide.js", "pyodide.asm.js", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pyodide", help="directory of an unpacked Pyodide release (npm package 'pyodide') "
                                          "to self-host; without it the demo loads Pyodide from the jsDelivr CDN")
    parser.add_argument("--api-base", help="URL of the deployed server; overrides deploy/site.json")
    args = parser.parse_args()
    with open(os.path.join(ROOT, "deploy", "site.json"), encoding="utf-8") as fh:
        site_cfg = json.load(fh)
    api_base = (args.api_base if args.api_base is not None else site_cfg.get("api_base", "")).rstrip("/")
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(OUT)
    sandbox_dir = os.path.join(OUT, "sandbox") if api_base else OUT
    os.makedirs(sandbox_dir, exist_ok=True)
    for name in os.listdir(STATIC):
        src = os.path.join(STATIC, name)
        with open(src, encoding="utf-8") as fh:
            text = fh.read()
        if name.endswith(".html"):
            prefix = "../" if api_base else ""
            sandbox_html = rewrite_html(text, "demo.js", prefix)
            assert "demo.js" in sandbox_html, name
            with open(os.path.join(sandbox_dir, name), "w", encoding="utf-8") as fh:
                fh.write(sandbox_html)
            if api_base:
                with open(os.path.join(OUT, name), "w", encoding="utf-8") as fh:
                    fh.write(rewrite_html(text, "live.js"))
            continue
        with open(os.path.join(OUT, name), "w", encoding="utf-8") as fh:
            fh.write(text)
    for name in ("demo.js", "demo.css", "live.js"):
        shutil.copy(os.path.join(ROOT, "demo", name), OUT)
    if api_base:
        live = {"apiBase": api_base, "sheetUrl": site_cfg.get("sheet_url", ""), "sandboxUrl": "sandbox/index.html"}
        with open(os.path.join(OUT, "live-config.js"), "w", encoding="utf-8") as fh:
            fh.write(f"window.LEADFLOW_LIVE = {json.dumps(live)};\n")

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
    with open(os.path.join(sandbox_dir, "bundle.json"), "w", encoding="utf-8") as fh:
        json.dump(bundle, fh)
    if args.pyodide:
        os.makedirs(os.path.join(sandbox_dir, "pyodide"))
        for name in PYODIDE_FILES:
            shutil.copy(os.path.join(args.pyodide, name), os.path.join(sandbox_dir, "pyodide", name))
    open(os.path.join(OUT, ".nojekyll"), "w").close()
    mode = f"live mode -> {api_base} (sandbox under sandbox/)" if api_base else "sandbox only"
    print(f"Built {OUT}: {mode}; {len(bundle)} source files bundled")
    return 0


if __name__ == "__main__":
    sys.exit(main())
