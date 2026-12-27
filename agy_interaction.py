"""Antigravity MCP App. Only carries one-use wake codes, never chat or actions."""
import hmac
import http.client
import json
from pathlib import Path
import re
import sys

URI = "ui://xiaoke/interaction.html"
GUIDE_URI = "ui://xiaoke/guide.html"
PLUGIN = ".agents/plugins/xiaoke-interaction"
GLOBAL_PLUGIN = ".gemini/config/plugins/xiaoke-interaction"
VERSION = "1.1.0"


def wake_key(secret):
    return hmac.digest(secret.encode(), b"xiaoke/wake/v1", "sha256").hex()


def plugin_files(python, script, *, global_install=False):
    # Keep the exact r12 project files for safe removal. Use a distinct MCP
    # namespace so a global install does not reuse the project tool cache.
    server = "sidebar" if global_install else "pet"
    config = {"mcpServers": {server: {"command": str(python),
                                      "args": ["-I", "-S", "-B", str(script)]}}}
    manifest = {"name": "xiaoke-interaction", "version": VERSION if global_install else "1.0.0",
                "displayName": "小克互动", "description": "在当前对话唤醒已配对的小克互动。"}
    return {name: (json.dumps(obj, indent=2, ensure_ascii=False)+"\n").encode()
            for name, obj in (("plugin.json", manifest), ("mcp_config.json", config))}


def configure(project, script, remove=False):
    project = project.resolve(strict=True)
    if project == Path.home().resolve() or not project.is_dir():
        raise ValueError
    return _configure(project / PLUGIN, script, remove, global_install=False)


def global_directory():
    return Path.home().resolve(strict=True) / GLOBAL_PLUGIN


def configure_global(script, remove=False):
    return _configure(global_directory(), script, remove, global_install=True)


def _files(directory, script, *, global_install):
    script = script.resolve(strict=True)
    if not script.is_file() or directory.resolve() != directory or directory.is_symlink():
        raise ValueError("插件路径无效")
    from agent_link import helper_executable
    payload = plugin_files(helper_executable(), script, global_install=global_install)
    files = {directory/name: raw for name, raw in payload.items()}
    for path, raw in files.items():
        if path.resolve() != path or path.is_symlink() or (path.exists() and path.read_bytes() != raw):
            raise ValueError("已有不同版本的互动插件")
    if directory.exists() and set(directory.iterdir()) != files.keys():
        raise ValueError("插件目录不完整或含有其他文件")
    return files


def global_installed(script):
    directory = global_directory()
    _files(directory, script, global_install=True)
    return directory.exists()


def _configure(directory, script, remove, *, global_install):
    """Own only a complete matching pair. Never merge into another installation."""
    files = _files(directory, script, global_install=global_install)
    if (remove and not directory.exists()) or (not remove and directory.exists()):
        return False
    changed = []
    created = False
    try:
        if not remove:
            directory.mkdir(parents=True)
            created = True
        for path, raw in files.items():
            if remove:
                if path.read_bytes() != raw:
                    raise ValueError
                path.unlink()
                changed.append(path)
            else:
                with path.open("xb") as f:
                    changed.append(path)
                    f.write(raw)
        if remove:
            directory.rmdir()
    except (ValueError, OSError):
        for path in reversed(changed):
            if remove and not path.exists():
                with path.open("xb") as f:
                    f.write(files[path])
            elif not remove and path.exists() and path.read_bytes() == files[path]:
                path.unlink()
        if created and not any(directory.iterdir()):
            directory.rmdir()
        raise
    return bool(changed)


def poll(folder, args):
    if not isinstance(args, dict) or set(args) not in ({"code"}, {"watch"}, {"resume"}):
        raise ValueError
    key, value = next(iter(args.items()))
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{8}" if key == "code" else "[a-f0-9]{32}", value):
        raise ValueError
    settings = json.loads((folder/"local-settings.json").read_text(encoding="utf-8-sig"))
    if settings.get("access_mode") != "agent":
        return {"status": "offline"}
    token = wake_key(settings["agent_token"])
    conn = http.client.HTTPConnection("127.0.0.1", int(settings["port"]), timeout=1.2)
    try:
        conn.request("POST", "/agent/v1/wake", json.dumps(args).encode(),
                     {"Authorization": "Bearer "+token, "Content-Type": "application/json"})
        result = json.loads(conn.getresponse().read(1024))
        if result.get("status") in ("armed", "ready", "idle", "busy", "standby"):
            field = {"armed": "watch", "ready": "ticket"}.get(result["status"])
            if not field:
                return {"status": result["status"]}
            if re.fullmatch("[a-f0-9]{32}", result[field]):
                return {"status": result["status"], field: result[field]}
        return {"status": "offline"}
    finally:
        conn.close()


