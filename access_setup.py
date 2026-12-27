"""First-run and settings wizards. Keep both modes in the existing local file."""
import json
from pathlib import Path
import re
import secrets
import socket
import tempfile
import tkinter as tk
from tkinter import filedialog, messagebox

import agent_link
import agent_pictures
import agy_interaction
from profiles import read_profiles
from ui_panels import EXPRESSION_SETUP_HINT, Form, mode_choices, show_error
import ui_theme as ui


def _picture_prompt(port):
    pictures = "\n".join(f"![]({url})" for url in agent_pictures.urls(port))
    prompt = (
        "【小克桌宠表情规则】\n"
        "普通对话的最终回复，按语气从下面八张 Markdown 图片中只选一张，原样放在回复末尾，"
        "在正文后换行，图片单独占一行，图后不再追加文字。方括号必须留空，绝不附加情绪名称、说明或其他情绪文字。"
        "不要给图片加代码围栏、引号或文字标记。"
        "自然语气、情绪不确定或要求严格格式时不要附图。附图只需输出 Markdown，"
        "不要为附图调用工具、访问地址、读取文件或另发消息。\n" + pictures
    )
    return prompt


def expression_prompt(pairs, port, *, app=None):
    if app == "claude":
        cues = "、".join(agent_link.CC_CUES)
        prompt = (
            "【小克桌宠表情规则】\n"
            "回复有明确情绪时，选一个最贴切的标签，原样放在最后一句的标点后，不换行。\n"
            + cues + "\n"
            "例如「好呀，明天见。〔开心〕」。每次最多一个，不解释标签，不另加台词。"
            "语气平常、情绪不明确、代码或严格格式的回复都省略标签。"
            "不要为表情插图、发链接、加英文标签、调用工具或另发消息。"
        )
    else:
        prompt = _picture_prompt(port)
    if not pairs:
        return prompt
    left, right = pairs[0]
    if app == "claude":
        return (prompt + f"\n其他动作和场景描写用{left}动作描写{right}，台词放在外面。"
                "句末情绪标签保持原样，不要再套一层符号。")
    return (prompt + f"\n动作、神态和场景补充使用以下格式：{left}动作描写{right}。"
            "只把描写放在这对符号里，台词放在外面。")


def _access_form(parent, title, height):
    # Match the settings page's 400-wide content area and 24-unit margins.
    return Form(parent, title, "link", height, width=448)


def mode_of(data):
    if not isinstance(data, dict):
        raise ValueError("本机连接配置格式无效。")
    mode = data.get("access_mode", "astrbot")
    if mode not in ("astrbot", "agent"):
        raise ValueError("接入模式无效，请检查 local-settings.json。")
    return mode


def validate_connection(data, *, allow_ephemeral=False):
    mode = mode_of(data)
    port = data.get("port")
    if type(port) is not int or not (0 if allow_ephemeral else 1) <= port <= 65535:
        raise ValueError("请检查 local-settings.json，端口须为 1～65535 的整数。")
    if mode == "agent":
        token = data.get("agent_token")
        if (not isinstance(token, str) or not re.fullmatch(r"[!-~]{32,}", token)
                or token == data.get("secret")):
            raise ValueError("Agent 接入口令无效，请检查本机连接配置。")
    else:
        token = data.get("secret")
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._~!$&'()*+,;=:@-]+", token):
            raise ValueError("QQ 桥接口令为空或含无效字符，请检查本机连接配置。")
        api = data.get("napcat_image_api")
        if api is not None and (not isinstance(api, dict) or any(
                not isinstance(api.get(k, ""), str) for k in ("url", "token", "cache_dir"))):
            raise ValueError("请检查 local-settings.json 中的 napcat_image_api 图片配置。")
    return mode


