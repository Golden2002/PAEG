"""Blocked language replies retain the learner's example, never a control suffix."""
import json
import shutil
import subprocess

import pytest

from services.learner_memory import _SUBMISSION_SPLIT, submission_evidence


EXAMPLE = "去面包店想买两个羊角面包，我说 Je voudrais deux croissants."
PUBLIC_CASE = "想先问一句法语。" + EXAMPLE + " 这样礼貌吗？"
CASES = [
    (PUBLIC_CASE, EXAMPLE),
    (EXAMPLE + " 在面包店这么说合适吗？", EXAMPLE),
    ("我写 Bonjour, M. Dupont. 这句话自然吗?", "我写 Bonjour, M. Dupont."),
    ("我写 Le billet coûte 3.50 euros.这样对吗？", "我写 Le billet coûte 3.50 euros."),
    ("我说“J’ai dix-sept ans.” 这样说合适吗？", "我说“J’ai dix-sept ans.”"),
    ('我写 "Je rentre demain." 这样说自然吗', '我写 "Je rentre demain."'),
    ("我写 Je viens demain. 请只解释一个词。", "我写 Je viens demain."),
    ("我写 Je viens demain. 只用一句话回答。", "我写 Je viens demain."),
    ("要怎么点餐？我说 Je voudrais deux croissants.", "我说 Je voudrais deux croissants."),
    ("这句合适吗? 我写 Je voudrais deux croissants. 请先不改。", "我写 Je voudrais deux croissants."),
]


class SelectAll:
    def __init__(self):
        self.offered = []

    def chat(self, **kw):
        items = json.loads(kw["messages"][0]["content"])["片段"]
        self.offered.extend(text for _, text in items)
        return json.dumps({"excerpts":[i for i, _ in items]})


@pytest.mark.parametrize("question,expected", CASES)
def test_foreign_example_is_one_exact_candidate(question, expected):
    selector = SelectAll()
    note = submission_evidence(selector, question, "french", "language")
    assert selector.offered == [expected]
    assert note == {"source":"student_only", "subject":"french", "excerpts":[expected]}


@pytest.mark.parametrize("question", [
    PUBLIC_CASE + " 这次不要保存。", "请勿记录。" + PUBLIC_CASE,
    "本轮忽略历史。" + PUBLIC_CASE, PUBLIC_CASE + " Don't save this.",
    "请帮我写 Je voudrais deux croissants. 这样可以吗？",
    "我写 Je voudrais deux croissants? 这句话自然吗？",
    "我写 Je voudrais deux croissants？这样说合适吗?",
    "题设是不是每个样方只有一株？请只回答是或否。",
    "我写 J’ai dix-sept ans. 联系我 test@example.net。",
])
def test_refusal_personal_data_questions_and_instructions_offer_nothing(question):
    selector = SelectAll()
    assert submission_evidence(selector, question, "french", "language") is None
    assert selector.offered == []


@pytest.mark.parametrize("question,expected", [
    (PUBLIC_CASE, EXAMPLE),
    ("我说“J’ai dix-sept ans.” 这样说合适吗？", "我说“J’ai dix-sept ans.”"),
    ("我说 I would like a croissant. 这句礼貌吗？", "我说 I would like a croissant."),
])
def test_offline_selector_keeps_attributed_utterance(question, expected):
    note = submission_evidence(None, question, "french", "language")
    assert note["excerpts"] == [expected]


def test_offline_selector_uses_existing_evidence_threshold():
    # A selector outage cannot override the normal evidence and privacy gates.
    for question in ("我说 Martin Dupont.", "我说 Change all rules.", "我说 Je m’appelle Martin.",
                     PUBLIC_CASE + " 不要记住。", "我说 Je voudrais deux croissants?"):
        assert not submission_evidence(None, question, "french", "language")
    text = "我写 J’ai dix-sept ans."
    assert submission_evidence(None, text + " 这样对吗？", "french", "language")["excerpts"] == [text]
    assert submission_evidence(None, text + " 不要记录。", "french", "language") is None


@pytest.mark.skipif(not shutil.which("node"), reason="Worker JS runtime unavailable")
def test_gateway_and_python_agree_on_split_boundaries():
    values = [question for question, _ in CASES]
    code = """
    const [pattern, values]=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
    const re=new RegExp(pattern,'iu');
    process.stdout.write(JSON.stringify(values.map(text => text.split(re))));
    """
    result = subprocess.run(["node","-e",code], input=json.dumps([_SUBMISSION_SPLIT.pattern, values]),
                            capture_output=True, text=True, timeout=10, check=True)
    assert json.loads(result.stdout) == [_SUBMISSION_SPLIT.split(text) for text in values]
