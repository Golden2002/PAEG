"""Voluntary low-risk conversation. No diagnosis, scoring or curriculum memory."""
import re

from services.chinese_usage import LISTENING, listening_issue
from services.intent_attention import GUIDE as ATTEND
from services.teaching_language import GUIDE as LANGUAGE, expression_review, proofread


def generate(call, model, text, history):
    """Use one copy of the dialogue. The critic never edits a protected draft."""
    from llm_api import ModelError
    previous = [dict(role=h["role"],content=h["content"][:1000])
                for h in (history or [])[-8:] if isinstance(h,dict) and
                h.get("role") in ("assistant","user") and isinstance(h.get("content"),str)]
    system = "\n".join((LISTENING, ATTEND, LANGUAGE,
        "学生表示只想说说或请你不要再问时，回应他在意的事即可，不再追问。"
        "自然的停顿也是交流的一部分。不要假装知道学生没有说过的事。"))
    prompts = [*previous,dict(role="user",content=text)]
    acceptable = None
    for attempt in range(2):
        try:
            raw = call(model, system, messages=prompts, max_tokens=520, include_kb=False)
        except (TimeoutError, ConnectionError, ModelError):
            if acceptable is not None:
                return acceptable
            raise
        if not isinstance(raw,str) or not raw.strip():
            return acceptable
        answer, control = proofread(raw.strip(),text)
        issue = listening_issue(answer,text)
        if re.search(r"只想.{0,6}说|只想.{0,6}表达|先听我说|(?:不要|不用|别|无需).{0,4}(?:追问|问我|再问|提问)",text) and re.search(r"[？?]",answer):
            issue = "学生已表达希望你倾听的意愿。请尊重他的决定，不再追问。"
        if not issue and answer:
            control["revised"] |= bool(attempt)
            acceptable = dict(content=answer,mode="affection",crisis=False,language_control=control)
            suggestion = expression_review(answer,text,listening=True)
            if not suggestion or attempt:
                return acceptable
            issue = suggestion.guidance
        # Never fabricate a new student turn or prime a retry with a poor draft.
        system += "\n" + (issue or "请简短回应学生表达的感受。")
    return acceptable
