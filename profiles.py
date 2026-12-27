"""Profile keys isolate the conversation and animation state of every bot."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Profile:
    bot: str
    peer: str
    name: str

    @property
    def key(self):
        return self.bot, self.peer


def read_profiles(settings):
    entries = settings.get("profiles", [settings])
    profiles = {}
    for entry in entries:
        bot = str(entry["bot"]).strip()
        peer = str(entry["peer"]).strip()
        if not bot.isascii() or not bot.isdigit() or not peer.isascii() or not peer.isdigit() or bot == peer:
            raise ValueError("每个会话需要两个不同的 QQ 号。")
        profile = Profile(bot, peer, str(entry.get("name", "小克")))
        if profile.key in profiles:
            raise ValueError("同一对 QQ 号不能重复配置。")
        profiles[profile.key] = profile
    if not profiles:
        raise ValueError("至少需要一个会话。")
    return profiles