def write_access(folder, data):
    path = folder / "local-settings.json"
    # A same-directory temporary file keeps the previous settings on write errors.
    stream = tempfile.NamedTemporaryFile(dir=folder, delete=False, mode="w", encoding="utf-8")
    temporary = Path(stream.name)
    try:
        with stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def agent_prompt(folder, port):
    client = folder / "agent_client.py"
    python = agent_link.helper_executable().replace("'", "''")
    script = str(client).replace("'", "''")
    return (
        "请为我使用的本机 Agent 应用接入小克桌宠。目标是把我明确选择的这段对话同步给小克，"
        "不需要 QQ、NapCat 或 AstrBot。请先判断本应用支持的正式钩子、扩展或本地工具。\n\n"
        f"本机助手脚本为「{client}」，服务位于 http://127.0.0.1:{port}/agent/v1。"
        f"先在 PowerShell 中执行以下自检，验证连接并读取可用表情。\n& '{python}' '{script}' --check\n"
        "脚本自动处理本机认证，无需读取或展示配置和令牌。不要把私聊、凭据、工具输出或内部推理上传给其他服务。\n\n"
        "每个事件单独执行一次该脚本（去掉 --check），通过 UTF-8 标准输入传一个 JSON 对象，"
        "不要把原始消息拼成命令。正文最多 8192 字，表情请从自检结果选，缺省 neutral。"
        '每轮使用唯一英文数字 turn_id（如 UUID），同轮沿用该值。示例：\n'
        '{"type":"user","turn_id":"t1","text":"你好"}\n'
        '{"type":"thinking","turn_id":"t1"}\n'
        '{"type":"reply","turn_id":"t1","text":"你好呀！","expression":"happy"}\n'
        "用户消息会自动进入思考，thinking 可选。只在最终回复时发一次 reply，"
        "text 仅传要显示的台词，省略动作和场景描写，每轮用 expression 指定表情。"
        '若失败或取消，改发 {"type":"end","turn_id":"t1"}。'
        "若我明确要求接收桌宠主动互动，才使用 --take 取走待处理动作，以动作 id 作为回复的 turn_id。"
        "仅限一个适配器轮询。ask 表示仅询问同意，direct 表示动作已发生，附言按用户原话处理。"
        "先用虚构内容测试，说明接入位置、作用范围和关闭方法。若不支持自动钩子，"
        "请提供可用的手动调用方案并说明限制，不要声称已自动同步。"
    )


def configure(parent, folder, existing, mode):
    draft = dict(existing)
    if mode == "agent" and "port" not in draft:
        # A fresh Agent copy can coexist with a running QQ installation.
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", 18765))
            except OSError:
                probe.bind(("127.0.0.1", 0))
            draft["port"] = probe.getsockname()[1]
    draft.setdefault("port", 18765)
    draft["access_mode"] = mode
    if mode == "agent":
        draft.setdefault("agent_token", secrets.token_urlsafe(32))
        accepted = agent_steps(parent, agent_prompt(folder, draft["port"]))
    else:
        draft.setdefault("secret", secrets.token_urlsafe(24))
        accepted = qq_steps(parent, draft)
    return draft if accepted else None


def first_run(root, folder):
    path = folder / "local-settings.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        validate_connection(data)
        return data
    while True:
        picker = _access_form(root, "欢迎使用小克桌宠", 358)
        picker.label(24, 96, "选择接入方式", 16, bold=True)
        mode_choices(picker, 153, picker.accept)
        picker.label(24, 319, "之后可在「显示设置 → 接入」切换。", 12, color=ui.MUTED)
        picker.modal(None)
        if not picker.result:
            return None
        draft = configure(root, folder, {}, picker.result)
        if draft:
            validate_connection(draft)
            write_access(folder, draft)
            return draft


