"""Frozen Windows entry points. The helper dispatches only built-in modules."""
import json
from pathlib import Path
import sys


def helper(args):
    import agent_client
    import agent_link
    import agy_interaction

    base = Path(sys.executable).resolve().parent
    if args[:3] == ["-I", "-S", "-B"]:
        args = args[3:]
        commands = {"agent_link.py": agent_link.main, "agy_interaction.py": agy_interaction.main}
    else:
        commands = {"agent_client.py": agent_client.main}
    if not args:
        return 1
    script = Path(args[0])
    if script.name not in commands or script != base / script.name:
        return 1
    sys.argv = args
    return commands[script.name]()


def check():
    import tkinter as tk
    import tempfile
    from PIL import Image
    import desktop
    import access_setup
    import agent_link
    import agy_interaction

    base = Path(sys.executable).resolve().parent
    host = base / "XiaokeAgent.exe"
    if desktop.ROOT != base or Path(agent_link.__file__).parent != base:
        raise RuntimeError("Unexpected runtime path")
    json.loads((base / "behaviors.json").read_bytes())
    window = tk.Tk()
    window.withdraw()
    try:
        for path in ("idle.png", "ui/menu_r4.png", "seated_idle/gemini/idle_0000.webp"):
            with Image.open(base / "art" / path) as image:
                image.load()
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp).resolve()
            script = base / "agent_link.py"
            for app in ("claude", agent_link.AG):
                agent_link.configure_project(project, app, script)
            agent_link.configure_cc_wake(project, script)
            agy_interaction.configure(project, base / "agy_interaction.py")
            cc = json.loads((project / agent_link.CONFIGS["claude"]).read_bytes())
            ag = json.loads((project / agent_link.CONFIGS[agent_link.AG]).read_bytes())
            sidebar = json.loads((project / agy_interaction.PLUGIN / "mcp_config.json").read_bytes())
            if (any(h["command"] != str(host) for groups in cc["hooks"].values()
                    for g in groups for h in g["hooks"])
                    or str(host) not in ag["xiaoke-desktop-pet"]["Stop"][0]["command"]
                    or sidebar["mcpServers"]["pet"]["command"] != str(host)
                    or str(host).replace("'", "''") not in access_setup.agent_prompt(base, 18765)):
                raise RuntimeError("Incorrect helper command")
    finally:
        window.destroy()
    print("OK: Tk, Pillow, PNG, WebP, desktop, Claude Code, AGY, Agent")


if __name__ == "__main__":
    if Path(sys.executable).stem.casefold() == "xiaokeagent":
        if sys.argv[1:] == ["--self-test"]:
            check()
        else:
            raise SystemExit(helper(sys.argv[1:]))
    else:
        import desktop
        if len(sys.argv) == 1:
            sys.argv.append("--live")
        elif sys.argv[1:] == ["--preview"]:
            sys.argv.pop()
        desktop.main()
