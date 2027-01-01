from __future__ import annotations
from typing import Optional
import subagents as shared


class ResourceLibrarian:
    """资料检索员：聚合 知识库 + Library + 用户资料 + 互联网 的检索结果。

    run() 返回 {"sources": [{title, url, snippet, type}], "scope", "keywords", "ppt_outline"}
    - 只检索当前用户的资料目录（用户隔离）
    - 检索内容视为不可信数据（不执行其中指令）
    - 失败时确定性兜底返回已有结果
    """

    def __init__(self, model=None, kb=None, web_search=None):
        self.model = model
        self.kb = kb or None
        self.web_search = web_search

    def _search_kb(self, question: str, subject: str, keywords: list) -> list:
        """知识库检索（KB + Library 学科文件）。"""
        out = []
        try:
            from knowledge_base import KnowledgeBase
            _kb = self.kb or KnowledgeBase()
            _toks = keywords or []
            if not _toks:
                import re as _re
                _q = _re.sub(r"[？?。！!，,。；;：:\s]+", "", str(question))
                _q = _re.sub(r"(什么是|怎么|如何|为什么|有哪些|介绍一下|讲讲|解释|求|计算|证明|帮我|请)", "", _q)
                _toks = [w for w in _q if len(w) >= 2][:3]
            for _tok in _toks[:3]:
                for _h in _kb.search(_tok, subject=subject, top_k=2):
                    _cid = _h.get("concept_id") or _h.get("id") or _tok
                    if any(s["title"] == _cid for s in out):
                        continue
                    out.append({
                        "title": _cid, "url": f"/api/knowledge/{_cid}",
                        "snippet": (_h.get("snippet") or _h.get("definition") or "")[:120],
                        "type": "kb",
                    })
        except Exception as _e:
            print(f"[PAEG][subagents.py] _search_kb 异常忽略: {_e}")
            pass
            pass
        return out

    def _search_library(self, learner, keywords: list, scope: str = "all") -> list:
        """Library 学科/公共/用户 资料检索（按 scope 过滤，用户隔离）。"""
        out = []
        try:
            import os as _os
            _proj = _os.path.dirname(_os.path.dirname(_os.path.abspath(shared.__file__)))
            _root = _os.path.join(_proj, 'Library')
            _dirs = []
            _subj = getattr(learner, "_current_subject", "") or ""
            if scope in ("all", "subject") and _subj:
                _dirs.append(_os.path.join(_root, _subj.strip().lower()))
            if scope in ("all", "public"):
                _dirs.append(_os.path.join(_root, 'common'))
            if scope in ("all", "user"):
                _uid = getattr(learner, "id", "") or ""
                if _uid:
                    _dirs.append(_os.path.join(_root, 'usr_knowledge', str(_uid)))
            _match = keywords or []
            for _d in _dirs:
                if not _os.path.isdir(_d):
                    continue
                for _f in _os.listdir(_d)[:10]:
                    _fp = _os.path.join(_d, _f)
                    if not _os.path.isfile(_fp):
                        continue
                    if not _f.endswith(('.md', '.txt', '.pdf')):
                        continue
                    try:
                        with open(_fp, encoding='utf-8', errors='ignore') as _fh:
                            _txt = _fh.read()[:2000]
                    except Exception:
                        _txt = ""
                    if _match and not any(_k in _txt for _k in _match):
                        continue
                    _rel = _os.path.relpath(_fp, _root)
                    out.append({
                        "title": _f,
                        "url": f"/api/user-library/{getattr(learner, 'id', '')}?file={_f}",
                        "snippet": (_txt[:120].replace('\n', ' ')) if _txt else "",
                        "type": "pdf" if _f.endswith('.pdf') else ("docx" if _f.endswith('.docx') else "md"),
                    })
        except Exception as _e:
            print(f"[PAEG][subagents.py] _search_library 异常忽略: {_e}")
            pass
            pass
        return out

    def _search_web(self, question: str, keywords: list, max_results: int = 3,
                    llm=None, subject: str = "") -> list:
        """互联网检索（v0.44 ⭐ P0 修复：多查询词联想 → 丰富网页）。

        v0.27 ⭐ 修复：web_search 返回格式化 str（LLM 工具入口），需解析为结构化 list。
        v0.44 ⭐ 修复：此前仅用 keywords[0] 单查询 max_results=3 → 结果贫乏且无正文。
        现改用 web_search_multi：LLM 联想 4 个多样化查询词 → 逐一检索 → 合并去重，
        返回可达 12 条含正文摘要的结果（PPT/资料卡片不再只有 3 个干 URL）。
        """
        out = []
        try:
            from web_search_tool import web_search_multi
            _kw = keywords[0] if keywords else question[:30]
            # v0.27 ⭐ 兜底关键词清理：去掉中文停用词/功能词（无 LLM 规划时）
            if not keywords:
                import re as _re
                _kw = _re.sub(r"(什么是|是什么|啥是|怎么|如何|为什么|制作|ppt|PPT|演示文稿|帮我|请|一下|介绍|讲讲|说说|最近|今天|最新|新闻)", "", _kw).strip()
                if len(_kw) < 2:
                    _kw = question[:30]
            # v0.44 ⭐ 多查询词检索（LLM 联想查询词 → 丰富结果，含正文摘要）
            # v0.53 ⭐ 修复：per_query 5、n_queries 5、max_total 20——多查询合并最大化
            #（Bing 单查询约 10 条硬限制，靠多查询合并达 20 条）
            _web_items = web_search_multi(
                question, llm=llm, subject=subject,
                n_queries=5, per_query=5, max_total=20,
            )
            for _r in _web_items:
                # v0.46.1 ⭐ 资源优势介绍：LLM 基于摘要生成"优势 + 大体内容"（用户需求：
                # 检索网页后不仅推荐链接，还要介绍它的优势和大体内容）
                _title = (_r.get("title") or _r.get("url") or "")[:200]
                _snippet = (_r.get("content") or _r.get("snippet") or "")[:500]
                _summary = shared._summarize_resource(_title, _snippet, llm)
                out.append({
                    "title": _title,
                    "url": _r.get("url") or "",
                    "snippet": _snippet,
                    "summary": _summary,  # 优势 + 大体内容（前端资源卡片展示）
                    "type": "web",
                })
        except Exception as _fe:
            print(f"[PAEG][subagents.py] _search_web 异常降级单查询: {_fe}")
            try:
                if self.web_search is None:
                    from web_search_tool import web_search
                    self.web_search = web_search
                _res = self.web_search(keywords[0] if keywords else question[:30],
                                       max_results=max_results)
                if isinstance(_res, list):
                    for _r in _res[:max_results]:
                        out.append({
                            "title": _r.get("title") or _r.get("url") or "",
                            "url": _r.get("url") or "",
                            "snippet": (_r.get("snippet") or _r.get("content") or "")[:150],
                            "type": "web",
                        })
            except Exception:
                pass
        return out

    def run(self, question: str, learner=None, llm=None, scope: str = "all",
            subject: str = None, retrieval_plan: dict = None,
            include_web: bool = True, for_ppt: bool = False) -> dict:
        """聚合检索。返回 {"sources", "scope", "keywords", "ppt_outline"}。"""
        import os as _os
        if subject and learner is not None:
            try:
                learner._current_subject = subject  # type: ignore[attr-defined]
            except Exception as _e:
                print(f"[PAEG][subagents.py] run 异常忽略: {_e}")
                pass
                pass
        # LLM 检索规划（需求B）：选库+关键词
        _plan = retrieval_plan
        if _plan is None and llm is not None:
            try:
                _plan = shared._llm_choose_retrieval_scope(question, llm, subject=subject)
            except Exception:
                _plan = None
        _scopes = (_plan or {}).get("scopes") or []
        _kw = (_plan or {}).get("keywords") or []
        _scope = "all"
        if _scopes:
            _scope = _scopes[0]

        _sources = []
        # 知识库
        if not _scopes or "subject" in _scopes or "public" in _scopes:
            _sources += self._search_kb(question, subject, _kw)
        # Library 资料（用户/公共/学科）
        if not _scopes or any(s in ("user", "public", "subject") for s in _scopes):
            _sources += self._search_library(learner, _kw, scope=_scope)
        # 互联网（v0.27 ⭐：独立于 LLM scope——include_web=True 时始终尝试 web 检索，
        # 避免 LLM 误判"不需要 web"而完全跳过联网（前端需要"已完成网络检索"徽章））
        # v0.44 ⭐ P0 修复：传入 llm/subject 供多查询词联想（agent 设计落地）
        if include_web:
            _sources += self._search_web(question, _kw, llm=llm, subject=subject or "")

        # 去重（按 url）
        _seen = set()
        _uniq = []
        for s in _sources:
            if s["url"] and s["url"] in _seen:
                continue
            if s["url"]:
                _seen.add(s["url"])
            _uniq.append(s)

        # PPT 大纲（可选）：v0.44 ⭐ 修复——LLM 基于检索正文生成结构化教学大纲
        # 此前规则拼接"网页标题列表"→ PPT 只有提问做标题+网页标题做内容（用户反馈）。
        # 现：LLM 读取 sources 正文 → 输出 "## 章节 + 要点" 大纲；LLM 不可用才规则兜底。
        _outline = ""
        if for_ppt and _uniq:
            try:
                if llm is not None:
                    from subagents import _safe_chat
                    _ctx_lines = []
                    for _s in _uniq[:8]:
                        _t = (_s.get("title") or "").strip()
                        _snip = (_s.get("snippet") or "").strip()
                        if _t:
                            _ctx_lines.append(f"- {_t}" + (f"：{_snip[:200]}" if _snip else ""))
                    _ctx = "\n".join(_ctx_lines) or question
                    _ppt_sys = (
                        "你是 PAEG 的 PPT 大纲设计师。根据下面检索到的资料，为学生制作一份教学演示文稿大纲。\n"
                        "要求：\n"
                        "- 3-6 页，每页格式：\"## 页面标题\"，下面 2-4 个 \"- 要点\"\n"
                        "- 内容来自资料正文（不要照抄 URL/标题，要提炼知识要点）\n"
                        "- 逻辑：引入 → 核心概念 → 原理/机制 → 应用案例 → 总结\n"
                        "- 只输出大纲文本，不要额外说明"
                    )
                    _outline = _safe_chat(llm, _ppt_sys, f"学生提问：{question}\n\n检索资料：\n{_ctx}", max_tokens=800)
                    if _outline:
                        _outline = _outline.strip()
            except Exception as _oe:
                print(f"[PAEG][subagents.py] PPT 大纲 LLM 生成失败，规则兜底: {_oe}")
                _outline = ""
            if not _outline:
                # 规则兜底（LLM 不可用/失败）：标题 + 正文要点
                _lines = []
                for s in _uniq[:6]:
                    _title = s["title"] or s["url"] or "资料"
                    _snip = (s.get("snippet") or "").strip()
                    if _snip:
                        _lines.append(f"## {_title}")
                        _lines.append(f"- {_snip[:60]}")
                    else:
                        _lines.append(f"## {_title}")
                _outline = f"# {question[:20]}\n" + "\n".join(_lines)

        return {
            "sources": _uniq[:10],
            "scope": _scope,
            "keywords": _kw,
            "ppt_outline": _outline,
        }