def qq_steps(parent, data):
    form = _access_form(parent, "AstrBot + NapCat 接入", 448)
    sheet = form.sheet
    locked = "profiles" in data

    try:
        if locked:
            profile = next(iter(read_profiles(data).values()))
            bot = str(profile.bot)
            peer = str(profile.peer)
        else:
            bot = str(data.get("bot", "") or "")
            peer = str(data.get("peer", "") or "")
        port = str(data["port"])
        secret = str(data["secret"])
        url = f"http://127.0.0.1:{port}/onebot/{secret}"
    except (KeyError, ValueError, TypeError, AttributeError, StopIteration):
        show_error("配置读取失败", "请检查会话配置、接入端口和口令。", parent=form)
        form.destroy()
        return False

    pages = []
    current = 0
    existing = set(sheet.find_all())

    def save_page():
        nonlocal existing
        items = set(sheet.find_all())
        pages.append(items - existing)
        existing = items

    def copy_text(value, feedback, message):
        try:
            sheet.clipboard_clear()
            sheet.clipboard_append(value)
            sheet.itemconfigure(feedback, text=message)
        except tk.TclError:
            show_error("复制失败", "无法访问剪贴板，请稍后重试。", parent=form)

    def show_page(index):
        nonlocal current
        current = index
        for i, items in enumerate(pages):
            state = "normal" if i == index else "hidden"
            for item in items:
                sheet.itemconfigure(item, state=state)
        sheet.focus_set()
        if index == 0 and not locked:
            bot_entry.focus_set()

    def advance():
        nonlocal bot, peer
        if current == 0:
            if not locked:
                bot = bot_entry.get().strip()
                peer = peer_entry.get().strip()
            if not all(n.isascii() and n.isdecimal() for n in (bot, peer)):
                show_error("QQ 号有误", "两个 QQ 号都需要填写，且只能使用数字 0 到 9。", parent=form)
                return
            if bot.lstrip("0") == peer.lstrip("0"):
                show_error("QQ 号重复", "机器人 QQ 和聊天对象 QQ 必须不同。", parent=form)
                return
            sheet.itemconfigure(bot_value, text=bot)
            sheet.itemconfigure(peer_value, text=peer)

        if current == 3:
            form.accept(True)
        else:
            show_page(current + 1)

    def heading(number, title):
        form.label(24, 100, f"{number} / 4", 13, bold=True, color=ui.WALNUT)
        form.label(82, 100, title, 16, bold=True)
        if number > 1:
            form.button(376, 100, "上一步", lambda: show_page(current - 1),
                        width=88, height=30, size=12)

    heading(1, "核对 QQ 号")
    form.label(24, 141,
               "当前仅展示第一会话，原有会话配置将保留。"
               if locked else "请填写机器人和聊天对象各自的 QQ 号。",
               12, color=ui.MUTED)
    bot_entry = form.entry("机器人 QQ（NapCat 登录账号）", 166, bot)
    peer_entry = form.entry("聊天对象 QQ（你的账号）", 240, peer)
    if locked:
        bot_entry.configure(state="readonly")
        peer_entry.configure(state="readonly")
    form.label(24, 330, "两个账号必须不同，仅支持半角数字。",
               12, color=ui.MUTED)
    form.actions("下一步", advance)
    save_page()

    heading(2, "配置 NapCat")
    form.label(24, 145, "打开 NapCat 网络配置，新增 HTTP 客户端。")
    form.label(24, 179, "将以下地址粘贴到上报地址中。", 12, color=ui.MUTED)
    form.box((24, 198, 316, 238), radius=8)
    address = tk.Entry(
        sheet, font=form.face(12), relief="flat", borderwidth=0,
        highlightthickness=0, fg=ui.INK, readonlybackground=ui.CARD
    )
    address.insert(0, f"http://127.0.0.1:{port}/onebot/••••••")
    address.configure(state="readonly")
    form.window(address, 170, 218, 272, 28)
    nap_feedback = form.label(24, 258, "", 12, color=ui.WALNUT)
    form.button(374, 218, "复制地址",
                lambda: copy_text(url, nap_feedback, "上报地址已复制"),
                width=100)
    form.label(24, 291, "消息格式选择「数组（Array）」。", bold=True)
    form.label(24, 322, "开启「上报自身消息」，启用客户端并保存。")
    form.label(24, 350, "地址包含接入口令，请勿公开分享。",
               12, color=ui.MUTED)
    form.actions("下一步", advance)
    save_page()

    heading(3, "配置 AstrBot")
    form.label(24, 142, "在 AstrBot 安装并打开「小克桌宠桥接」v0.11.2。")
    form.box((24, 164, 424, 274), radius=10)
    form.label(40, 186, "机器人 QQ", color=ui.MUTED)
    form.label(40, 219, "聊天对象 QQ", color=ui.MUTED)
    form.label(40, 252, "接入端口", color=ui.MUTED)
    bot_value = form.label(166, 186, bot, bold=True)
    peer_value = form.label(166, 219, peer, bold=True)
    form.label(166, 252, port, bold=True)
    form.button(365, 251, "复制口令", lambda: copy_text(secret, astr_feedback, "接入口令已复制"),
                width=96, height=30, size=12, background=ui.CARD)
    astr_feedback = form.label(24, 297, "绑定以上两个 QQ，填写端口并粘贴接入口令。",
                               12, color=ui.WALNUT)
    form.label(24, 338, "保存配置，然后重载插件。", bold=True)
    form.actions("下一步", advance)
    save_page()

    heading(4, "确认与测试")
    form.label(24, 148, "接入配置完成后，请按以下顺序测试。")
    form.box((24, 172, 424, 317), radius=10)
    form.label(40, 198, "1. 确认 NapCat 和 AstrBot 已启动。")
    form.label(40, 232, "2. 完成设置。若在运行中切换，请重开桌宠。")
    form.label(40, 266, "3. 右键打开「连接诊断」，测试本机接收。")
    form.label(40, 298, "4. 用个人 QQ 私聊机器人，检查双方气泡。")
    form.label(24, 345, "没有响应时，请核对上报地址、绑定账号和口令。",
               12, color=ui.MUTED)
    form.actions("确认完成", advance)
    save_page()

    show_page(0)
    form.modal(None if locked else bot_entry)
    if form.result is not True:
        return False
    if not locked:
        data["bot"] = bot
        data["peer"] = peer
    return True


