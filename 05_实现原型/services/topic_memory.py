"""Bounded live-classroom topic routing.

Only learner turns are search keys. Never let teacher examples, labels in a
note, model instructions or text from another account choose a live thread.
The edge can return one opaque topic from the consented note window. Neither
the opaque key nor a candidate list is sent to the teaching model.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import uuid

from services.formative import GUIDES
from services.learning_intent import resolve_subject
from services.topic_stack import MAX_STACK

EXPIRY_SECONDS = 7200
MAX_ACCOUNTS = 256
MAX_MESSAGES = 8
_TOPIC = re.compile(r"[0-9a-f]{32}")
_RETURN = re.compile(r"回到|说回|接回|接着谈|继续谈|继续说|重新看|回过头|再看|回头看|重提")
_RECALL = re.compile(r"上次|上回|上节|之前|前面|先前|原来那|原题|原句|原计划|还记得|那道|那一题|那个问题|那段|那句|那份|那张|当时|最初|起初|刚才|前一题|上一题|上一道|第[一二三四五1-5]道")
_FRESH = re.compile(r"换(?:一|个|道|一道|一个)?(?:话题|问题|题|学科|科目|[^。！？?，,]{1,6}题)|另(?:一|个|道|一道|一个|外一)?(?:话题|问题|题)|新(?:的|的一道|一道)?(?:话题|题|问题)|从头开始|重新开始|先不(?:说|谈|管|看)|跳过这个|接下来学")
_FOLLOW = re.compile(r"^(?:那|这|所以|因此|因为|也就是|如果|可是|但|还有|接着|继续|我(?:再|算|写|改|觉得|想通|刚|的答案|不懂)|补充|更正|改成|刚才|还是|能不能|为什么呢|然后呢|下一步|能再)|"
                     r"不变|还要|刚才|这样|这(?:里|步|题|句|个|道|两|条)|哪一步|接下来呢|周[一二三四五六日天].{0,8}(?:取消|没空)")
_NEW_REQUEST = re.compile(r"解释|讲一讲|是什么|什么是|怎么算|怎么求|帮我|学一|想学|练习|一道|求解|题目|题设|请问")
_ORDINAL = re.compile(r"第([一二三四五1-5])(?:道|个话题|个问题|题)")
_GENERIC = re.compile(
    r"数学|物理|生物|化学|法语|英语|地理|历史|上次|这次|上回|还是|怎么|什么|为什么|之前|那道|这道|那个|这个|自己|一个|我们|请问|"
    r"可以|题目|问题|这题|刚才|继续|接着|回到|还记得|一下|学生|老师|判断|一下|告诉|能否|计算|同学|我想|我的|帮我|知道|需要|"
    r"已经|这样|觉得|因为|所以|先前|原来|应该|到底|题设|正确|错误|上节|解释|多少|如何|然后|还是|请你|等于|不变|的是"
)
_WORD = re.compile(r"[a-zà-ɏ]{3,}|[\u3400-\u9fff]{2,}")
_POPULAR = {"the","are","and","how","what","this","that","from","les","des","une","est"}
_SUBJECT = re.compile(r"数学|物理|生物|化学|法语|法文|英语|地理|历史|科学|语文|哲学|编程|德语|日语|政治|高数")


def explicit_switch(text):
    return bool(_FRESH.search(text))


def object_reference(focus):
    """Recover a compressed noun phrase, e.g. 那袋球 from 袋中装有三枚红球.
    Match only in one clause, with a bounded gap. Ties still require clarification.
    """
    match = re.search(r"[这那]([袋盒箱组堆排筐瓶罐杯包套批串束篮盘])([一-鿿]{1,4})(?=[，。！？、,?\s]|$)", focus)
    if match:
        return re.compile(match[1] + r"[^，。！？、,?；;\n]{0,12}" + match[2])


def terms(text):
    result = set()
    for word in _WORD.findall(_GENERIC.sub(" ", text.lower())):
        if word[0] < "\u3400":
            if word not in _POPULAR:
                result.add(word)
        else:
            result.update(word[i:i+2] for i in range(len(word)-1))
    return result


@dataclass(frozen=True)
class Topic:
    key: str
    subject: str
    messages: tuple
    intent: str
    started: float
    touched: float
    anchor: str


@dataclass(frozen=True)
class Route:
    mode: str
    key: str
    subject: str
    history: tuple = ()
    intent: str = ""


def topics_for(cache, uid, scope, now, reset=False):
    """Call under the transport lock. Each thread expires on its own clock."""
    while cache and next(iter(cache.values()))[0] <= now - EXPIRY_SECONDS:
        cache.popitem(last=False)
    item = cache.get(uid)
    if not item:
        return ()
    if reset or scope is not None and item[1] != scope:
        cache.pop(uid, None)
        return ()
    return tuple(t for t in item[2] if t.touched > now - EXPIRY_SECONDS)


def remember(cache, uid, scope, route, question, answer, intent, move, now):
    """Commit one delivered exchange to one thread. Never copy sibling text."""
    threads = topics_for(cache, uid, scope, now)
    previous = next((t for t in threads if t.key == route.key), None)
    messages = (*route.history[-(MAX_MESSAGES-2):],
                {"role":"user", "content":question[:1200]},
                {"role":"assistant", "content":answer[:1500], "move":move})
    topic = Topic(route.key, route.subject, messages, intent,
                  previous.started if previous else now, now,
                  previous.anchor if previous else question[:240])
    others = [t for t in threads if t.key != route.key]
    cache[uid] = (now, scope, tuple([*others, topic][-MAX_STACK:]))
    cache.move_to_end(uid)
    while len(cache) > MAX_ACCOUNTS:
        cache.popitem(last=False)


def restore_classroom(rows, now):
    """Build bounded subjects only from the edge's authenticated, completed exchanges."""
    topics = {}
    if not isinstance(rows, list):
        return ()
    for i, row in enumerate(rows[-8:]):
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k]
                for k in ("thread", "subject", "q", "a", "intent")):
            continue
        key, subject = row["thread"], row["subject"]
        if not _TOPIC.fullmatch(key) or not re.fullmatch("[a-z_]{2,50}", subject):
            continue
        prior = topics.get(key)
        if prior and prior.subject != subject:
            continue
        topics.pop(key, None)
        # Older transcripts lack this server-generated field. A teacher action
        # informs the next scaffold, never a claim of learner mastery.
        move = row.get("move")
        if not isinstance(move, str) or move not in GUIDES:
            move = "normal"
        messages = (*((prior.messages if prior else ())[-(MAX_MESSAGES-2):]),
                    {"role": "user", "content": row["q"][:1200]},
                    {"role": "assistant", "content": row["a"][:1500], "move": move})
        topics[key] = Topic(key, subject, messages, row["intent"][:40],
                            prior.started if prior else now-8+i, now, prior.anchor if prior else row["q"][:240])
    return tuple(topics.values())[-MAX_STACK:]