def dispatch(method, params, folder):
    if method == "initialize":
        return dict(protocolVersion=params.get("protocolVersion", "2025-11-25"),
                    capabilities={"tools": {}, "resources": {}},
                    serverInfo=dict(name="xiaoke-interaction", version=VERSION))
    if method == "ping" or method == "resources/templates/list":
        return {} if method == "ping" else {"resourceTemplates": []}
    resources = [dict(uri=uri, name=name, mimeType="text/html;profile=mcp-app")
                 for uri, name in ((URI, "小克互动"), (GUIDE_URI, "小克互动 · 使用说明"))]
    if method == "resources/list":
        return {"resources": resources}
    if method == "resources/read":
        for resource in resources:
            if params.get("uri") == resource["uri"]:
                return {"contents": [dict(resource, text=PAGE if resource["uri"] == URI else GUIDE)]}
        raise LookupError
    if method == "tools/list":
        return {"tools": [
            dict(name="xiaoke_panel", description="打开小克互动侧栏。仅在用户要求时使用。",
                 inputSchema={"type": "object", "properties": {}},
                 _meta={"ui": {"resourceUri": URI},
                        "com.google.antigravity/ui": {"entrypoints": [{"type": "aux_pane", "title": "小克互动"}]}}),
            dict(name="xiaoke_guide", description="小克互动使用说明，不连接对话。",
                 inputSchema={"type": "object", "properties": {}},
                 _meta={"ui": {"resourceUri": GUIDE_URI, "visibility": ["app"]},
                        "com.google.antigravity/ui": {"entrypoints": [
                            {"type": "global", "title": "小克互动 · 使用说明"}]}}),
            dict(name="xiaoke_watch", description="小克互动侧栏查询一次性唤醒编号",
                 inputSchema={"type": "object", "properties": {k: {"type": "string"} for k in ("code", "watch", "resume")},
                              "additionalProperties": False},
                 annotations={"readOnlyHint": True, "openWorldHint": False},
                 _meta={"ui": {"visibility": ["app"]}})]}
    if method == "tools/call":
        if params.get("name") in ("xiaoke_panel", "xiaoke_guide"):
            value = {"status": "open"}
        elif params.get("name") == "xiaoke_watch":
            value = poll(folder, params.get("arguments"))
        else:
            raise ValueError
        return {"content": [{"type": "text", "text": json.dumps(value)}]}
    raise LookupError


def main():
    for line in sys.stdin.buffer:
        identifier = None
        try:
            req = json.loads(line)
            if not isinstance(req, dict) or "id" not in req:
                continue
            identifier = req["id"]
            result = dispatch(req.get("method"), req.get("params", {}), Path(__file__).resolve().parent)
            response = {"result": result}
        except (ValueError, OSError, TypeError, LookupError, AttributeError, http.client.HTTPException):
            response = {"error": {"code": -32602, "message": "请检查小克与当前会话的连接。"}}
        print(json.dumps(dict(jsonrpc="2.0", id=identifier, **response)), flush=True)


GUIDE = """<!doctype html><html lang="zh"><meta charset="utf-8">
<style>
body{font:16px/1.8 system-ui;color:#62351e;background:#fff9f0;max-width:38em;margin:auto;padding:5vw}
h1{font-size:24px}li{margin-bottom:1em}b{color:#a23a12}
</style><h1>小克互动</h1>
<p>这里是使用说明。请在已配对的对话旁打开互动侧栏。</p>
<ol><li>右键小克 → 连接诊断 → 反重力。为目标项目安装对话钩子，已安装可跳过。</li>
<li>在小克点「开始配对」，到目标对话单独发送「连接小克」。核对编号，确认后选择「含回复」。已恢复原会话可跳过。</li>
<li>在原对话旁点 <b>＋ → 插件 → 小克互动</b>。输入八位编号并开启互动，已选自动恢复则直接点击桌宠动作。</li></ol>
<p>只在目标对话打开一个互动侧栏。没有侧栏时，发起动作后 30 秒内在配对对话发送「小克互动」也能领取。</p>
<script>
window.addEventListener('message',e=>{
  if(e.source!==window.parent||e.data?.jsonrpc!=='2.0')return;
  if(e.data.method==='ping')window.parent.postMessage({jsonrpc:'2.0',id:e.data.id,result:{}},'*');
  else if(e.data.id===1&&e.data.result)
    window.parent.postMessage({jsonrpc:'2.0',method:'ui/notifications/initialized'},'*');
});
window.parent.postMessage({jsonrpc:'2.0',id:1,method:'ui/initialize',
  params:{appInfo:{name:'xiaoke-guide',version:'1.1.0'},appCapabilities:{},protocolVersion:'2026-01-26'}},'*');
</script>
</html>"""