def agent_steps(parent, prompt):
    form = _access_form(parent, "Agent 应用自由接入", 552)
    sheet = form.sheet

    def copy_prompt():
        try:
            sheet.clipboard_clear()
            sheet.clipboard_append(prompt)
            sheet.itemconfigure(feedback, text="提示词已复制，可以粘贴到 Agent 应用了。")
        except tk.TclError:
            show_error("复制失败", "无法访问剪贴板，请稍后重试。", parent=form)

    form.label(24, 89, "Claude Code  /  AGY（反重力）", 16, bold=True)
    form.label(24, 116, "直接点右下角「继续」，无需复制下方接入词。", 14, bold=True, color=ui.WALNUT)
    form.label(24, 140, "首次启动自动进入配对。以后从右键「连接诊断」进入。", 12, color=ui.MUTED)
    form.box((24, 158, 424, 218))
    form.label(36, 176, "启用情绪表情 · 配对后点「复制表情提示词」", 13, bold=True)
    form.label(36, 200, EXPRESSION_SETUP_HINT, 12, color=ui.WALNUT)
    form.label(24, 248, "Codex 等其他应用", 14, bold=True)
    form.button(368, 248, "复制接入词", copy_prompt, width=112)

    form.box((24, 278, 424, 425), radius=10)
    frame = tk.Frame(sheet, bg=ui.CARD, borderwidth=0)
    scrollbar = tk.Scrollbar(frame, orient="vertical")
    content = tk.Text(
        frame, wrap="word", font=form.face(13),
        bg=ui.CARD, fg=ui.INK, relief="flat",
        borderwidth=0, highlightthickness=0,
        padx=form.p(4), pady=form.p(4),
        spacing3=form.p(4), selectbackground=ui.GOLD,
        selectforeground=ui.INK, yscrollcommand=scrollbar.set
    )
    scrollbar.configure(command=content.yview)
    scrollbar.pack(side="right", fill="y")
    content.pack(side="left", fill="both", expand=True)
    content.insert("1.0", prompt)
    content.configure(state="disabled")
    form.window(frame, 224, 351, 380, 127)

    feedback = form.label(24, 452, "Codex 等应用先复制，启动桌宠后粘贴到目标会话。",
                          12, color=ui.WALNUT)
    form.actions("继续", lambda: form.accept(True))
    form.modal(None)
    return form.result is True


def confirm_ag_reply(parent, candidate):
    form = _access_form(parent, "反重力 · 同步回复", 352)
    form.label(24, 95, "要同步 AI 的最终回复吗？", 16, bold=True)
    form.label(24, 123, f"当前会话  ·  {candidate[:8]}", 12, color=ui.MUTED)
    form.box((24, 146, 424, 264))
    form.label(40, 168, "含回复", 13, bold=True, color=ui.WALNUT)
    form.label(40, 194, "小克会读取每轮提问后新增的本机会话记录，", 13)
    form.label(40, 216, "只提取最终回复，跳过工具调用和思考内容。", 13)
    form.label(40, 243, "选择「仅提问和状态」不会读取会话记录。", 12, color=ui.MUTED)
    form.label(24, 283, "默认仅本次有效，可在「设置侧栏」选择记住。", 12, color=ui.WALNUT)
    cancel = form.button(60, 319, "取消", form.dismiss, 72, "plain")
    form.button(188, 319, "仅提问和状态", lambda: form.accept(False), 160)
    form.button(354, 319, "含回复", lambda: form.accept(True), 140)
    form.modal(cancel)
    return form.result


