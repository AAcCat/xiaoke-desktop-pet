"""Keep account probes and log scans off the desktop's animation thread."""
import logging
from collections import deque
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Lock, Thread
from time import monotonic, strftime
from uuid import uuid4

from .config import Config, load_config, save_config
from .monitor import Alerts, QrCache, Watch, match_portrait
from .online_check import start_checks

STATUS = {
    "checking": "检查中",
    "online": "在线",
    "offline": "已掉线",
    "query_failed": "QQ 查询连续失败",
    "unreachable": "接口无响应",
    "unknown": "状态待确认",
    "unhealthy": "状态异常",
    "settings": "需检查配置",
}


class Monitor:
    def __init__(self, path, *, popup=True):
        self.path = path
        self.popup = popup
        self.config = Config()
        self.error = ""
        self.run = None
        try:
            self.config = load_config(path)
        except (OSError, TypeError, ValueError):
            self.error = "检测配置无法读取，可重新导入旧版配置。"
        self.start()

    def start(self):
        if self.config.enabled and (self.config.sources or self.config.folders):
            self.run = MonitorRun(self.config, popup=self.popup)

    def save(self, config):
        save_config(self.path, config)
        self.close()
        self.config, self.error = config, ""
        self.start()

    def close(self):
        if self.run:
            self.run.stop.set()
            self.run = None

    def public_snapshot(self):
        run = self.run
        if run:
            return run.public_snapshot()
        state = "invalid" if self.error else "unconfigured" if self.config.enabled else "paused"
        return dict(running=False, state=state, accounts=[], alerts=[], log_errors=0)


class MonitorRun:
    def __init__(self, config, *, popup=True):
        self.config = config
        self.stop = Event()
        self.notices = Queue(maxsize=30)
        self.checks = Queue()
        self.lock = Lock()
        self.status = {}
        self.latest = ""
        self.log_errors = 0
        self.session = uuid4().hex
        self.alerts = deque(maxlen=30)
        self.codes = {}
        if popup:
            from .popup import popup_worker
            Thread(target=popup_worker, args=(self.notices, self.stop), daemon=True).start()
        Thread(target=self.watch, daemon=True).start()

    def snapshot(self):
        with self.lock:
            return self.status.copy(), self.latest, self.log_errors

    def public_snapshot(self):
        # Do not export local directories, tokens, query targets or log lines.
        with self.lock:
            accounts = [dict(name=s.name, status=self.codes.get(s.port, "checking"))
                        for s in self.config.sources]
            running = not self.stop.is_set()
            return dict(running=running, state="running" if running else "stopped",
                        session=self.session, accounts=accounts, alerts=list(self.alerts),
                        log_errors=self.log_errors)

    def notify(self, notice, kind, title):
        if self.stop.is_set():
            return
        if self.notices.full():
            try:
                self.notices.get_nowait()
            except Empty:
                pass
        self.notices.put_nowait(notice)
        with self.lock:
            self.latest = f"{strftime('%H:%M:%S')}  {notice[1]}"
            sequence = self.alerts[-1]["id"] + 1 if self.alerts else 1
            self.alerts.append(dict(id=sequence, kind=kind, title=title))

    def watch(self):
        try:
            self.scan_loop()
        except Exception:
            logging.exception("NapCat monitoring stopped")
            with self.lock:
                self.latest = "检测已中断 · 请在窗口中暂停后重新启用"
            self.stop.set()

    def scan_loop(self):
        start_checks(self.config.sources, self.checks, target=self.config.target, stop=self.stop)
        folders = [(Path(path), alias) for path, alias in self.config.folders.items()]
        watch, cache = Watch(folders), QrCache(folders)
        alerts = Alerts(dict(folders), self.config.profiles)
        recent_offline, recent_login, pending = {}, {}, {}

        def notify(notice, now, kind, public_title):
            title = notice[1]
            if title.endswith(" 已掉线"):
                if now - recent_offline.get(title, float("-inf")) < 45:
                    return
                recent_offline[title] = now
            self.notify(notice, kind, public_title)

        while not self.stop.is_set():
            now = monotonic()
            events = watch.scan()
            for folder in cache.scan():
                pending.setdefault(folder, now)
            # Give a simultaneous log message time to supply the account label.
            for folder, name, kind in events:
                if kind == "qr" or kind is True:
                    recent_login[folder] = now
                    pending.pop(folder, None)
            for folder, observed in list(pending.items()):
                if now - observed >= 3:
                    if recent_login.get(folder, float("-inf")) < observed - 3:
                        events.append((folder, "", "qr"))
                    del pending[folder]
            for folder, name, kind in events:
                notice = alerts.handle(folder, name, kind, now)
                if notice:
                    alias = alerts.aliases[folder] or "日志账号"
                    qr = kind == "qr"
                    notify(notice, now, "qr" if qr else "offline",
                           alias + (" 待扫码登录" if qr else " 已掉线"))
            with self.lock:
                self.log_errors = len(watch.problems)
            while True:
                try:
                    source, sample, detail, alert = self.checks.get_nowait()
                except Empty:
                    break
                with self.lock:
                    self.status[source.port] = (STATUS[sample], detail)
                    self.codes[source.port] = sample
                if alert:
                    label, portrait = match_portrait(source.name, "", self.config.profiles)
                    notify((detail, f"{label} {STATUS[sample]}", portrait, False), now,
                           sample, f"{source.name} {STATUS[sample]}")
            self.stop.wait(.7)