PAGE = """<!doctype html><html lang="zh"><meta charset="utf-8">
<style>
body{font:14px/1.6 system-ui;color:#62351e;background:#fff9f0;padding:16px;margin:0}
h2{font-size:18px;margin:0}p{margin:10px 0}button,input{font:inherit;border-radius:9px;padding:7px 12px}
button{border:none;background:#bb4a18;color:white;cursor:pointer}input{border:1px solid #d8b490;width:9em;margin:4px 0}
#state{background:#f8ead5;padding:10px;border-radius:9px}button:disabled{opacity:.5}
</style><h2>小克互动</h2>
<p>请在已配对的对话打开此栏。已选自动恢复时直接点击桌宠动作，否则输入「连接诊断」的八位会话编号。</p>
<input maxlength="8" id="code" placeholder="会话编号" aria-label="会话编号">
<button id="toggle" disabled>开启互动</button><p id="state">正在连接反重力…</p>
<p>开启后，点击桌宠动作会向当前对话发送唤醒编号并调用模型。切换对话前请关闭互动。若未唤醒，可在配对对话发送「小克互动」。</p>
<script>
const pending = new Map(), state=document.querySelector('#state'), toggle=document.querySelector('#toggle');
let seq=0, generation=0, watch='';
const resume=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
let standby=false;
function post(obj){window.parent.postMessage({jsonrpc:'2.0',...obj},'*')}
function rpc(method,params){
  return new Promise((resolve,reject)=>{
    const id=++seq;
    const timer=setTimeout(()=>{pending.delete(id);reject()},8000);
    pending.set(id,r=>{clearTimeout(timer);r.error||r.result?.isError ? reject() : resolve(r.result)});
    post({id,method,params});
  })
}
window.addEventListener('message',e=>{
  if(e.source!==window.parent||e.data?.jsonrpc!=='2.0')return;
  const msg=e.data;
  if(msg.method==='ping'){post({id:msg.id,result:{}});return}
  if(msg.method||!pending.has(msg.id))return;
  pending.get(msg.id)(msg);pending.delete(msg.id);
});
async function query(args){
  const data=await rpc('tools/call',{name:'xiaoke_watch',arguments:args});
  return JSON.parse(data.content[0].text);
}
function stop(text){
  generation++;standby=false;watch='';toggle.disabled=false;toggle.textContent='开启互动';state.textContent=text;
}
async function tick(g){
  if(g!==generation)return;
  if(document.hidden)return setTimeout(()=>tick(g),1500);
  let delay=1000;
  try{
    const r=await query(watch?{watch}:{resume});
    if(g!==generation)return;
    if(r.status==='offline'){
      stop('等待自动恢复，或输入编号手动开启。');
      g=generation;delay=3000;
    }else if(r.status==='ready' && /^[0-9a-f]{32}$/.test(r.ticket)){
      if(document.hidden)return stop('请在配对对话发送「小克互动」。');
      standby=!watch;toggle.textContent='关闭互动';
      state.textContent='正在唤醒当前对话…';
      await rpc('ui/message',{role:'user',content:[{type:'text',text:'小克互动 '+r.ticket}]});
    }else{
      if(r.status==='armed')watch=r.watch;
      standby=!watch;toggle.textContent='关闭互动';
      state.textContent=r.status==='busy'?'请等待本轮结束。':standby?
        '自动恢复待验证。请在原对话保持此栏打开，点击桌宠动作时核对会话。':'互动已开启，保持侧栏打开。';
    }
  }catch{
    if(g!==generation)return;
    stop('暂未连接，正在重试。未收到互动可手动发送「小克互动」。');
    g=generation;delay=3000;
  }
  setTimeout(()=>tick(g),delay);
}
toggle.onclick=async()=>{
  if(watch||standby)return stop('此栏已停止唤醒。重新打开此栏可自动恢复。');
  const code=document.querySelector('#code').value.trim().toLowerCase();
  if(!/^[a-f0-9]{8}$/.test(code))return stop('请输入八位会话编号。');
  generation++;toggle.disabled=true;
  try{
    const r=await query({code});
    if(r.status!=='armed')return stop('请核对会话编号并选择「含回复」。');
    watch=r.watch;toggle.textContent='关闭互动';toggle.disabled=false;tick(++generation);
  }catch{stop('请检查小克和互动插件是否运行。')}
};
rpc('ui/initialize',{appInfo:{name:'xiaoke',version:'1.1.0'},appCapabilities:{},protocolVersion:'2026-01-26'})
.then(()=>{post({method:'ui/notifications/initialized'});stop('正在检查自动恢复…');tick(generation)})
.catch(()=>{state.textContent='侧栏不可用，请在配对对话发送「小克互动」。'});
</script></html>"""


if __name__ == "__main__":
    main()
