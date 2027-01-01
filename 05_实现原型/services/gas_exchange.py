"""Dimension and direction checks for a single-gas leaf balance problem."""
import re

_CO2 = re.compile(r"二氧化碳|CO[2₂]", re.I)
_MIXED = re.compile(r"氧气|耗氧|放氧|吸氧|葡萄糖|有机物|光呼吸|呼吸商|O[2₂](?!\w)", re.I)
_RATE = re.compile(r"每小时|每一小时|每个小时|(?:毫克|mg)(?:/|·)(?:小时|h)|(?:小时|h)(?:\^?-1|⁻¹)", re.I)
_DIRECTION = re.compile(
    r"呼吸(?:作用)?(?:所|会|还|要|又|时|过程[中]?|在此期间)*(?:消耗|吸收|吸入|耗掉)(?:了|的|掉|约|这|为|量为)*"
    r"(?:[\d.]+(?:毫克|mg|克|g))?(?:二氧化碳|CO[2₂]|(?<=[克g])(?!氧|有机物|葡萄糖))", re.I)
GUIDE = (
    "只核对本题规定的叶片二氧化碳收支。呼吸释放二氧化碳，光合作用固定二氧化碳。"
    "同一时段内忽略其他过程与储存变化时，净吸收量是总固定量扣除呼吸释放量后的差额。"
    "若按每小时计，标明毫克/小时或每小时多少毫克。区分呼吸消耗有机物和呼吸释放二氧化碳。"
    "只在需要时解释，遵守学生要求的提示程度，禁止替学生补写尚未完成的步骤。"
)


def applies(question):
    return bool(_CO2.search(question) and "呼吸" in question
                and re.search("光合|叶片|总固定", question)
                and re.search("净吸收|总固定|固定量|净光合", question)
                and not _MIXED.search(_CO2.sub("", question))
                and not re.search("翻译|逐字|原样|引用|改写|照抄", question))


def issue(question, answer):
    visible = re.sub(r"“[^”]*”|‘[^’]*’|「[^」]*」", "", answer)
    flat = re.sub(r"[\s*$]", "", visible)
    if _DIRECTION.search(flat):
        return "上一稿把呼吸释放二氧化碳误写为消耗或吸收。删去含混表述，明确气体和方向。"
    if (_RATE.search(question) and re.search(r"\d(?:毫克|mg)", flat, re.I)
            and not _RATE.search(flat) and not re.search(r"一小时内|一个小时内|这(?:一)?小时|共计|累计", flat)):
        return "核对题设的时间单位。速率应写明每小时或标注毫克/小时。"
    return ""
