
import os, json, sqlite3, time, asyncio, secrets, re, sys
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional
import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

APP_NAME = "MultiAIDebate"
if os.name == "nt":
    DATA_DIR = Path(os.getenv("APPDATA", str(Path.home()))) / APP_NAME
else:
    DATA_DIR = Path(os.getenv("XDG_CONFIG_HOME", str(Path.home()/".config"))) / APP_NAME
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB = DATA_DIR / "debate.sqlite3"
app = FastAPI(title=APP_NAME)
app.add_middleware(CORSMiddleware, allow_origins=["http://127.0.0.1:5173","http://localhost:5173","tauri://localhost"], allow_methods=["*"], allow_headers=["*"])

def conn():
    c=sqlite3.connect(DB); c.row_factory=sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS roles(id TEXT PRIMARY KEY,name TEXT NOT NULL,avatar TEXT,base_url TEXT NOT NULL,api_key TEXT NOT NULL,model TEXT NOT NULL,stance TEXT NOT NULL,enabled INTEGER DEFAULT 1,status TEXT DEFAULT 'unknown',reason TEXT DEFAULT '')""")
    c.execute("""CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,topic TEXT NOT NULL,title TEXT NOT NULL,created TEXT NOT NULL,updated TEXT NOT NULL,rounds INTEGER DEFAULT 2,max_chars INTEGER DEFAULT 150,ai_host INTEGER DEFAULT 0,paused INTEGER DEFAULT 0,finished INTEGER DEFAULT 0,conclusion TEXT DEFAULT '')""")
    c.execute("""CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT,session_id TEXT NOT NULL,role_id TEXT,role_name TEXT NOT NULL,content TEXT NOT NULL,quote TEXT DEFAULT '',stage TEXT NOT NULL,created TEXT NOT NULL,kind TEXT DEFAULT 'speech')""")
    c.commit(); return c
def now(): return datetime.now().astimezone().isoformat(timespec="seconds")
def role_public(r):
    d=dict(r); d.pop("api_key",None); return d

class RoleIn(BaseModel):
    id: Optional[str]=None
    name: str
    avatar: Optional[str]=None
    base_url: str
    api_key: str=""
    model: str
    stance: str="提议"
class SessionIn(BaseModel):
    topic: str
    rounds: int=2
    max_chars: int=150
    ai_host: bool=False
class RenameIn(BaseModel): title: str
class ControlIn(BaseModel): action: str

async def probe(base_url,key,model):
    if not base_url or not model: return False,"地址或模型名为空"
    url=base_url.rstrip("/")
    if not url.endswith("/chat/completions"): url += "/chat/completions"
    try:
        async with httpx.AsyncClient(timeout=12) as client:
            r=await client.post(url,headers={"Authorization":f"Bearer {key}","Content-Type":"application/json"},json={"model":model,"messages":[{"role":"user","content":"Reply with OK."}],"max_tokens":2,"stream":False})
        if r.status_code==401 or r.status_code==403: return False,"密钥错误或无访问权限"
        if r.status_code==404: return False,"地址或模型不存在（HTTP 404）"
        if r.status_code==429: return False,"服务商限流（HTTP 429）"
        if r.status_code>=500: return False,f"服务端错误（HTTP {r.status_code}）"
        if r.status_code>=400:
            body=r.text[:180].lower()
            return False,("模型不存在" if "model" in body else f"请求失败（HTTP {r.status_code}）")
        return True,"连接正常"
    except httpx.TimeoutException: return False,"超时"
    except httpx.ConnectError: return False,"地址不通"
    except Exception as e: return False,"连接失败："+type(e).__name__

@app.get("/api/health")
def health(): return {"ok":True}
@app.get("/api/roles")
def get_roles():
    c=conn(); rows=c.execute("select * from roles order by rowid").fetchall(); c.close()
    return [role_public(x) for x in rows]
@app.post("/api/roles")
async def save_role(x:RoleIn):
    if not x.name.strip(): raise HTTPException(400,"名称不能为空")
    c=conn()
    duplicate=c.execute("select id from roles where name=? and id!=?",(x.name.strip(),x.id or "")).fetchone()
    if duplicate: c.close(); raise HTTPException(400,"角色名称不能重复")
    rid=x.id or secrets.token_hex(8)
    old=c.execute("select api_key from roles where id=?",(rid,)).fetchone()
    key=x.api_key if x.api_key else (old["api_key"] if old else "")
    ok,reason=await probe(x.base_url,key,x.model)
    c.execute("""INSERT INTO roles(id,name,avatar,base_url,api_key,model,stance,status,reason) VALUES(?,?,?,?,?,?,?,?,?)
    ON CONFLICT(id) DO UPDATE SET name=excluded.name,avatar=excluded.avatar,base_url=excluded.base_url,api_key=excluded.api_key,model=excluded.model,stance=excluded.stance,status=excluded.status,reason=excluded.reason""",
    (rid,x.name.strip(),x.avatar,x.base_url,key,x.model,x.stance,"connected" if ok else "disconnected",reason))
    c.commit(); row=c.execute("select * from roles where id=?",(rid,)).fetchone(); c.close()
    return role_public(row)
@app.post("/api/roles/{rid}/probe")
async def reprobe(rid):
    c=conn(); r=c.execute("select * from roles where id=?",(rid,)).fetchone()
    if not r: c.close(); raise HTTPException(404,"角色不存在")
    ok,reason=await probe(r["base_url"],r["api_key"],r["model"])
    c.execute("update roles set status=?,reason=? where id=?",("connected" if ok else "disconnected",reason,rid)); c.commit()
    out=role_public(c.execute("select * from roles where id=?",(rid,)).fetchone()); c.close(); return out
@app.delete("/api/roles/{rid}")
def delete_role(rid):
    c=conn(); c.execute("delete from roles where id=?",(rid,)); c.commit(); c.close(); return {"ok":True}
@app.get("/api/sessions")
def sessions():
    c=conn(); rows=c.execute("select * from sessions order by updated desc").fetchall()
    out=[]
    for r in rows:
        d=dict(r); d["role_count"]=c.execute("select count(distinct role_id) from messages where session_id=? and role_id is not null",(r["id"],)).fetchone()[0]; out.append(d)
    c.close(); return out
@app.post("/api/sessions")
def create_session(x:SessionIn):
    if not x.topic.strip(): raise HTTPException(400,"请填写辩题")
    sid=secrets.token_hex(10); t=now(); c=conn()
    c.execute("insert into sessions(id,topic,title,created,updated,rounds,max_chars,ai_host) values(?,?,?,?,?,?,?,?)",(sid,x.topic.strip(),x.topic.strip()[:30],t,t,max(1,min(5,x.rounds)),max(30,min(1500,x.max_chars)),int(x.ai_host)))
    c.commit(); c.close(); return {"id":sid}
@app.patch("/api/sessions/{sid}")
def rename(sid,x:RenameIn):
    c=conn(); c.execute("update sessions set title=?,updated=? where id=?",(x.title.strip(),now(),sid)); c.commit(); c.close(); return {"ok":True}
@app.delete("/api/sessions/{sid}")
def delete_session(sid):
    c=conn(); c.execute("delete from messages where session_id=?",(sid,)); c.execute("delete from sessions where id=?",(sid,)); c.commit(); c.close(); return {"ok":True}
@app.get("/api/sessions/{sid}/messages")
def messages(sid):
    c=conn(); rows=c.execute("select * from messages where session_id=? order by id",(sid,)).fetchall(); c.close(); return [dict(x) for x in rows]
def add_msg(c,sid,rid,name,content,quote,stage,kind="speech"):
    c.execute("insert into messages(session_id,role_id,role_name,content,quote,stage,created,kind) values(?,?,?,?,?,?,?,?)",(sid,rid,name,content,quote,stage,now(),kind))
    c.execute("update sessions set updated=? where id=?",(now(),sid)); return c.execute("select last_insert_rowid()").fetchone()[0]
@app.get("/api/sessions/{sid}/export")
def export(sid):
    c=conn(); s=c.execute("select * from sessions where id=?",(sid,)).fetchone()
    if not s: c.close(); raise HTTPException(404,"会话不存在")
    ms=c.execute("select * from messages where session_id=? order by id",(sid,)).fetchall(); c.close()
    lines=[f"# {s['topic']}","",f"- 创建时间：{s['created']}",f"- 轮数：{s['rounds']}",""]
    for m in ms:
        if m["kind"]=="system": lines += [f"> {m['content']}",""]
        elif m["kind"]=="conclusion": lines += ["## 最终结论",m["content"],""]
        else: lines += [f"### {m['role_name']} · {m['stage']} · {m['created']}",f"> {m['quote']}" if m["quote"] else "",m["content"],""]
    return {"markdown":"\n".join(lines)}
async def stream_model(role, prompt, history, max_chars, quote=""):
    url=role["base_url"].rstrip("/")
    if not url.endswith("/chat/completions"): url+="/chat/completions"
    msgs=[{"role":"system","content":f"你是辩论角色「{role['name']}」，定位：{role['stance']}。请用中文简洁发言，最多{max_chars}个汉字。第二轮开始必须明确质疑对象及消息编号，格式如“质疑 #5：…”。若你是被质疑方，必须选择“接受并修改”或“反驳并说明理由”。"}]
    msgs += history
    msgs.append({"role":"user","content":prompt})
    headers={"Authorization":f"Bearer {role['api_key']}","Content-Type":"application/json"}
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                async with client.stream("POST",url,headers=headers,json={"model":role["model"],"messages":msgs,"stream":True,"max_tokens":max(512,max_chars*5)}) as resp:
                    if resp.status_code==429:
                        if attempt<2: await asyncio.sleep(10); continue
                        raise RuntimeError("限流（429），连续失败")
                    if resp.status_code in (401,403): raise RuntimeError("密钥错误")
                    if resp.status_code==404: raise RuntimeError("模型不存在或地址错误")
                    if resp.status_code>=400: raise RuntimeError(f"请求失败 HTTP {resp.status_code}")
                    async for line in resp.aiter_lines():
                        if line.startswith("data: "):
                            raw=line[6:]
                            if raw=="[DONE]": return
                            try:
                                obj=json.loads(raw); delta=obj["choices"][0]["delta"].get("content","")
                                if delta: yield delta
                            except (ValueError,KeyError,IndexError): pass
            return
        except httpx.TimeoutException:
            if attempt==2: raise RuntimeError("超时")
        except httpx.ConnectError:
            if attempt==2: raise RuntimeError("地址不通")
        except RuntimeError:
            raise
        except Exception as e:
            if attempt==2: raise RuntimeError("请求失败："+type(e).__name__)
        await asyncio.sleep(1)

@app.post("/api/sessions/{sid}/run")
async def run_debate(sid):
    c=conn(); s=c.execute("select * from sessions where id=?",(sid,)).fetchone()
    if not s: c.close(); raise HTTPException(404,"会话不存在")
    c.close()
    async def events():
        c=conn()
        try:
            roles=[dict(r) for r in c.execute("select * from roles where enabled=1 order by rowid").fetchall()]
            if not roles:
                yield "event: error\ndata: "+json.dumps({"message":"还没有配置 AI 角色"},ensure_ascii=False)+"\n\n"; return
            for rnd in range(1,s["rounds"]+1):
                if c.execute("select paused from sessions where id=?",(sid,)).fetchone()["paused"]: break
                stage="立论阶段" if rnd==1 else "交叉质询"
                add_msg(c,sid,None,"主持人",f"第 {rnd}/{s['rounds']} 轮 · {stage}。按顺序开始发言。","",stage,"system"); c.commit()
                yield "event: system\ndata: "+json.dumps({"content":f"第 {rnd}/{s['rounds']} 轮 · {stage}。按顺序开始发言。"},ensure_ascii=False)+"\n\n"
                ordered=roles[rnd-1:]+roles[:rnd-1]
                for role in ordered:
                    c2=conn(); state=c2.execute("select paused from sessions where id=?",(sid,)).fetchone(); c2.close()
                    if not state or state["paused"]: return
                    if role["status"]!="connected":
                        yield "event: skipped\ndata: "+json.dumps({"name":role["name"],"reason":role["reason"]},ensure_ascii=False)+"\n\n"; continue
                    hist=[]
                    if rnd>1:
                        prior=conn(); ms=prior.execute("select role_name,content,id from messages where session_id=? and kind='speech' order by id",(sid,)).fetchall(); prior.close()
                        hist=[{"role":"assistant","content":f"#{m['id']} {m['role_name']}：{m['content']}"} for m in ms]
                    prompt=f"辩题：{s['topic']}\n这是第 {rnd} 轮。"+("请独立提出你的立场、理由和例证，不要假设看过其他角色的发言。" if rnd==1 else "请阅读全部历史，提出明确质疑或回应。")
                    yield "event: typing\ndata: "+json.dumps({"name":role["name"]},ensure_ascii=False)+"\n\n"
                    textbuf=""
                    try:
                        async for chunk in stream_model(role,prompt,hist,s["max_chars"]):
                            textbuf+=chunk
                            yield "event: token\ndata: "+json.dumps({"name":role["name"],"token":chunk},ensure_ascii=False)+"\n\n"
                        if not textbuf: textbuf="（本轮未生成有效内容）"
                        c.execute("update roles set status='connected',reason='连接正常' where id=?",(role["id"],))
                        mid=add_msg(c,sid,role["id"],role["name"],textbuf,"",stage_key); c.commit()
                        yield "event: message\ndata: "+json.dumps({"id":mid,"name":role["name"],"content":textbuf,"stage":stage},ensure_ascii=False)+"\n\n"
                    except Exception as e:
                        reason=str(e)[:100]
                        c.execute("update roles set status='disconnected',reason=? where id=?",(reason,role["id"])); c.commit()
                        yield "event: failed\ndata: "+json.dumps({"name":role["name"],"reason":reason},ensure_ascii=False)+"\n\n"
            c.execute("update sessions set finished=1,paused=0 where id=?",(sid,)); c.commit()
            ms=c.execute("select role_name,content from messages where session_id=? and kind='speech' order by id",(sid,)).fetchall()
            summary="；".join([f"{m['role_name']}：{m['content'][:70]}" for m in ms[-len(roles):]])
            conclusion="综合各方观点，建议围绕核心争议进一步核验事实与适用条件。主要观点："+summary
            add_msg(c,sid,None,"主持人",conclusion,"","总结","conclusion"); c.commit()
            yield "event: conclusion\ndata: "+json.dumps({"content":conclusion},ensure_ascii=False)+"\n\n"
            yield "event: done\ndata: {}\n\n"
        finally: c.close()
    return StreamingResponse(events(),media_type="text/event-stream",headers={"Cache-Control":"no-cache","X-Accel-Buffering":"no"})
@app.post("/api/sessions/{sid}/control")
def control(sid,x:ControlIn):
    c=conn()
    if x.action=="stop": c.execute("update sessions set paused=1 where id=?",(sid,))
    elif x.action=="continue": c.execute("update sessions set paused=0,finished=0 where id=?",(sid,))
    else: c.close(); raise HTTPException(400,"未知操作")
    c.commit(); c.close(); return {"ok":True}
@app.get("/api/sessions/{sid}")
def get_session(sid):
    c=conn(); r=c.execute("select * from sessions where id=?",(sid,)).fetchone(); c.close()
    if not r: raise HTTPException(404,"会话不存在")
    return dict(r)

# After `npm run build`, the same local service also serves the browser edition.
# API routes remain available under /api; no public bind is enabled by default.
WEB_DIST = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "web" / "dist"
if WEB_DIST.exists():
    app.mount("/", StaticFiles(directory=str(WEB_DIST), html=True), name="web")

if __name__=="__main__":
    import uvicorn
    uvicorn.run(app,host="127.0.0.1",port=int(os.getenv("DEBATE_PORT","8765")),log_level="warning")
