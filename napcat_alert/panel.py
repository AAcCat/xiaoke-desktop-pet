"""The desktop pet's account monitoring settings and status window."""
from dataclasses import replace
from pathlib import Path
from queue import Queue
from threading import Event, Thread
import tkinter as tk
from tkinter import filedialog, font

import ui_theme as ui
from ui_panels import Form, Panel, show_error

from .config import import_config, validate_qq
from .monitor import match_portrait
from .online_check import Source
from .popup import popup_worker


class MonitorPanel:
    def __init__(self, parent, monitor):
        self.monitor = monitor
        self.window = d = Panel(parent, "掉线监控", "monitor", 542, 438)
        d.on_close = self.close
        self.test_stop = Event()
        d.box((24, 81, 518, 153))
        self.badge = d.box((36, 93, 98, 117), 12)
        self.state = d.label(67, 105, "", 12, anchor="center")
        self.summary = d.label(506, 105, "", anchor="e")
        self.detail = d.label(36, 133, "", 12, color=ui.MUTED)
        self.table = tk.Canvas(d.sheet, bg=ui.PAPER, highlightthickness=0, takefocus=True, yscrollincrement=d.p(49))
        d.window(self.table, 24, 166, 494, 145, anchor="nw")
        self.table.bind("<Button-1>", self.pick)
        self.table.bind("<Double-1>", lambda _: self.edit())
        self.table.bind("<MouseWheel>", lambda e: self.table.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        self.table.bind("<Up>", lambda _: self.navigate(-1))
        self.table.bind("<Down>", lambda _: self.navigate(1))
        self.table.bind("<Return>", lambda _: self.edit())
        self.face = font.Font(d, font=d.face(12))
        for x, width, label, icon, action in (
                (70, 92, "从旧版导入", None, self.import_old), (170, 100, "添加账号", "plus", self.add_account),
                (287, 124, "添加日志目录", "folder", self.add_folder), (392, 76, "编辑", "edit", self.edit),
                (477, 82, "移除", "trash", self.remove)):
            d.button(x, 335, label, action, width, icon=icon, height=30, size=12)
        d.line(365)
        d.button(82, 397, "QQ 查询设置", self.set_target, 116, icon="search", height=30, size=12)
        d.button(385, 397, "测试弹窗", self.test_popup, 90, icon="bell", height=30, size=12)
        self.toggle_button = d.button(477, 397, "", self.toggle, 82, "primary")
        self.rows = {}
        self.current = self.timer = None
        self.refresh()
        d.present()

    def close(self):
        self.test_stop.set()
        if self.timer:
            self.window.after_cancel(self.timer)
        self.window.destroy()

    def clip(self, text, width):
        text = " ".join(text.split())
        if self.face.measure(text) <= self.window.p(width):
            return text
        short = text[:width//4]
        while short and self.face.measure(short+"…") > self.window.p(width):
            short = short[:-1]
        return short+"…"

    def pick(self, event):
        self.table.focus_set()
        index = int(self.table.canvasy(event.y)//self.window.p(49))
        if 0 <= index < len(self.rows):
            self.current = list(self.rows)[index]
            self.paint()

    def navigate(self, step):
        if self.current is None:
            return
        i = max(0, min(len(self.rows)-1, list(self.rows).index(self.current)+step))
        self.current = list(self.rows)[i]
        self.table.yview_moveto(max(0, i-1)/len(self.rows))
        self.paint()

    def paint(self):
        c, p = self.table, self.window.p
        c.delete("all")
        if not self.rows:
            c.create_text(p(247), p(70), text="还没有监控项，可添加账号或日志目录。",
                          font=self.window.face(), fill=ui.MUTED)
        for i, (key, (_, (name, state, detail))) in enumerate(self.rows.items()):
            y = i*p(49)+p(22)
            chosen = self.current == key
            ui.rounded(c, (1, y-p(21), p(494)-1, y+p(21)), p(9),
                       "#FFEBD2" if chosen else "#F9EFDF", ui.ORANGE if chosen else "")
            ui.icon(c, "user" if key.startswith("port:") else "folder", p(19), y, p(16))
            c.create_text(p(36), y, text=self.clip(name, 139), anchor="w", fill=ui.WALNUT, font=self.window.face(12, True))
            ok = state in ("在线", "日志与扫码")
            neutral = state in ("已暂停", "检查中", "未运行")
            w = self.face.measure(state)+p(20)
            ui.rounded(c, (p(190), y-p(12), p(190)+w, y+p(12)), p(12),
                       "#E7EEDB" if ok else "#F0E0CE" if neutral else "#FFDFD2")
            c.create_text(p(200), y, anchor="w", text=state, font=self.face,
                          fill="#506E3D" if ok else ui.MUTED if neutral else ui.QUIT)
            c.create_text(p(200)+w, y, anchor="w", text=self.clip(detail, 280-round(w/self.window.ui_scale)),
                          font=self.face, fill=ui.MUTED)
        c.configure(scrollregion=(0, 0, p(494), max(p(145), len(self.rows)*p(49)-p(3))))

    def refresh(self):
        if self.timer:
            self.window.after_cancel(self.timer)
        config = self.monitor.config
        run = self.monitor.run
        status, latest, errors = run.snapshot() if run else ({}, "", 0)
        running = config.enabled and bool(run) and not run.stop.is_set()
        label = "运行中" if running else "已暂停" if not config.enabled else "未运行"
        query = "已启用" if config.target else "未设置"
        sheet = self.window.sheet
        summary = f"接口账号 {len(config.sources)} · 日志目录 {len(config.folders)} · QQ 查询{query}"
        sheet.itemconfigure(self.summary, text=summary)
        sheet.itemconfigure(self.state, text=label, fill="#526F40" if running else ui.WALNUT)
        sheet.itemconfigure(self.badge, fill="#E7EEDB" if running else "#F8DFBF")
        detail = self.monitor.error or latest or ("存在暂时无法读取的日志目录或文件" if errors else
                                                 "可从旧版导入账号、QQ 查询目标和日志目录。")
        sheet.itemconfigure(self.detail, text=self.clip(detail, 460))
        self.toggle_button.set_label("暂停检测" if config.enabled else "启用检测")
        entries = {}
        for source in config.sources:
            current, detail = status.get(source.port, ("检查中" if running else label, ""))
            display, _ = match_portrait(source.name, "", config.profiles)
            entries[f"port:{source.port}"] = (source, (f"{display} · {source.port}", current, detail))
        for folder, alias in config.folders.items():
            entries[f"folder:{folder}"] = (folder, (alias or Path(folder).name, "日志与扫码" if running else label, folder))
        if self.rows != entries or not self.rows:
            self.rows = entries
            if self.current not in entries:
                self.current = next(iter(entries), None)
            self.paint()
        self.timer = self.window.after(550, self.refresh)

    def apply(self, config, dialog=None):
        try:
            self.monitor.save(config)
        except (OSError, ValueError, TypeError) as exc:
            return show_error("保存失败", str(exc), parent=dialog or self.window)
        if dialog:
            dialog.dismiss()
        self.refresh()

    def selection(self):
        return self.rows[self.current][0] if self.current in self.rows else None

    def toggle(self):
        self.apply(replace(self.monitor.config, enabled=not self.monitor.config.enabled))

    def add_account(self, previous=None):
        config = self.monitor.config
        d = Form(self.window, "接口账号", "user", 480)
        action = "保存修改" if previous else "添加账号"
        d.label(24, 90, "请填写 NapCat 的 HTTP 服务器信息。", 12, color=ui.MUTED)
        label = d.entry("账号名称", 120, previous.name if previous else "")
        port = d.entry("OneBot HTTP 端口 · 1～65535", 193, str(previous.port) if previous else "")
        token = d.entry("HTTP Token · 未设置可留空", 266, previous.token if previous else "", secret=True)
        qq = d.entry("机器人 QQ · 可选", 339, previous.qq if previous else "")

        def save():
            try:
                raw = port.get().strip()
                if not raw.isdecimal() or len(raw) > 5:
                    raise ValueError("端口请输入 1～65535 之间的整数。")
                source = Source(label.get().strip(), int(raw), token.get().strip(), qq.get().strip())
                others = tuple(item for item in config.sources if item != previous)
                if any(item.port == source.port for item in others):
                    raise ValueError("这个端口已经添加，可选中对应条目进行编辑。")
            except ValueError as exc:
                return show_error("账号配置无效", str(exc), parent=d)
            self.apply(replace(config, sources=others+(source,)), d)

        d.actions(action, save)
        d.modal(label)

    def add_folder(self, previous=None):
        self.folder_form(previous=previous)

    def import_old(self):
        self.folder_form(importing=True)

    def folder_form(self, *, previous=None, importing=False):
        config = self.monitor.config
        d = Form(self.window, "从旧版导入" if importing else "日志目录", "folder", 390 if importing else 372)
        title = "「启动掉线提醒.cmd」所在目录" if importing else "直接包含 NapCat 日志的目录"
        path = d.entry(title, 116, previous or "")
        if importing:
            d.box((24, 224, 376, 302))
            report = d.label(36, 245, "请选择旧版目录。", 12, width=318)
            d.label(36, 280, "同端口、同路径及查询目标会更新，合并后启用检测。", 12, color=ui.MUTED)
        else:
            alias = d.entry("账号别名 · 共用时留空", 231, config.folders.get(previous, ""))

        def choose():
            value = filedialog.askdirectory(parent=d, title=title)
            if value:
                path.delete(0, "end")
                path.insert(0, value)
                if importing:
                    try:
                        cfg = import_config(Path(value))
                        info = f"接口账号 {len(cfg.sources)} · 日志目录 {len(cfg.folders)} · QQ 查询" + (
                            "已设置" if cfg.target else "未设置")
                    except (OSError, ValueError, TypeError):
                        info = "没有找到有效的旧版配置。"
                    d.sheet.itemconfigure(report, text=info)

        def save():
            folder = path.get().strip()
            try:
                if not Path(folder).is_absolute() or not Path(folder).is_dir():
                    raise ValueError
                if importing:
                    incoming = import_config(Path(folder))
                    sources = {s.port: s for s in (*config.sources, *incoming.sources)}
                    updated = replace(config, sources=tuple(sources.values()), folders=config.folders | incoming.folders,
                                      target=incoming.target or config.target, profiles=config.profiles | incoming.profiles,
                                      enabled=True)
                else:
                    folders = dict(config.folders)
                    folders.pop(previous, None)
                    folders[folder] = alias.get().strip()
                    updated = replace(config, folders=folders)
            except (OSError, ValueError, TypeError):
                return show_error("导入失败" if importing else "目录无效",
                                  "请核对所选目录与旧版配置文件。" if importing else "请选择有效的日志目录。", parent=d)
            self.apply(updated, d)

        d.button(200, 198, "选择目录", choose, 352, icon="folder", height=29)
        d.actions("导入" if importing else "保存修改" if previous else "添加目录", save)
        d.modal(path)

    def edit(self):
        selected = self.selection()
        if isinstance(selected, Source):
            self.add_account(selected)
        elif selected:
            self.add_folder(selected)

    def remove(self):
        selected, config = self.selection(), self.monitor.config
        if not selected:
            return
        d = Form(self.window, "移除监控项", "trash", 230, width=376)
        d.box((24, 81, 352, 142))
        name = self.rows[self.current][1][0]
        d.label(36, 101, "确定移除 " + self.clip(name, 210) + "？")
        d.label(36, 122, "仅移除监控项目，保留日志。", 12, color=ui.MUTED)
        def confirm():
            if isinstance(selected, Source):
                updated = replace(config, sources=tuple(s for s in config.sources if s != selected))
            else:
                updated = replace(config, folders={k: v for k, v in config.folders.items() if k != selected})
            self.apply(updated, d)
        d.actions("确认移除", confirm, danger=True)
        d.modal(d.cancel)

    def set_target(self):
        d = Form(self.window, "QQ 查询设置", "search", 290)
        field = d.entry("账号健康时可查询的个人 QQ", 120, self.monitor.config.target)
        d.label(24, 193, "留空保存即可关闭此项检测。", 12, color=ui.MUTED)
        def save():
            try:
                target = validate_qq(field.get().strip())
            except ValueError as exc:
                return show_error("QQ 号无效", str(exc), parent=d)
            self.apply(replace(self.monitor.config, target=target), d)
        d.actions("保存", save)
        d.modal(field)

    def test_popup(self):
        selection = self.selection()
        name = selection.name if isinstance(selection, Source) else "小克"
        label, portrait = match_portrait(name, "", self.monitor.config.profiles)
        if not self.test_stop.is_set():
            self.test_stop.set()
        self.test_stop = Event()
        notices = Queue()
        notices.put(("仅测试显示", label + " 掉线提醒", portrait, True))
        Thread(target=popup_worker, args=(notices, self.test_stop), daemon=True).start()

