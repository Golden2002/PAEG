"""Assemble only public static assets. Run from a checkout with a NEW output path."""
import argparse
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "05_实现原型"
UI = ROOT / "09_GUI前端"
sys.path.insert(0, str(APP))
from services.course_policy import CATALOG  # noqa: E402


def build(target, accounts=False):
    target.mkdir(parents=True, exist_ok=False)
    if accounts:
        shutil.copyfile(Path(__file__).with_name("accounts.js"), target / "_worker.js")
        (target / "_routes.json").write_text(json.dumps(
            {"version":1, "include":["/api/*"], "exclude":[]}), encoding="utf8")
    for folder in ["assets/icons", "assets/vendor/katex"]:
        shutil.copytree(UI / folder, target / folder)
    for name in ["vendor/marked.min.js", "reading-room.js", "reading-room.css"]:
        shutil.copyfile(UI / "assets" / name, target / "assets" / name)
    shutil.copytree(APP / "studio_web", target / "studio")
    shutil.copyfile(ROOT / "LICENSE", target / "LICENSE.txt")
    records = [dict(row, approved=False) for row in CATALOG.values()]
    (target / "courses.json").write_text(json.dumps(records, ensure_ascii=False), encoding="utf8")
    shutil.copyfile(Path(__file__).with_name("trial.js"), target / "trial.js")
    # Restrict all views, including the separate React workbench. External API
    # configuration belongs to trusted installations, never this public trial.
    csp = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
           "worker-src 'self' blob:; connect-src 'self' blob:; img-src 'self' blob: data:; "
           "font-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'none'")
    for rel, source in {"": UI / "index.html", "studio": APP/"studio_web/index.html",
                        "review": APP/"services/review.html",
                        "materials": APP/"services/material_editor.html"}.items():
        raw = source.read_text(encoding="utf8")
        meta = f'<meta name="paeg-trial" content="1"><meta http-equiv="Content-Security-Policy" content="{csp}"><meta name="referrer" content="no-referrer">'
        if accounts and rel == "":
            meta += '<meta name="paeg-accounts" content="1">'
        if rel in ("", "review"):
            meta += '<script src="/trial.js"></script>'
        if rel=="materials":
            raw = raw.replace('<meta charset=', '<head><meta charset=', 1)
        if "<head>" not in raw:
            raise ValueError(f"Missing head in {source.name}")
        out = target / rel / "index.html"
        out.parent.mkdir(exist_ok=True)
        out.write_text(raw.replace("<head>", "<head>"+meta, 1), encoding="utf8")
    (target / "_headers").write_text("/*\n  X-Content-Type-Options: nosniff\n  X-Frame-Options: SAMEORIGIN\n  Referrer-Policy: no-referrer\n", encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("target", type=Path)
    parser.add_argument("--accounts", action="store_true", help="Cloudflare Pages with D1 and PAEG_AUTH")
    args = parser.parse_args()
    build(args.target, args.accounts)
