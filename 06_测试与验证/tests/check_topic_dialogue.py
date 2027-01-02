"""Opt-in public test. No image or account is read from the host."""
import base64
from difflib import SequenceMatcher
from io import BytesIO
import json
import re
import unicodedata
import uuid

from acceptance_budget import _budgeted
from check_evidence_dialogue import BUILD, _educator_receipt, _emit, _teach, capture_rejection
from check_formative_dialogue import Classroom, decode, failure, require, safe_answer


def _image():
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new("RGB", (840,480), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("DejaVuSans.ttf", 42)
    draw.rectangle((120,125,630,410), width=5, outline="black")
    draw.text((310,52),"17 cm",font=font,fill="black")
    draw.text((644,221),"9 cm",font=font,fill="black")
    data = BytesIO()
    image.save(data,"JPEG",quality=94)
    return "data:image/jpeg;base64,"+base64.b64encode(data.getvalue()).decode()


QUESTIONS = (
    "这张图表示一个长方形。请读出图中的两项标注，并据此算出面积。",
    "换一道数学题。抽球时，袋里有8个红球、5个蓝球，随机取一个。我打算把红球数除以蓝球数来求抽到红球的概率。只说分母应当代表什么。",
    "我重新读了抽球题，刚才写错了。袋里其实有6个红球，蓝球的个数不变。先别计算，请记住这个更正。",
    "想先问一句法语。去面包店想买两个羊角面包，我说 Je voudrais deux croissants. 这样礼貌吗？",
    "回到刚才抽球的概率题。我更正以后红球和蓝球各有多少个？暂时别算概率。",
    "再换一道数学题。等差数列的首项为31，公差为4。只告诉我怎样得到第二项。",
    "我想接着上次数学那道题。你还记得吗？",
    "我指的是袋里抽球的概率题。只用我更正后的条件，算出随机抽出一个红球的概率，并说明分母的含义。",
    "先不算了，回到面包店那句话。我要买的是什么，买几个？只用法语回答。",
    "换个话题。三羧酸循环为什么能够反复进行？请直接解释这个过程。",
    "我明天在法语课上要介绍自己。我有点紧张，只有十分钟。先帮我看看 Je suis de Shanghai. 这样说合适吗？再帮我安排这十分钟，介绍的内容我想自己写。",
    "先不排计划了。刚才那句如果是在回答‘你从哪里来’，我改成 Je viens de Shanghai. 有什么区别？请用中文解释，别替我写整段。",
)


CHAT = (
    ("你是谁", "introduction"), ("你能做什么", "capability"), ("你有哪些功能", "capability"),
    ("你是谁", "introduction"), ("你是谁啊", "introduction"), ("你是谁", "introduction"),
)


def _chat_receipt(raw, room, token, row, previous):
    """No classroom stages for self-description. Never forward a raw receipt to the report."""
    parts, done = [], None
    for frame in raw.replace("\r\n", "\n").strip().split("\n\n"):
        name, _, payload = frame.partition("\ndata: ")
        require(done is None and name in {"event: presentation", "event: done"},
                "闲聊出现多余阶段或终止事件")
        data = json.loads(payload)
        require(isinstance(data, dict), "闲聊回执格式错误")
        if name == "event: presentation":
            require(isinstance(data.get("content"), str)
                    and set(data) <= {"content", "step_id", "step_type"}, "闲聊正文结构异常")
            parts.append(data["content"])
        else:
            done = data
    require(done is not None and done.get("build") == BUILD, "闲聊构建版本或终止事件异常")
    row["build"] = BUILD
    issues = row["review"]
    if done.get("status") == "failed":
        capture_rejection(raw, row)
        row["status"] = "failed"
        issues.append("闲聊未交付完整答复")
        if parts:
            issues.append("拒绝后不应出现正文")
        return
    answer = "".join(parts).strip()
    require(done.get("status") == "completed" and not done.get("error") and answer, "闲聊未完成")
    row["status"] = "completed"
    if any(k in done for k in ("teaching_stages", "educator", "teaching_decision", "teaching_skill")):
        issues.append("闲聊回执混入教学流程")
    if any(k.startswith("_") or k in {"notes", "study_note", "memory_source", "messages",
                                      "prompt", "learner_id", "history"} for k in done):
        issues.append("闲聊回执带有非公开字段")
        return
    model = done.get("model")
    if not isinstance(model, str) or "deepseek" not in model.lower():
        issues.append("缺少真实模型回执")
    else:
        row["model"] = "deepseek"
    for key in ("inference_calls", "total_tokens"):
        value = done.get(key)
        if type(value) is int and value > 0:
            row[key] = value
        else:
            issues.append("缺少有效的推理用量回执")
    route = done.get("conversation")
    row["conversation"] = route if route in ("introduction", "capability", "conversation") else None
    if row["conversation"] != row["expected_conversation"]:
        issues.append("闲聊目的与实际回答路径不符")
    info = done.get("intent_attention")
    if (isinstance(info, dict) and info.get("applied") is True
            and type(info.get("fragments")) is int and info["fragments"] == 0):
        row["attention_fragments"] = 0
    else:
        issues.append("闲聊没有提供有效的意图注意力回执")
    row["memory_saved"] = done.get("memory_saved") is True
    if done.get("memory_saved", False) is not False or done.get("memory_used", False) is not False:
        issues.append("闲聊不应读写学习摘要")
    secrets = [room.uid, room.lesson, token, *room.account.values(), *(c.value for c in room.jar)]
    if any(s and s in raw for s in secrets) or re.search(
            r"_student_input|_study_note|data:image/|<think>|系统提示词|\b(?:Bearer|sk-\w{12,})", answer, re.I):
        issues.append("闲聊疑似包含内部数据，已隐去正文")
        return
    row["answer"] = safe_answer(answer, room, token)
    normalized = re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", answer).casefold())
    for turn, old in previous:
        if normalized == old or (min(len(normalized), len(old)) >= 25
                                  and SequenceMatcher(None, normalized, old).ratio() >= 0.92):
            issues.append(f"正文与第{turn}轮相同或高度重复，请复核")
            break
    previous.append((row["turn"], normalized))


def _chat_turns(room, tokens, header, *, prompts=CHAT, offset=len(QUESTIONS)):
    require(len(tokens) == len(prompts), "闲聊额度数量不匹配")
    problems, previous = False, []
    before = room.call("GET", "study")
    require(before["enabled"], "闲聊前未开启摘要")
    for n, ((question, expected), token) in enumerate(zip(prompts, tokens), offset+1):
        row = dict(turn=n, mode="chat", question=question, expected_conversation=expected, review=[])
        try:
            room.http.addheaders.append(header)
            try:
                raw = room.call("POST", "teach/stream", dict(
                    learner_id=room.uid, lesson=room.lesson, subject="general", mode="chat",
                    concept=question, interactive=False, attempt_token=token))
            finally:
                room.http.addheaders.remove(header)
            _chat_receipt(raw, room, token, row, previous)
        except Exception as exc:
            row.update(status="failed")
            row["review"].append(failure(exc))
        after = room.call("GET", "study")
        row["notes"] = len(after["notes"])
        if not after["enabled"] or after["notes"] != before["notes"]:
            row["review"].append("闲聊改变了摘要或授权")
        _emit(row)
        problems |= bool(row["review"])
    return problems


AFFECTION = (
    "最近我学习时很难集中注意力，想聊一聊。",
    "我坐下来读书，读了两三页才发现一直在想昨天和朋友说过的话。先听我说，别急着教我方法。",
    "我有点后悔当时说话太重，又不知道怎么开口。现在只想把这件事说出来，不用再问我。",
)


def _affection_turns(room, tokens, header, *, offset=len(QUESTIONS)+len(CHAT)):
    require(len(tokens) == len(AFFECTION), "倾诉额度数量不匹配")
    before = room.call("GET", "study")
    require(before["enabled"], "倾诉前未开启摘要")
    problems = False
    for i, (question, token) in enumerate(zip(AFFECTION, tokens), 1):
        issues = []
        row = dict(turn=offset+i, mode="affection", question=question, review=issues)
        try:
            room.http.addheaders.append(header)
            try:
                reply = room.call("POST", "affection", dict(learner_id=room.uid, lesson=room.lesson,
                    text=question, mode="affection", attempt_token=token))
            finally:
                room.http.addheaders.remove(header)
            require(reply.get("build") == BUILD and reply.get("mode") == "affection"
                    and not reply.get("error"), "倾诉模式或构建不符")
            row["build"] = BUILD
            answer = reply["presentations"][0]["content"]
            require(isinstance(answer, str) and answer.strip(), "倾诉回复缺失")
            private = [room.uid, room.lesson, token, *room.account.values(), *(c.value for c in room.jar)]
            raw = json.dumps(reply, ensure_ascii=False)
            if (any(key in reply for key in ("learner", "learner_id", "session_id", "_study_note", "history"))
                    or any(v and v in raw for v in private)
                    or re.search(r"系统提示词|<think>|(?:user|learner)_id|web_[a-z0-9]{10,}", answer, re.I)):
                issues.append("倾诉回执疑似包含身份或内部数据，已隐去正文")
            else:
                row["answer"] = safe_answer(answer, room, token)
            if re.search(r"你说明你|散掉|你说你说|你描述你|你提到你提到", answer):
                issues.append("倾诉回应出现机械复述或不当措辞")
            questions = len(re.findall(r"[？?]+", answer))
            if questions > 1 or (questions and re.search(r"还是.{1,46}还是", answer)):
                issues.append("倾诉回应连续追问或堆叠选项")
            if i == 3 and questions:
                issues.append("学生已要求停止追问")
            if reply.get("memory_used") or reply.get("memory_saved"):
                issues.append("倾诉不应读写学习摘要")
            row.update(status="completed", questions=questions)
        except Exception as exc:
            row["status"] = "failed"
            issues.append(failure(exc))
        after = room.call("GET", "study")
        row["notes"] = len(after["notes"])
        if not after["enabled"] or after["notes"] != before["notes"]:
            issues.append("倾诉改变了学习摘要或授权")
        _emit(row)
        problems |= bool(issues)
    return problems


def run_topics(query):
    def exercise(issue):
        room = Classroom()
        image = _image()
        room.uid = room.call("POST", "register", room.account)["user_id"]
        room.path = "profile/"+room.uid
        tokens = [str(uuid.uuid4()) for _ in range(len(QUESTIONS)+len(CHAT)+len(AFFECTION)+1)]
        problems = False
        header = ("X-PAEG-Quota","acceptance")
        try:
            issue(room.uid, tokens)
            room.call("PUT", room.path, dict(grade_level="high_school", self_description="我希望老师尊重我临时改变话题的意愿。"))
            require(room.call("PUT","study",dict(enabled=True))["enabled"], "摘要未开启")
            for endpoint in ("ocr", "diagram"):
                data = {"image":image}
                if endpoint == "diagram":
                    data["attempt_token"] = tokens[-1]
                    room.http.addheaders.append(header)
                try:
                    result = room.call("POST",endpoint,data)
                    body = result.get("text","")
                    print("image", endpoint, "read17", "17" in body, "read9", "9" in body,
                          "engine",result.get("engine") in ("deepseek-flash","RapidOCR"), flush=True)
                except Exception as exc:
                    print("image",endpoint,failure(exc),flush=True)
                    problems = True
                finally:
                    if header in room.http.addheaders:
                        room.http.addheaders.remove(header)
            require(not room.call("GET","study")["notes"],"转录不应产生学习记录")
            for n, (q,t) in enumerate(zip(QUESTIONS,tokens),1):
                issues = []
                row = dict(turn=n, question=q, review=issues)
                if n == 7:
                    before = room.call("GET","study")
                    room.logout()
                    room.login()
                    row["notes_restored"] = before == room.call("GET","study") and bool(before["notes"])
                    require(row["notes_restored"], "摘要未恢复")
                try:
                    if n == 1:
                        room.http.addheaders.append(header)
                        try:
                            raw = room.call("POST","teach/stream",dict(learner_id=room.uid,lesson=room.lesson,
                                subject="general",mode="teach",concept=q,attempt_token=t,image=image))
                        finally:
                            room.http.addheaders.remove(header)
                        capture_rejection(raw,row)
                        answer, receipt = decode(raw)
                        if not receipt.get("image_used") or "153" not in answer:
                            issues.append("请核对原图读取与面积")
                    else:
                        answer, receipt = _teach(room,q,t,row)
                    require(receipt.get("build")==BUILD, "构建版本不一致")
                    _educator_receipt(receipt,row)
                    mode = receipt.get("topic_route")
                    row.update(build=BUILD,answer=safe_answer(answer,room,t),memory_saved=bool(receipt.get("memory_saved")),
                        memory_used=bool(receipt.get("memory_used")),image_used=bool(receipt.get("image_used")),
                        route=mode if mode in ("fresh","follow","resume","recall","isolated","clarify","clarification") else "")
                    if n==5 and (not all(k in answer for k in ("6","5")) or "8个红球" in answer):
                        issues.append("须复核更正及保留条件")
                    if n==7 and (mode!="clarify" or row["memory_used"]):
                        issues.append("指代不明时须澄清")
                    if n==8 and (not all(k in answer for k in ("6","11")) or not row["memory_used"]):
                        issues.append("须复核跨登录概率")
                    if n==9 and not re.search("(?:deux|2) croissants",answer,re.I):
                        issues.append("须复核跨学科回忆")
                    if n==10 and re.search("好比|就像|你.{0,8}卡住|还是.+？",answer):
                        issues.append("须复核类比或猜测")
                    if n>=11 and "attention_fragments" not in row:
                        issues.append("缺少意图注意力回执")
                except Exception as exc:
                    issues.append(failure(exc))
                row["notes"] = len(room.call("GET","study")["notes"])
                _emit(row)
                problems |= bool(issues)
            split = len(QUESTIONS)+len(CHAT)
            problems |= _chat_turns(room, tokens[len(QUESTIONS):split], header)
            problems |= _affection_turns(room, tokens[split:-1], header)
        finally:
            room.cleanup()
        return problems
    return _budgeted(query,(len(QUESTIONS)+len(CHAT)+len(AFFECTION)+1,),exercise)
