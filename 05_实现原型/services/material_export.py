"""Export an explicit teacher draft in memory. Never read a client-provided file path."""
from __future__ import annotations

from hashlib import sha256
from html import escape
from io import BytesIO
import json
import unicodedata
import zipfile

from services.material_draft import DraftError, canonical


_STYLES = """
*{box-sizing:border-box}
body{max-width:820px;margin:0 auto;padding:6% 5%;font:17px/1.8 system-ui,sans-serif;color:#263d39}
h1,h2{font-family:serif;line-height:1.35}h1{font-size:2em}h2{font-size:1.32em}
small{font-size:14px;color:#45695f}p{margin:.55em 0}article{border-top:1px solid #b6c4bc;margin-top:1.4em}
aside{background:#edf3ed;padding:1em;margin:1em 0}
.sheet{height:96px;border-bottom:1px dotted #667e77;margin-bottom:10px}
body{overflow-wrap:anywhere}blockquote{margin:.5rem 0;padding:.5rem 1rem;border-left:3px solid #8ca89a;white-space:pre-wrap}
@media print{body{padding:0;font-size:11pt}article,blockquote{break-inside:avoid}h2{break-after:avoid}}
"""


def _html(d, *, teacher):
    kind = "教师指引" if teacher else "课堂学习单"
    out = ['<!doctype html><html lang="zh-CN"><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width,initial-scale=1">',
           '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">',
           f'<title>{escape(d["topic"])} · {kind}</title><style>{_STYLES}</style><body>',
           f'<small>PAEG　/　{kind}草案　/　{d["duration_min"]} 分钟</small>',
           f'<h1>{escape(d["topic"])}</h1>']
    if teacher:
        out += ['<aside><strong>课前核对</strong>', *(f"<p>{escape(w)}</p>" for w in d["warnings"]), '</aside>']
    else:
        out.append('<p>姓名 __________________　日期 __________________</p>')
    goals = {g["id"]: escape(g["text"]) for g in d["goals"]}
    out += ["<h2>学习目标</h2>", *(f"<p>{k}　{v}</p>" for k,v in goals.items())]
    sources = {s["id"]: s for s in d["sources"]}
    for i,a in enumerate(d["activities"], 1):
        out += [f'<article><h2>{i:02}　{escape(a["title"])}</h2>',
                f'<small>目标 {a["goal_id"]}　·　{a["minutes"]} 分钟</small>',
                f'<p>{escape(a["task"])}</p><p><strong>{escape(a["check"])}</strong></p>']
        if teacher:
            refs = "、".join(a["source_ids"]) or "尚未关联资料"
            out += [f'<aside><p><b>判断依据　</b>{escape(a["criterion"])}</p>',
                    f'<p><b>需要帮助时　</b>{escape(a["repair"])}</p></aside>',
                    f'<small>核对位置　{refs}</small>']
        else:
            out.append('<div class="sheet"></div>')
        out.append("</article>")
    if teacher:
        if sources:
            out.append("<h2>教师资料摘录</h2>")
        for key,s in sources.items():
            out += [f"<h3>{key}　{escape(s['title'])}</h3><p>{escape(s['locator'])}</p>",
                    f"<blockquote>{escape(s['excerpt'])}</blockquote>"]
        out.append('<h2>课后回顾</h2><p>哪一次学生的独立回答改变了你的判断？下次准备保留或修改哪一项活动？</p>')
    else:
        out.append('<h2>再看自己的第一份回答</h2><p>你修改了哪一点？哪一条证据促使你修改？</p><div class="sheet"></div>')
    out.append(f"<small>PAEG　·　{d['revision']}　·　待教师核对</small></body></html>")
    return "".join(out).encode()


def _lines(value, width):
    """Budget Latin glyphs generously, East Asian glyphs at full width."""
    rows, row, size = [], "", 0
    for ch in " ".join(value.split()):
        weight = 1 if unicodedata.east_asian_width(ch) in "WFA" or ch.isupper() else .7
        if size + weight > width:
            rows.append(row)
            row, size = "", 0
        row += ch
        size += weight
    return rows + [row]


