"""Parse NapCat logs and identify dropouts and fresh login QR codes."""
import os
from pathlib import Path
import re

ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
HEADER = re.compile(r'\d\d-\d\d[ T]\d\d:\d\d:\d\d(?:[.,]\d+)?\]?\s*\[(?:info|warn|error|debug)\]\s*(?:(?P<name>[^|\r\n]{0,160}?)\s*\|\s*)?(?P<body>.*)', re.I)
DOWN = re.compile(r'^(?:\[KickedOffLine\]|\[下线通知\]|账号状态变更为离线(?:\s|$)|\[Core\]\s*\[Login\]\s*账号已离线)')
UP = re.compile(r'^账号状态变更为在线(?:\s|$)')


QR_SAVED = re.compile(r'^二维码已保存到\s*.+[\\/]qrcode\.png(?:\s|$)', re.I)
QR_INTERVAL = 120


def event(line, fallback):
    # A native MMKV write can share the physical line with the NapCat header.
    match = HEADER.search(ANSI.sub('', line))
    if not match:
        return
    body = match['body'].strip()
    name = (match['name'] or '').strip()
    if not name or name == '()':
        name = fallback
    if QR_SAVED.match(body):
        return name, 'qr'
    if DOWN.match(body):
        return name, False
    if UP.match(body):
        return name, True


class Watch:
    def __init__(self, folders):
        self.folders = folders
        self.files = {}
        self.problems = set()
        self.scan(initial=True)

    def scan(self, initial=False):
        events = []
        for folder, fallback in self.folders:
            try:
                paths = list(folder.iterdir())
            except OSError as exc:
                if folder not in self.problems:
                    print('无法读取日志目录，将重试：', exc, flush=True)
                    self.problems.add(folder)
                continue
            self.problems.discard(folder)
            for path in paths:
                if path.suffix.lower() not in ('.log', '.txt'):
                    continue
                try:
                    stat = path.stat()
                    old = self.files.get(path)
                    if old and old[:2] == (stat.st_size, stat.st_mtime_ns):
                        continue
                    with path.open('rb') as f:
                        info = os.fstat(f.fileno())
                        identity = (info.st_dev, info.st_ino)
                        pos = 0
                        partial = b''
                        if initial:
                            pos = info.st_size
                        elif old and old[2] == identity and old[0] <= info.st_size:
                            pos, partial = old[0], old[3]
                        f.seek(pos)
                        while f.tell() < info.st_size:
                            chunk = f.read(min(65536, info.st_size - f.tell()))
                            if not chunk:
                                break
                            lines = (partial + chunk).split(b'\n')
                            partial = lines.pop()[-262144:]
                            for raw in lines:
                                try:
                                    line = raw.decode('utf-8')
                                except UnicodeDecodeError:
                                    line = raw.decode('gb18030', 'replace')
                                item = event(line, fallback)
                                if item:
                                    events.append((folder, *item))
                        self.files[path] = (f.tell(), info.st_mtime_ns, identity, partial)
                        self.problems.discard(path)
                except OSError as exc:
                    if path not in self.problems:
                        print('暂时无法读取，将重试：', exc, flush=True)
                        self.problems.add(path)
            for path in self.files.keys() - set(paths):
                if path.parent == folder:
                    del self.files[path]
        return events


class QrCache:
    """Use only new writes, since a PNG may survive successful login."""
    def __init__(self, folders):
        self.paths = {folder: folder.parent / 'cache' / 'qrcode.png'
                      for folder, _ in folders if folder.name.casefold() == 'logs'}
        self.previous = {folder: self.signature(path) for folder, path in self.paths.items()}

    @staticmethod
    def signature(path):
        try:
            info = path.stat()
            return info.st_mtime_ns, info.st_size, info.st_ino
        except OSError:
            return None

    def scan(self):
        for folder, path in self.paths.items():
            current = self.signature(path)
            previous = self.previous[folder]
            self.previous[folder] = current
            if current and current[1] and current != previous:
                yield folder


class Alerts:
    def __init__(self, aliases, profiles):
        self.aliases = aliases
        self.profiles = profiles
        self.last = {}

    def handle(self, folder, name, kind, now):
        alias = self.aliases[folder]
        unknown = not (name or alias)
        label = name or alias or '账号待确认'
        display, portrait = match_portrait(label, alias, self.profiles)
        key = (folder, display)
        if kind is True:
            self.last.pop(key, None)
            return
        qr = kind == 'qr'
        previous = self.last.get(key)
        if previous:
            previous_kind, sent = previous
            interval = QR_INTERVAL if qr and previous_kind == 'qr' else 15
            if now - sent < interval:
                return
        self.last[key] = (kind, now)
        if qr:
            title = '有账号待扫码' if unknown else display + ' 待扫码登录'
        else:
            title = display + ' 已掉线'
        detail = str(folder.parent.name or folder) if unknown else label
        return detail, title, portrait, False


def match_portrait(name, folder_alias, profiles):
    for candidate in (name, folder_alias):
        # Accept full account labels as well as "nickname (QQ number)".
        labels = [candidate, *re.split(r'[()（）]', candidate)]
        labels = {label.strip().casefold() for label in labels if label.strip()}
        for display, keys in profiles.items():
            if labels.intersection(key.strip().casefold() for key in keys + [display]):
                return display, {'小克': 'claude', '猫猫': 'cat'}.get(display, 'generic')
    return name, 'generic'

