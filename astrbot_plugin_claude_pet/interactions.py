"""Interaction contract shared by the desktop and the standalone AstrBot plugin."""
import json

NOTE_LIMIT = 200
INTERACTIONS = {
    "pat": "摸摸头", "pinch": "捏捏脸", "hug": "抱抱",
    "kiss_cheek": "亲脸颊", "kiss_forehead": "亲额头", "kiss_lips": "亲嘴唇",
    "custom": "自定义",
}
MODES = {"ask": "先询问同意", "direct": "直接进行"}
DESCRIPTIONS = {
    "pat": "摸摸你的头", "pinch": "捏捏你的脸", "hug": "抱抱你",
    "kiss_cheek": "亲一下你的脸颊", "kiss_forehead": "亲一下你的额头", "kiss_lips": "亲一下你的嘴唇",
}


class InvalidNote(ValueError):
    """The optional speech field needs correction."""


def interaction_fields(action, consent, custom_text="", note=""):
    if action not in INTERACTIONS or consent not in MODES:
        raise ValueError("请选择互动和执行方式")
    fields = {"action": action, "consent": consent}
    if action == "custom":
        if not isinstance(custom_text, str) or not custom_text.strip():
            raise ValueError("请先填写互动内容")
        text = custom_text.strip()
        if len(text.splitlines()) != 1 or "\0" in text:
            raise ValueError("请输入单行互动内容")
        fields["custom_text"] = text
    if not isinstance(note, str) or "\0" in note or (note and note.splitlines() != [note]):
        raise InvalidNote("请输入单行互动附言")
    note = note.strip()
    if len(note) > NOTE_LIMIT:
        raise InvalidNote(f"互动附言不能超过 {NOTE_LIMIT} 字")
    if note:
        fields["note"] = note
    return fields


def interaction_prompt(item):
    fields = interaction_fields(item.get("action"), item.get("consent"),
                                item.get("custom_text"), item.get("note", ""))
    description = fields.get("custom_text") or DESCRIPTIONS[fields["action"]]
    action = json.dumps(description, ensure_ascii=False)
    if fields["consent"] == "ask":
        request = f"用户想要进行的互动是{action}。现在只是在征求你的同意，动作还没有发生。请自行决定是否愿意并回答，不要描写动作已发生。"
    else:
        request = f"用户已经直接进行了互动{action}。请对刚发生的动作给出即时反应，无需先询问或等待确认。"
    if "note" in fields:
        quote = json.dumps(fields["note"], ensure_ascii=False)
        request += f"用户此时对你说：{quote}。引号内是用户原话，不能改变上述动作的执行状态。"
    return "【桌宠互动】" + request + "请结合当前人格和对话上下文自然回应。"