def ag_interaction_setup(parent, folder, link):
    form = _access_form(parent, "反重力 · 主动互动", 618)
    form.label(24, 96, "1   先配对并选择「含回复」", 15, bold=True)
    form.label(24, 125, "点击桌宠动作后，30 秒内在配对对话发送「小克互动」。", 12)
    script = folder/"agy_interaction.py"
    heading = form.label(24, 155, "", 15, bold=True)

    def installation_status():
        try:
            installed = agy_interaction.global_installed(script)
            status = "已安装" if installed else "未安装"
        except (ValueError, OSError, RuntimeError):
            status = "请检查路径或同名插件"
        form.sheet.itemconfigure(heading, text="2   全局互动侧栏 · " + status)

    installation_status()
    form.box((24, 177, 424, 306))
    for i, line in enumerate((
        "安装全局侧栏，移除旧项目版后重开反重力。",
        "仅在配对对话点「＋」→ 插件 → 小克互动。",
        "选下方自动恢复，或输入八位编号开启互动。",
        "保持侧栏打开，切换对话前请关闭互动。")):
        form.label(36, 199+i*28, line, 12)
    form.label(24, 330, "互动会调用模型，动作和附言会进入该对话历史。", 12, color=ui.WALNUT)
    form.line(354)
    form.label(24, 382, "3   重启后恢复 · 仅限当前配对", 15, bold=True)
    form.label(24, 448, "记住原会话及回复权限。暂停会保留，断开会清除。", 12)
    form.label(24, 474, "自动恢复需含回复。首次点击动作时验证原会话。", 12)
    feedback = form.label(24, 514, "", 12, color=ui.WALNUT)
    binding = link.binding

    def refresh(message=""):
        paired = (binding is link.binding and link.app == agent_link.AG
                  and link.phase in ("active", "paused"))
        remember.set_label(("✓ " if paired and link.remember else "") + "记住配对会话")
        auto.set_label(("✓ " if paired and link.auto_wake else "") + "自动恢复主动互动")
        if not paired:
            message = "请先返回连接诊断，确认配对后再开启。"
        elif not message:
            message = "当前会话 " + link.session[:8] + (" · 含回复" if link.read_reply else " · 仅提问和状态")
        form.sheet.itemconfigure(feedback, text=message)
        return paired

    def toggle(automatic):
        if not refresh():
            return
        if automatic and not link.read_reply:
            return refresh("自动恢复需重新配对并选择「含回复」。")
        if automatic and not link.remember:
            return refresh("请先开启「记住配对会话」。")
        if not link.set_memory(link.remember if automatic else not link.remember,
                               not link.auto_wake if automatic else False):
            return refresh(link.memory_error or "保存失败，请检查本机设置。")
        if not link.remember:
            return refresh("已忘记会话，当前配对仍有效。")
        refresh("已保存 · 保持原对话侧栏打开。" if link.auto_wake else "已保存 · 只恢复配对。")

    remember = form.button(116, 415, "记住配对会话", lambda: toggle(False), 184)
    auto = form.button(323, 415, "自动恢复主动互动", lambda: toggle(True), 202)
    refresh()

    def change(remove, *, legacy=False):
        if legacy:
            root = filedialog.askdirectory(parent=form, title="选择安装过旧版侧栏的项目", mustexist=True)
            if not root:
                return
        verb = "移除" if remove else "安装"
        try:
            path = Path(root)/agy_interaction.PLUGIN if legacy else agy_interaction.global_directory()
            title = verb + ("旧项目侧栏" if legacy else "全局互动侧栏")
            effect = ("仅移除此项目的小克侧栏。" if legacy else
                      "此账户下的所有反重力项目将失去全局侧栏。" if remove else
                      f"此账户下的所有反重力项目都能加载本机脚本。\n{script}")
            if not messagebox.askokcancel(title, f"{path}\n\n{effect}\n不更改项目对话钩子和配对权限。", parent=form):
                return
            if legacy:
                changed = agy_interaction.configure(Path(root), script, remove=True)
            else:
                changed = agy_interaction.configure_global(script, remove)
        except (ValueError, OSError, RuntimeError):
            return show_error("未更新插件", "请检查目录权限、同名插件及小克安装路径。", parent=form)
        installation_status()
        result = f"已{verb}，请完全退出并重开反重力。" if changed else (
            "未找到对应的互动侧栏。" if remove else "当前副本已安装全局侧栏。")
        form.sheet.itemconfigure(feedback, text=result)

    form.button(81, 567, "移除旧项目版", lambda: change(True, legacy=True), 114, "plain", size=12)
    form.button(206, 567, "移除全局版", lambda: change(True), 116, size=12)
    form.button(349, 567, "安装全局侧栏", lambda: change(False), 150, "primary")
    form.modal()