def route(question, selected, threads, *, recalled="", edge_mode="", note_subject=""):
    """Select a single history or decline to guess. Threads are oldest first."""
    active = threads[-1] if threads else None
    marks = list(_RETURN.finditer(question))
    focus = question[marks[-1].end():] if marks else question
    recall = bool(marks or _RECALL.search(focus))
    fresh = bool(explicit_switch(focus) and not recall)
    prior = active.subject if active else ""
    subject = selected
    if selected == "general":
        previous = note_subject if note_subject and (recall or not prior) else prior
        subject = resolve_subject(focus, previous)
    explicit = selected != "general" or bool(_SUBJECT.search(focus))
    known = recalled if isinstance(recalled, str) and _TOPIC.fullmatch(recalled) else ""
    def new(mode="fresh", key=""):
        return Route(mode, key or uuid.uuid4().hex, subject)
    def use(t):
        return Route("follow" if t is active else "resume", t.key, t.subject, t.messages, t.intent)
    if fresh:
        return new()
    # A weak subject guess (e.g. the name of an object in a word problem)
    # cannot move a correction to a new topic. Keys come from the authorised
    # single-topic selection. Explicit topic changes and ties still win.
    correction = re.search(r"更正|重新|弄错|看反|写错|漏[看读数]|改成|改为|不变|补充|核对过",focus)
    if not explicit and edge_mode == "match" and known and note_subject and (
            recall or correction or _FOLLOW.search(focus) or subject == "general"):
        subject = note_subject
    if active and not explicit and correction and not recall and not known and edge_mode != "ambiguous":
        if terms(focus) & terms(active.anchor):
            subject = active.subject
    pool = [t for t in threads if not explicit or t.subject == subject]
    ordinal = _ORDINAL.search(focus)
    if ordinal and not _FRESH.search(focus):
        index = "一二三四五".find(ordinal[1])
        if index < 0:
            index = int(ordinal[1])-1
        ordered = sorted(pool, key=lambda t:t.started)
        if index < len(ordered):
            return use(ordered[index])
        return new("clarify")
    if re.search(r"上一道|上一题|前一题|上一个话题", focus):
        earlier = [t for t in pool if t is not active]
        if earlier:
            return use(earlier[-1])
    if re.search(r"最开始|一开始那|最早|最初|起初", focus) and pool:
        return use(min(pool, key=lambda t:t.started))
    if (active and active in pool and not marks and not explicit
            and re.search(r"^(?:继续|接着|还是)?(?:刚才|刚刚|这道|这个问题)", focus)):
        return use(active)
    if edge_mode == "miss":
        known = ""
    if known and subject == note_subject and (edge_mode == "match" or not active):
        for t in pool:
            if t.key == known:
                return use(t)
        return new("recall", known)
    words = terms(focus[:600])
    reference = object_reference(focus) if recall else None
    ranking = []
    for t in pool:
        text = "\n".join([t.anchor] + [v["content"] for v in t.messages if v["role"]=="user"])
        score = int(bool(reference.search(text))) if reference else len(words & terms(text))
        ranking.append((score, t))
    score = max((value for value, _ in ranking), default=0)
    winners = [t for value,t in ranking if value == score and value]
    if recall:
        if len(winners) == 1:
            return use(winners[0])
        if len(winners) > 1 or edge_mode in {"ambiguous", "miss"}:
            return new("clarify")
        named = re.sub(r"那道|一下|继续|刚才|之前|上次|上回|那个|第一|一道|那一|[的那道题了呢吧，。？、\s]", "", _SUBJECT.sub("", focus))
        if marks and words and len(named) >= 2 and not known and pool:
            return new("clarify")
        if known and subject == note_subject:
            return new("recall", known)
        if len(pool) == 1:
            # Never join a specific new subject to the only old conversation.
            if subject == pool[0].subject or not explicit and subject == "general":
                return use(pool[0])
        if len(pool) > 1:
            return new("clarify")
        return new("recall" if note_subject and subject == note_subject else "fresh")
    if (active and not explicit and not known and not recall and not _NEW_REQUEST.search(focus)
            and correction and edge_mode not in {"miss","ambiguous"}):
        # An adjacent correction may replace the very words and numbers used
        # as retrieval cues. Do not split it from an unambiguous active item.
        from services.formative import wants_space
        if wants_space(question) and (not winners or winners == [active]):
            return use(active)
    if active and active.subject == subject:
        # A natural follow-up takes precedence over a coincidental word in
        # an older exercise, e.g. “这两个速度为什么要相加？”.
        if _FOLLOW.search(focus) or not words:
            return use(active)
        if len(winners) == 1:
            return use(winners[0])
        if (not explicit and not _NEW_REQUEST.search(focus)
                and (len(focus) <= 14 or active.intent in ("plan", "language", "clarify"))):
            return use(active)
    if len(winners) == 1 and winners[0].subject == subject and not _NEW_REQUEST.search(focus):
        return use(winners[0])
    if edge_mode == "ambiguous" and _FOLLOW.search(focus) and not active:
        return new("clarify")
    return new()
