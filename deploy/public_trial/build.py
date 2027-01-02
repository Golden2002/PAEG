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


def build(target, accounts=False, live=False):
    accounts = accounts or live
    here = Path(__file__).parent
    target.mkdir(parents=True, exist_ok=False)
    if accounts:
        source = (here / "accounts.js").read_text(encoding="utf8")
        if live:
            from services.learner_memory import (_IGNORE_HISTORY, _SENSITIVE_NOTE, _SUBMISSION_PRIVATE,
                                                 _SUBMISSION_CONTROL, _SUBMISSION_SPLIT)
            from services.learning_intent import _NO_STORAGE
            # The Python reviewer and the D1 writer enforce the same exclusions.
            for name, rule in (("isolateHistory", _IGNORE_HISTORY), ("noStorage", _NO_STORAGE),
                               ("sensitiveNote", _SENSITIVE_NOTE), ("privateInput", _SUBMISSION_PRIVATE),
                               ("controlInput", _SUBMISSION_CONTROL), ("splitInput", _SUBMISSION_SPLIT)):
                source += f"\nconst {name} = new RegExp(" + json.dumps(rule.pattern) + ", 'iu');"
            source += "\n" + (here / "history.js").read_text(encoding="utf8")
            source += "\n" + (here / "gateway.js").read_text(encoding="utf8")
        (target / "_worker.js").write_text(source, encoding="utf8")
        (target / "_routes.json").write_text(json.dumps(
            {"version":1, "include":["/api/*"], "exclude":[]}), encoding="utf8")
    for folder in ["assets/icons", "assets/vendor/katex"]:
        shutil.copytree(UI / folder, target / folder)
    for name in ["type/noto-sc-heading.woff2", "type/cormorant-signature.woff2", "type/OFL.txt",
                 "vendor/marked.min.js", "reading-room.js", "reading-room.css",
                 "account-shelf.js", "lesson-shelf.js", "lesson-shelf.css", "composer-history.js", "composer-history.css", "composer-image.js", "composer-image.css"]:
        (target / "assets" / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(UI / "assets" / name, target / "assets" / name)
    shutil.copytree(APP / "studio_web", target / "studio")
    shutil.copyfile(ROOT / "LICENSE", target / "LICENSE.txt")
    if live:
        # Only the literal, published definitions. The UI matches an exact
        # fingerprint supplied by the server, never a question or guessed topic.
        from services.grounded_context import _public_index, _record
        references = {_record("K", locator, "", locator, excerpt)["id"]: excerpt
                      for _, _, locator, excerpt in _public_index()}
        (target / "references.json").write_text(json.dumps(references, ensure_ascii=False), encoding="utf8")
        online = (here / "online.js").read_text(encoding="utf8")
        online += "\nwindow.PAEG_ACCOUNT_HISTORY = true;\nwindow.PAEG_NO_STORAGE = new RegExp(" + json.dumps(_NO_STORAGE.pattern) + ", 'iu');"
        (target / "online.js").write_text(online, encoding="utf8")
    else:
        records = [dict(row, approved=False) for row in CATALOG.values()]
        (target / "courses.json").write_text(json.dumps(records, ensure_ascii=False), encoding="utf8")
        shutil.copyfile(here / "trial.js", target / "trial.js")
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
        if live and rel == "":
            meta += '<script src="/online.js"></script>'
        if live and rel == "review":
            # Only this page receives the published sample bank. No classroom
            # intercept, no credential entry and no teacher authority in Pages.
            records = [dict(row, approved=False) for row in CATALOG.values()]
            payload = json.dumps(records, ensure_ascii=False).replace("<", r"\u003c")
            raw = raw.replace("/* PUBLIC_REVIEW */ null", payload, 1)
        if live and rel == "materials":
            raw = raw.replace('data-server="off"', 'data-server="on"', 1)
        if not live and rel in ("", "review"):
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
    parser.add_argument("--live", action="store_true", help="Authenticated PAEG classroom, no preset course engine")
    args = parser.parse_args()
    build(args.target, args.accounts, args.live)
