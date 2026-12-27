"""Local monitoring configuration and import from the standalone notifier."""
from dataclasses import asdict, dataclass, field
import json
from pathlib import Path

from .online_check import Source

DEFAULT_PROFILES = {"小克": ["Claude", "小克"], "猫猫": ["猫猫"]}


def validate_qq(value):
    if not isinstance(value, str) or (value and not (value.isascii() and value.isdigit())):
        raise ValueError("QQ 号须为数字")
    return value


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return default


@dataclass(frozen=True)
class Config:
    sources: tuple = ()
    folders: dict = field(default_factory=dict)
    target: str = ""
    profiles: dict = field(default_factory=lambda: DEFAULT_PROFILES.copy())
    enabled: bool = True

    def __post_init__(self):
        validate_qq(self.target)
        if len({source.port for source in self.sources}) != len(self.sources):
            raise ValueError("每个 NapCat 实例须使用不同的 HTTP 端口")
        if not isinstance(self.folders, dict) or any(
            not isinstance(path, str) or not Path(path).is_absolute() or not isinstance(alias, str)
            for path, alias in self.folders.items()
        ):
            raise ValueError("日志目录配置无效")
        if not isinstance(self.profiles, dict) or any(
            not isinstance(names, list) or any(not isinstance(name, str) for name in names)
            for names in self.profiles.values()
        ):
            raise ValueError("头像匹配配置无效")
        if type(self.enabled) is not bool:
            raise ValueError("启用状态无效")


def load_config(path):
    data = read_json(path, {})
    if not isinstance(data, dict) or not isinstance(data.get("sources", []), list):
        raise ValueError("检测配置格式无效")
    return Config(**dict(data, sources=tuple(Source(**item) for item in data.get("sources", []))))


def save_config(path, config):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(config), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def import_config(directory):
    sources = read_json(directory / "status_sources.json", [])
    if not isinstance(sources, list):
        raise ValueError("旧版账号配置格式无效")
    folders = read_json(directory / "folders.json", {})
    try:
        target = (directory / "query_target.txt").read_text(encoding="utf-8-sig").strip()
    except FileNotFoundError:
        target = ""
    config = Config(tuple(Source(**item) for item in sources), folders, target,
                    read_json(directory / "头像匹配.json", DEFAULT_PROFILES))
    if not config.sources and not config.folders:
        raise ValueError("这个目录里没有找到已配置的旧版检测账号或日志目录")
    return config