def claude_desktop_setup(parent, folder, link):
    form = _access_form(parent, "Claude Code · 桌面版兼容", 442)
    form.label(24, 98, "仅用于本机 Code 会话", 15, bold=True)
    form.label(24, 131, "桌面版未加载项目钩子时，可安装用户级入口。", 12)
    form.box((24, 155, 424, 290))
    for i, line in enumerate((
        "选择一个项目根目录。切换前先移除原入口。",
        "其他项目也会启动脚本，目录不符即退出。",
        "只同步在小克中确认的会话。原设置会备份。",
        "安装后重开 Code 会话，再点「开始配对」。")):
        form.label(36, 179+i*29, line, 12)
    result = form.label(24, 325, "移除时请选择安装时的同一个项目目录。", 12, color=ui.WALNUT)

    def change(remove):
        if link.phase != "idle":
            form.sheet.itemconfigure(result, text="请先取消配对或断开会话。")
            return
        root = filedialog.askdirectory(parent=form, title="选择桌面 Code 的项目根目录", mustexist=True)
        if not root:
            return
        verb = "移除" if remove else "安装"
        try:
            path = agent_link.claude_user_settings()
            info = ("只移除此目录对应的小克用户级钩子，保留项目设置。" if remove else
                    "所有本机 Claude Code 项目均会启动目录检查。仅允许下列项目根目录，配对后才同步对话。")
            if not messagebox.askokcancel(verb+"桌面版兼容入口", f"{info}\n\n{root}\n\n备份并更新 {path}", parent=form):
                return
            changed = agent_link.configure_claude_desktop(Path(root), folder/"agent_link.py", remove=remove)
        except (ValueError, OSError, RuntimeError):
            return show_error("未更改用户设置", "请检查目录和权限。若已绑定其他项目，先移除原入口。", parent=form)
        text = f"已{verb}。请重开 Code 会话。" if changed else (
            "未找到当前目录的兼容入口。" if remove else "已安装，请返回连接诊断开始配对。")
        form.sheet.itemconfigure(result, text=text)

    form.button(116, 387, "移除兼容入口", lambda: change(True), 184, "plain")
    form.button(328, 387, "安装兼容入口", lambda: change(False), 192, "primary")
    form.modal()


def claude_interaction_setup(parent, folder, link):
    form = _access_form(parent, "Claude Code · 主动互动", 619)
    form.label(24, 97, "1   唤醒原会话 · 试用", 15, bold=True)
    form.box((24, 120, 424, 232))
    for i, line in enumerate((
        "在原项目安装唤醒，重开本机 Code 对话。",
        "配对后先聊一轮，等回复结束、唤醒在线。",
        "点「发送问句」或「直接发送」即可唤醒。")):
        form.label(36, 145+i*31, line, 12)
    form.label(24, 254, "通过后台提醒唤醒，会使用模型额度，可能显示钩子提示。", 12)
    form.label(24, 280, "也可复制问句或动作，30 秒内在原对话粘贴发送。", 12)
    state = form.label(24, 365, "", 12, color=ui.WALNUT)
    form.line(391)
    form.label(24, 425, "2   重启后恢复", 15, bold=True)
    form.label(24, 469, "记住后重启可继续原会话。暂停保留，断开清除。", 12)
    form.label(24, 496, "空闲约一小时后需再聊一轮。请勿重复发送。", 12)
    form.label(24, 523, "动作和附言会交给模型，可能保留在对话中。", 12)
    feedback = form.label(24, 567, "", 12, color=ui.WALNUT)
    binding = link.binding

    def install(remove):
        root = filedialog.askdirectory(parent=form, title="选择已接入的 Code 项目根目录", mustexist=True)
        if not root:
            return
        verb = "移除" if remove else "安装"
        path = Path(root)/agent_link.CONFIGS["claude"]
        if not messagebox.askokcancel(verb+"后台唤醒",
                f"仅{verb}该项目的等待钩子。小克菜单可唤醒配对会话，触发模型用量。\n\n备份并更新 {path}", parent=form):
            return
        try:
            changed = agent_link.configure_cc_wake(Path(root), folder/"agent_link.py", remove=remove)
        except (ValueError, OSError, RuntimeError):
            return show_error("未更新唤醒", "请检查项目路径、配置和写入权限。", parent=form)
        if remove and changed:
            link.cc_lease = ""
            link.cc_delivery = None
        form.sheet.itemconfigure(state, text=("已"+verb+"，请重开 Code 会话。" if changed else "配置未变化。"))

    form.button(116, 322, "移除唤醒", lambda: install(True), 184, "plain")
    form.button(332, 322, "安装项目唤醒", lambda: install(False), 184, "primary")

    def refresh():
        paired = (binding is link.binding and link.app == "claude" and link.phase in ("active", "paused"))
        remember.set_label(("✓ " if paired and link.remember else "") + "记住配对会话")
        message = "请先返回连接诊断，确认配对后再开启。"
        if paired:
            scope = "已保存" if link.remember else "仅本次配对"
            message = link.memory_error or f"当前会话 {link.session[:8]} · {scope}"
        form.sheet.itemconfigure(feedback, text=message)
        return paired

    def toggle():
        if refresh():
            link.set_memory(not link.remember)
            refresh()

    remember = form.button(332, 425, "记住配对会话", toggle, 184)
    form.sheet.itemconfigure(state, text="唤醒在线" if link.cc_online else "等待原会话上线 · 离线时可复制")
    refresh()
    form.modal()


