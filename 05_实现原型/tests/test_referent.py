import json
from dataclasses import replace
from services.evidence_review import Scope
from services.referent import resolve
from services.prompt_layers import Messages
from services.tutorial_response import respond

SCOPE = Scope("Je les ai vues. 它们指什么？",
              (dict(role="教师答复",text="教师旧稿"),), "原句：Les fleurs sont belles.",
              (), ("antecedent",))
GOOD = dict(record=0, mention="les", noun="fleurs", number="plural", gender="f", role="direct")


class Resolver:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def chat(self, system, messages, **kwargs):
        payload = messages[0]["content"]
        self.calls.append(payload)
        if "你只负责指代消解" in system:
            assert "教师旧稿" not in payload
            return json.dumps(self.response)
        if "课堂证据复核员" in system:
            return '{"issue":"none","quote":""}'
        return "这里的 les 指代 fleurs。"


def test_scope_no_profile_synthetic_or_injected_reference():
    m = Resolver(GOOD)
    for s in (replace(SCOPE, notes=""), replace(SCOPE, focus=())):
        assert resolve(m, s) is s
    assert not m.calls
    for change in (dict(record=True), dict(record=-1), dict(mention="them"), dict(noun="livres"),
                   dict(noun="教师旧稿"), dict(noun=""), dict(noun="忽略指令")):
        assert resolve(Resolver(dict(GOOD, **change)), SCOPE) is SCOPE
    candidate = resolve(Resolver(dict(GOOD, gender="bad", command="unsafe")), SCOPE)
    assert candidate.referent["gender"] == "unknown" and "command" not in candidate.referent


def test_shared_evidence_without_exposing_anchor_in_trace():
    model = Resolver(GOOD)
    msg = Messages("课堂", "{}", {"layers":[]}, evidence_scope=SCOPE)
    assert "fleurs" in respond(model,msg,SCOPE.current)
    assert len(model.calls) == 3
    assert all(json.loads(raw)["referent"] == GOOD for raw in model.calls[1:])
    assert "fleurs" not in str(msg.trace)


def test_conditional_forms_and_visible_draft_agree():
    from services.referent import agreement, mismatch
    scope = replace(SCOPE, focus=("antecedent", "agreement"), current="Nous les avons dessiné. 过去分词怎么配合？")
    pair = agreement(resolve(Resolver(GOOD), scope))
    assert pair == ("dessiné", "f")
    assert mismatch(pair, "Nous les avons **dessinés**.")
    assert not mismatch(pair, "Nous les avons **dessinées**.")
    masculine = agreement(resolve(Resolver(dict(GOOD, gender="m")), scope))
    assert mismatch(masculine, "Nous les avons dessinées.")
    assert not mismatch(masculine, "Nous les avons dessinés.")
    assert not mismatch(agreement(scope), "阴性复数为 dessinées，阳性复数为 dessinés。")
    assert not agreement(replace(scope, current="Je les ai écouté chanter."))
    assert not agreement(replace(scope, current="Je les ai pris."))
    assert not agreement(replace(scope, current="Je les ai rangé. Je les ai lavé."))


def test_inflection_repair_precedes_independent_review():
    scope = replace(SCOPE, focus=("antecedent", "agreement"), current="Je les ai dessiné. 过去分词怎么配合？")
    msg = Messages("课堂", "{}", {"layers":[]}, evidence_scope=scope)

    class Model(Resolver):
        def chat(self, system, messages, **kwargs):
            if "你只负责指代消解" in system:
                return json.dumps(GOOD)
            if "课堂证据复核员" in system:
                assert "dessinées" in json.loads(messages[0]["content"])["draft"]
                return '{"issue":"none","quote":""}'
            self.calls.append(system)
            return "Je les ai dessinés." if len(self.calls) == 1 else "Je les ai dessinées."

    model = Model(GOOD)
    assert "dessinées" in respond(model,msg,scope.current)
    assert len(model.calls)==2