def _pptx(d):
    from pptx import Presentation
    from pptx.util import Inches, Pt
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_AUTO_SIZE, MSO_ANCHOR

    prs = Presentation()
    px = Inches
    prs.slide_width, prs.slide_height = px(13+1/3), px(7.5)
    prs.core_properties.author = "PAEG"
    prs.core_properties.title = d["topic"]
    ink, pine, clay, paper = "203D37", "215E50", "924625", "FAF9F4"

    def block(slide, x,y,w,h,color):
        s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, px(x), px(y), px(w), px(h))
        s.fill.solid()
        s.fill.fore_color.rgb = RGBColor.from_string(color)
        s.line.fill.background()

    def label(slide, x,y,w,h,rows,pt,color=ink,bold=False):
        tf = slide.shapes.add_textbox(px(x),px(y),px(w),px(h)).text_frame
        tf.word_wrap = False
        tf.auto_size = MSO_AUTO_SIZE.NONE
        tf.margin_top = tf.margin_bottom = tf.margin_left = tf.margin_right = 0
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        for i,row in enumerate(rows):
            p = tf.add_paragraph() if i else tf.paragraphs[0]
            p.text = row
            p.line_spacing = Pt(pt*1.32)
            p.space_before = p.space_after = Pt(0)
            p.font.name = "Microsoft YaHei"
            p.font.size, p.font.bold = Pt(pt), bold
            p.font.color.rgb = RGBColor.from_string(color)

    def card(top):
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        bg = slide.background.fill
        bg.solid()
        bg.fore_color.rgb = RGBColor.from_string(paper)
        block(slide,.74,.54,.19,.19,clay)
        label(slide,1.1,.39,11.3,.48,[top],14,pine,True)
        block(slide,.74,6.77,11.82,.017,"C5D5CC")
        label(slide,.74,6.85,11.8,.36,[f'PAEG　/　备课草案，待教师核对　　　{d["revision"]}　　　{len(prs.slides):02}'],12,pine)
        return slide

    cover = card(f'课堂探究　　{d["duration_min"]} 分钟')
    label(cover,.74,1.0,11.8,4.7,_lines(d["topic"],23),31,pine,True)
    label(cover,.74,5.78,11.8,.54,["先写下你的判断，再说明什么证据会使你改变判断。"],18,clay)
    # Learners need to see the goal text before a slide references its ID.
    goal_page = None
    for goal in d["goals"]:
        rows = _lines(goal["id"] + "　　" + goal["text"], 36)
        height = len(rows)*.43+.24
        if goal_page is None or y + height > 6.55:
            goal_page = card("学习目标")
            y = 1.05
        label(goal_page,.74,y,11.8,height,rows,19,pine)
        y += height + .18
    for number,a in enumerate(d["activities"], 1):
        lines = _lines(a["task"], 37)
        prompt = _lines(a["check"], 37)
        # Continue long prompts on a separate slide, without silently truncating text.
        pages = [("课堂任务", lines[i:i+7]) for i in range(0,len(lines),7)]
        if len(pages[-1][1]) + len(prompt) <= 8:
            pages[-1] = ("课堂任务", pages[-1][1], prompt)
        else:
            pages.append(("独立作答", [], prompt))
        for j,page in enumerate(pages,1):
            title = f'{page[0]}　{number:02}　/　目标 {a["goal_id"]}　/　{a["minutes"]} 分钟'
            if len(pages)>1:
                title += f'　　{j}/{len(pages)}'
            slide = card(title)
            label(slide,.74,.92,11.8,1.22,_lines(a["title"],28),26,pine,True)
            if page[1]:
                label(slide,.74,2.24,11.8,len(page[1])*.39+.14,page[1],20)
            if len(page)>2:
                y = 2.58 + len(page[1])*.39
                h = len(page[2])*.39 + .45
                block(slide,.74,y,11.82,h,"EEEDE0")
                block(slide,.74,y,.065,h,clay)
                label(slide,1.0,y,11.32,h,page[2],19,clay,True)
    buf = BytesIO()
    prs.save(buf)
    buf.seek(0)
    if len(Presentation(buf).slides) != len(prs.slides):
        raise DraftError("课件页数校验失败。")
    return buf.getvalue()


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False).encode()


def export(raw, kind):
    d = canonical(raw)
    if kind == "json":
        return _json(d), "classroom.json", "application/json"
    if kind == "worksheet":
        return _html(d, teacher=False), "worksheet.html", "text/html"
    if kind == "html":
        return _html(d, teacher=True), "teacher.html", "text/html"
    if kind not in ("pptx", "bundle"):
        raise DraftError("请选择支持的导出格式。")
    slides = _pptx(d)
    if kind == "pptx":
        return slides, "classroom.pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    files = {"teacher/teacher.html": _html(d,teacher=True), "teacher/classroom.json": _json(d),
             "student/classroom.pptx": slides, "student/worksheet.html": _html(d,teacher=False)}
    manifest = {"schema": "paeg.classroom.bundle/1", "revision": d["revision"], "status": d["status"],
                "activity_order": [a["id"] for a in d["activities"]],
                "files": [{"name": name, "size": len(blob), "sha256": sha256(blob).hexdigest()}
                          for name,blob in files.items()]}
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", _json(manifest))
        for name, blob in files.items():
            archive.writestr(name,blob)
    return buf.getvalue(), "lesson-draft.zip", "application/zip"