def agent_diagnostics(parent, folder, server, pet):
    panel = _access_form(parent, "连接应用", 636)
    link = server.link
    apps = list(agent_link.APPS)
    selected = link.app or "claude"
    shown = None

    def select(index):
        nonlocal selected
        if link.phase == "idle":
            selected = apps[index]
            panel.sheet.itemconfigure(note, text="")
            refresh()

    panel.tabs(["Claude Code", "反重力 · 试用"], select)
    panel.label(24, 151, "1   安装到项目", 15, bold=True)
    desktop_button = panel.button(0, 0, "桌面版兼容", lambda: claude_desktop_setup(panel, folder, link),
                                  132, height=29, size=12, parent=panel.sheet)
    desktop_entry = panel.window(desktop_button, 356, 151)
    panel.label(24, 180, "选择你在应用中打开的项目目录。每个项目只需安装一次。", 12, color=ui.MUTED)

    def install(remove=False):
        if link.phase != "idle":
            panel.sheet.itemconfigure(note, text="请先取消配对或断开会话。")
            return
        app = selected
        name = agent_link.APPS[app]
        root = filedialog.askdirectory(parent=panel, title=f"选择 {name} 的项目目录", mustexist=True)
        if not root:
            return
        path = Path(root) / agent_link.CONFIGS[app]
        action = "移除" if remove else "安装"
        info = ("只移除这份小克的钩子。" if remove else
                "该项目的对话事件会交给本地脚本筛选。只同步你确认的会话中的提问和最终回复。")
        if app == agent_link.AG and not remove:
            info += " 此文件可能被 Git 跟踪，含本机路径，请勿提交。"
        if not messagebox.askokcancel(f"{action} {name} 接入", f"{info}\n\n将更新 {path}", parent=panel):
            return
        try:
            changed = agent_link.configure_project(Path(root), app, folder/"agent_link.py", remove=remove)
        except (ValueError, OSError, RecursionError):
            show_error("未更新项目", "请检查路径、配置格式及写入权限。若已接入其他小克，请先从原版移除。", parent=panel)
            return
        if remove:
            result = "已移除。请重开应用。" if changed else "未找到本副本的钩子。"
        else:
            result = "已安装。重开项目并按应用提示信任钩子。" if changed else "已安装，可直接配对。"
            link.wait(app)
        panel.sheet.itemconfigure(note, text=result)
        refresh()

    panel.button(116, 216, "选项目并安装", install, 184)
    panel.button(328, 216, "从项目移除", lambda: install(True), 192, "plain")
    note = panel.label(24, 250, "", 12, color=ui.WALNUT)
    panel.line(272)
    panel.label(24, 299, "2   配对当前会话", 15, bold=True)
    cc_button = panel.button(0, 0, "互动与记忆", lambda: claude_interaction_setup(panel, folder, link),
                             132, height=29, size=12, parent=panel.sheet)
    cc_entry = panel.window(cc_button, 356, 299)

    def copy_expression():
        try:
            panel.clipboard_clear()
            panel.clipboard_append(expression_prompt(link.dialogue_pairs(pet, selected), server.server_port,
                                                     app=selected))
        except tk.TclError:
            return show_error("复制失败", "无法访问剪贴板，请稍后重试。", parent=panel)
        panel.sheet.itemconfigure(emotion_hint, text="已复制，请写入全局规则并保存。有旧版请替换。")

    panel.box((24, 321, 424, 401))
    status = panel.label(37, 344, "", 13, bold=True)
    hint = panel.label(37, 377, "", 12, color=ui.MUTED)

    def primary():
        if shown != (link.phase, link.session):
            return
        if link.phase == "idle":
            link.wait(selected)
        elif link.phase == "pending":
            candidate = shown[1]
            read_reply = False
            if link.app == agent_link.AG:
                binding = link.binding
                read_reply = confirm_ag_reply(panel, candidate)
                if not panel.winfo_exists():
                    return
                link.expire()
                if binding is not link.binding or link.phase != "pending" or link.session != candidate:
                    panel.sheet.itemconfigure(note, text="配对请求已失效，请重新开始配对。")
                    refresh()
                    return
                if read_reply is None:
                    return
            link.confirm(candidate, read_reply=read_reply)
        elif link.phase == "waiting":
            panel.clipboard_clear()
            panel.clipboard_append(agent_link.PAIR)
            panel.sheet.itemconfigure(note, text="已复制「连接小克」，请单独发送到目标会话。")
        else:
            link.pause(pet)
        refresh()

    def secondary():
        if link.phase == "idle":
            latest = server.diagnostics.snapshot()[2] or "暂无接入事件"
            messagebox.showinfo("本机连接诊断", f"http://127.0.0.1:{server.server_port}/agent/v1\n{latest}", parent=panel)
            return
        if shown == (link.phase, link.session):
            link.revoke(pet)
            panel.sheet.itemconfigure(note, text="")
        refresh()

    main = panel.button(116, 433, "开始配对", primary, 184, "primary")
    stop = panel.button(328, 433, "断开", secondary, 192, "plain")
    panel.box((24, 464, 424, 557))
    panel.label(37, 487, "3   启用情绪表情", 15, bold=True)
    panel.button(338, 487, "复制表情提示词", copy_expression, 146, height=31, size=12, background=ui.CARD)
    emotion_hint = panel.label(37, 519, EXPRESSION_SETUP_HINT,
                               12, color=ui.WALNUT, bold=True)
    emotion_format = panel.label(37, 541, "", 12, color=ui.MUTED)
    panel.line(569)
    connection = panel.label(24, 600, "", 12, color=ui.MUTED)

    def copy():
        if selected == agent_link.AG:
            return ag_interaction_setup(panel, folder, link)
        panel.clipboard_clear()
        panel.clipboard_append(agent_prompt(folder, server.server_port))
        fallback.set_label("已复制提示词")

    fallback = panel.button(330, 600, "其他应用 · 复制提示词", copy, 188, "plain", size=12)

    def refresh():
        nonlocal shown, selected
        link.expire()
        if link.app:
            selected = link.app
        panel.highlight_tab(apps.index(selected))
        name = agent_link.APPS[selected]
        code = link.session[:8]
        title, detail, action, cancel = {
            "idle": (name + " · 未配对", "已安装时直接开始配对。", "开始配对", "查看诊断"),
            "waiting": (name + " · 等待连接", "两分钟内，在目标会话单独发送「连接小克」。", "复制配对句", "取消配对"),
            "pending": (name + " · " + code, "核对应用中的编号。确认后同步后续提问和回复。", "确认连接", "拒绝"),
            "active": (name + " · " + code, link.last or "已授权，等待下一条消息。", "暂停同步", "断开会话"),
            "paused": (name + " · 已暂停", "期间的消息不会补发。", "恢复同步", "断开会话")
        }[link.phase]
        if selected == "claude" and link.phase == "active" and link.remember:
            title += " · 已记住"
        if selected == "claude" and link.cc_online:
            title = "CC · " + code + (" · 已记住" if link.remember else "") + " · 唤醒在线"
        if selected == agent_link.AG and link.phase == "active":
            title = "AGY · " + code
            title += " · " + ("含回复" if link.read_reply else "仅提问和状态")
            if link.remember:
                title += " · 已记住"
            if link.sidebar_online:
                title += " · 侧栏在线"
            elif link.auto_wake:
                title += " · 待验证"
        if link.memory_error:
            detail = link.memory_error
        if fallback.current_app != selected:
            panel.sheet.itemconfigure(emotion_hint, text=EXPRESSION_SETUP_HINT)
            panel.sheet.itemconfigure(emotion_format, text=(
                "使用〔开心〕等句末标签，请更新全局规则。" if selected == "claude"
                else "在「显示设置 → 表情」切换。反重力选「含回复」。"))
            panel.sheet.itemconfigure(desktop_entry, state="normal" if selected == "claude" else "hidden")
            panel.sheet.itemconfigure(cc_entry, state="normal" if selected == "claude" else "hidden")
            fallback.set_label("主动互动 · 设置侧栏" if selected == agent_link.AG else "其他应用 · 复制提示词")
            fallback.current_app = selected
        panel.sheet.itemconfigure(status, text=title)
        panel.sheet.itemconfigure(hint, text=detail)
        panel.sheet.itemconfigure(connection, text=server.bridge_status(None))
        main.set_label(action)
        stop.set_label(cancel)
        shown = link.phase, link.session

    def update():
        refresh()
        panel.refresh_id = panel.after(400, update)

    fallback.current_app = None
    update()
    panel.present()
    return panel
