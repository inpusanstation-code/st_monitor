"""K2 라인 도우미: 팀 RAG(로그 도우미·라인 현황판)와 hearth(문서 답·AI 연결)를 한 프로그램, 한 주소로 띄운다.

- 화면과 주소는 팀 RAG 그대로(http://127.0.0.1:18182/#rag). hearth는 따로 서버를 띄우지 않고 이 프로그램 안에서 돈다.
- 문서 질문은 hearth 검색 엔진을 바로 부른다(HTTP 없이). AI 연결은 화면의 [문서·AI 연결]에서 고른다.
- 설비에는 읽기만 한다. 설정은 settings.json (두 소스 폴더 위치, 라인 값을 읽을 곳).
"""
import json
import re
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
CFG = json.loads((HERE / "settings.json").read_text(encoding="utf-8"))
sys.path.insert(0, str(HERE))
import paths  # noqa: E402  (폴더 경로: 상대 경로는 이 앱 폴더 기준)
if paths.check(CFG):
    sys.exit("폴더 설정이 이 PC와 맞지 않습니다. 켜기.bat 으로 켜면 설정 화면이 열립니다: %s" % paths.check(CFG))
TEAM, HEARTH = paths.full(CFG["team_rag"]), paths.full(CFG["hearth"])
os.environ.setdefault("K2_DEV_PG_BIN", str(paths.full(CFG["pg_bin"])))
os.environ["K2_DEV_LINE_SOURCES"] = str(HERE / "line_sources.json")
os.environ["K2_DEV_HEARTH_URL"] = "local"          # 문서 답 단계를 켠다 (실제 호출은 아래 HEARTH_LOCAL)
os.environ.setdefault("K2_DEV_DOCS", str(paths.full(CFG["docs"])) if CFG.get("docs") else "")
for p in (TEAM / "app", TEAM / "rag", HEARTH):
    sys.path.insert(0, str(p))
os.chdir(HEARTH)

import model_setup  # noqa: E402  (hearth)
if CFG.get("embed_model_dir"):
    model_setup.MODELS["local_ko"]["dir"] = paths.full(CFG["embed_model_dir"])
import app_update  # noqa: E402
app_update.start_background = lambda: None            # 새 버전 확인으로 밖에 나가지 않는다
import server as hearth_server  # noqa: E402
import cli_llm  # noqa: E402
import keystore  # noqa: E402
from config import load_settings, save_settings  # noqa: E402

import dev  # noqa: E402  (team RAG)
import cluster  # noqa: E402
import assist_graph  # noqa: E402
from fastapi import Body  # noqa: E402

app = dev.app

# ---- 기록을 다른 곳의 PostgreSQL DB에서 읽기 (읽기 전용). 연결이 안 되거나 표가 모자라면 이 PC 안 DB로 켠다.
import dbext  # noqa: E402
import viewer  # noqa: E402
DB_NOW = {"external": False, "note": "이 PC 안 DB를 씁니다."}
if dbext.wanted(CFG):
    _ok, _note = dbext.test(CFG)
    DB_NOW.update(external=_ok, note=_note if _ok else _note + " → 지금은 이 PC 안 DB로 켜져 있습니다.")
    if _ok:
        viewer.connect = lambda *a, **k: dbext.connect(CFG)
    print("DB: " + DB_NOW["note"], flush=True)
assist_graph.HEARTH_LOCAL = lambda question: hearth_server.rag_engine.query(question, top_k=4)

_team_lifespan = app.router.lifespan_context


@asynccontextmanager
async def lifespan(a):
    async with _team_lifespan(a):
        async with hearth_server.lifespan(hearth_server.app):   # 문서 색인·검색 모델 준비
            yield


app.router.lifespan_context = lifespan

# ---------------------------------------------------------------- 태블릿 접속
# 켠 PC의 공장 네트워크 주소를 스스로 찾아 그 주소로도 연다. 다른 기기는 보기만 되고, 조작은 비밀번호가 맞아야 한다(access.py).
import access  # noqa: E402
from urllib.parse import urlsplit  # noqa: E402
from fastapi import Request  # noqa: E402
from fastapi.responses import HTMLResponse, JSONResponse  # noqa: E402

_first = json.loads((HERE / "line_sources.json").read_text(encoding="utf-8"))
_toward = next((urlsplit(u).hostname for k in ("st2_web", "st3_gateway", "st1_monitor") for u in (_first.get(k) or [])
                if urlsplit(u).hostname and not urlsplit(u).hostname.startswith("127.")), "192.168.3.1")
LAN_IP = access.lan_ip(_toward) if CFG.get("lan", True) else ""
for _m in app.user_middleware:        # 팀 화면은 127.0.0.1 이름만 받게 돼 있어, 이 PC의 공장 주소를 더한다
    _opts = getattr(_m, "kwargs", None) or getattr(_m, "options", {})
    if LAN_IP and "allowed_hosts" in _opts and LAN_IP not in _opts["allowed_hosts"]:
        _opts["allowed_hosts"] = list(_opts["allowed_hosts"]) + [LAN_IP]


@app.middleware("http")
async def _guard(request: Request, call_next):
    client = request.client.host if request.client else ""
    ok, code, why = access.decide(client, request.method, request.headers.get("x-k2-key", ""), LAN_IP, CFG.get("control_key"))
    if not ok:
        return JSONResponse({"ok": False, "locked": True, "error": why}, status_code=code)
    resp = await call_next(request)
    if request.method == "GET" and request.url.path == "/vision" and resp.status_code == 200:
        # 비전 실시간 화면은 따로 만들어진 화면이라 상단 메뉴가 없다. 같은 상단 메뉴와 탭 줄을 끼워 넣는다 (팀 파일은 그대로).
        body = b"".join([chunk async for chunk in resp.body_iterator]).decode("utf-8", "replace")
        try:
            bar = (HERE / "topbar.html").read_text(encoding="utf-8")
        except OSError:
            bar = ""
        if "<main>" in body and bar:
            body = body.replace("<main>", bar + "<main>", 1)
        headers = {k: v for k, v in resp.headers.items() if k.lower() not in ("content-length", "content-type")}
        return HTMLResponse(body, headers=headers)
    return resp


def _access_state(request, extra=None):
    client = request.client.host if request.client else ""
    local = access.is_local(client, LAN_IP)
    out = {"local": local, "lan_url": f"http://{LAN_IP}:{cluster.WEB_PORT}/#rag" if LAN_IP else "", "key_set": bool(CFG.get("control_key")),
           "unlocked": local or access.key_ok(CFG.get("control_key"), request.headers.get("x-k2-key", ""))}
    out.update(extra or {})
    return out


# ---- 설정 화면: 폴더 경로와 설비 주소 (이 PC에서만 열린다)
from fastapi.responses import HTMLResponse  # noqa: E402


def _local(request):
    return access.is_local(request.client.host if request.client else "", LAN_IP)


@app.get("/settings")
def settings_page(request: Request):
    if not _local(request):
        return HTMLResponse("<meta charset=utf-8><p>설정은 이 프로그램을 켠 PC에서만 바꿀 수 있습니다.</p>", status_code=403)
    return HTMLResponse(paths.page(db_note="지금: " + DB_NOW["note"] if dbext.wanted(CFG) or DB_NOW["external"] else "", db_pw=bool(dbext.password())),
                        headers={"Cache-Control": "no-store"})


@app.post("/settings/pick")
def settings_pick(request: Request, body: dict = Body(...)):
    if not _local(request):
        return JSONResponse({"ok": False, "error": "이 프로그램을 켠 PC에서만 됩니다."}, status_code=403)
    return paths.pick(str(body.get("key") or ""))     # 이 PC 화면에 탐색기 고르기 창이 뜬다


@app.post("/settings")
async def settings_save(request: Request):
    if not _local(request):
        return HTMLResponse("<meta charset=utf-8><p>설정은 이 프로그램을 켠 PC에서만 바꿀 수 있습니다.</p>", status_code=403)
    keep = {k: CFG[k] for k in ("plc_write", "control_key") if k in CFG}       # 이 화면에 없는 설정은 그대로 둔다
    raw = (await request.body())[:20000].decode("utf-8", "replace")
    bad, addr_bad = paths.apply(raw)
    from urllib.parse import parse_qs
    pw = (parse_qs(raw).get("db_password") or [""])[0]
    if pw:
        dbext.set_password(pw)     # 자격 증명 관리자에만 저장
    new = {**paths.load()[0], **keep}
    note = ("연결 시험: " + dbext.test(new)[1]) if dbext.wanted(new) else ""
    CFG.update(new)
    return HTMLResponse(paths.page(saved=True, addr_bad=addr_bad, db_note=note.replace("연결 시험: 연결됨", "연결됨"), db_pw=bool(dbext.password())),
                        headers={"Cache-Control": "no-store"})


@app.get("/api/access")
def access_get(request: Request):
    return _access_state(request)


@app.post("/api/access")
def access_set(request: Request, body: dict = Body(...)):
    client = request.client.host if request.client else ""
    if "set" in body or body.get("clear"):
        if not access.is_local(client, LAN_IP):
            return _access_state(request, {"ok": False, "error": "비밀번호는 이 앱을 켠 PC에서만 바꿀 수 있습니다."})
        pw = "" if body.get("clear") else str(body.get("set") or "")
        if pw and len(pw) < 4:
            return _access_state(request, {"ok": False, "error": "4글자 이상으로 정해 주세요."})
        if pw:
            CFG["control_key"] = access.make_key(pw)
        else:
            CFG.pop("control_key", None)
        (HERE / "settings.json").write_text(json.dumps(CFG, ensure_ascii=False, indent=1), encoding="utf-8")
    return _access_state(request, {"ok": True})

MODEL_OF = {"claude_cli": "claude_cli_model", "codex_cli": "codex_cli_model", "anthropic": "anthropic_model",
            "openai": "openai_model", "gemini": "gemini_model"}
MODEL_HINTS = {"claude_cli": ["sonnet", "opus", "haiku"]}   # Claude Code가 받는 짧은 이름. 다른 이름은 직접 적는다
API_KEY_OF = {"anthropic": "anthropic_api_key", "openai": "openai_api_key", "gemini": "gemini_api_key"}


def _providers():
    keys = keystore.status()
    out = [{"id": k, "name": v + " (이 PC 로그인 · 키 없이)", "ready": True} for k, v in cli_llm.PROVIDERS.items()]
    for pid, key in API_KEY_OF.items():
        out.append({"id": pid, "name": pid + " API 키", "ready": bool((keys.get(key) or {}).get("set"))})
    return out


@app.get("/api/ai")
def ai_state():
    s = hearth_server.get_status()
    cur = load_settings()
    return {"provider": s["settings"]["llm_provider"], "label": s["ai_label"], "providers": _providers(),
            "model": getattr(cur, MODEL_OF.get(cur.llm_provider, ""), "") if cur.llm_provider in MODEL_OF else "",
            "model_hints": MODEL_HINTS.get(cur.llm_provider, []),
            "docs": s["sync"].get("total_files"), "chunks": s["sync"].get("total_db_chunks"),
            "syncing": s["sync"].get("syncing"), "last_sync": s["sync"].get("last_sync_time"), "folder": s["vault_path"],
            "model_ready": s["model"].get("ready")}


@app.post("/api/ai")
def ai_set(body: dict = Body(...)):
    if body.get("sync"):
        hearth_server.request_sync(False)
    if body.get("key_for") in API_KEY_OF and str(body.get("key") or "").strip():
        try:   # 키는 Windows 자격 증명 관리자에만 저장한다 (파일·화면·기록에 남기지 않음)
            keystore.put(API_KEY_OF[body["key_for"]], str(body["key"]).strip())
        except keystore.KeyStoreError as e:
            return {"ok": False, **ai_state(), "error": str(e)[:200]}
    pid = body.get("provider")
    if pid:
        if pid not in [p["id"] for p in _providers() if p["ready"]]:
            return {"ok": False, **ai_state(), "error": "이 AI는 API 키를 먼저 넣어야 합니다."}
        s = load_settings()
        s.llm_provider = pid
        save_settings(s)
    if "model" in body:
        import re
        name = str(body.get("model") or "").strip()
        if name and not re.fullmatch(r"[A-Za-z0-9._:\-\[\]/]{1,80}", name):
            return {"ok": False, **ai_state(), "error": "모델 이름에 쓸 수 없는 글자가 있습니다."}
        s = load_settings()
        if s.llm_provider in MODEL_OF:
            setattr(s, MODEL_OF[s.llm_provider], name)
            save_settings(s)
    return {"ok": True, **ai_state()}


# ---------------------------------------------------------------- 라인 전체 초기화
# 통합 HMI에 이미 있는 "라인 처음으로" 순서(LINE_HMI scenarios/01_라인_처음으로.py)를 부른다. 이 프로그램이 PLC에 직접 쓰지 않는다.
# 실제 실행은 화면에서 사람이 두 번 확인해야 한다: 시작할 때 한 번, 현장 정리를 확인할 때 한 번.
RESET_FILE = "01_라인_처음으로.py"
_SRC = json.loads((HERE / "line_sources.json").read_text(encoding="utf-8"))
LINE_HMI = (_SRC.get("line_hmi") or [""])[0].rstrip("/")


def _hmi(path, body=None):
    import re
    import urllib.error
    import urllib.request
    if not re.fullmatch(r"http://(127\.0\.0\.1|192\.168\.3\.\d{1,3}):\d{2,5}", LINE_HMI):
        raise ValueError("통합 HMI 주소가 설정되지 않았습니다.")
    req = urllib.request.Request(LINE_HMI + path, None if body is None else json.dumps(body).encode("utf-8"),
                                 {"Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=6) as r:
            return json.loads(r.read(2_000_000).decode("utf-8"))
    except urllib.error.HTTPError as e:      # 통합 HMI가 거절한 이유를 그대로 돌려준다
        return json.loads(e.read(100_000).decode("utf-8") or "{}")


# ---- 초기화 때 함께 적용할 주소·값 (화면에서 등록, reset_values.json 에 저장)
VALUES_FILE = HERE / "reset_values.json"
SET_FILE = "02_라인_처음으로_설정값.py"
RESET_FILES = (RESET_FILE, SET_FILE)
ST2_ROUTE = {"M3000": ("set_control", "제어권 버튼"), "M3003": ("stop", "정지 요청 버튼"), "M3104": ("reset", "리셋 버튼"),
             "M3105": ("home", "처음으로 버튼")}
ST3_ROUTE = {"비움확인": ('st3.cmd("elev_empty")', "엘리베이터 비움 확인"), "리셋": ("st3.reset()", "리셋"),
             "제품표시": ("st3.product({on})", "제품 표시"), "비상정지": ("st3.estop({on})", "비상정지")}
_sw = None


def _st1_switches():
    global _sw
    if _sw is None:
        try:
            j = json.loads((Path(CFG.get("line_hmi_dir", "D:/HSJ/Project/LINE_HMI")) / "static/st1/st1_screen.json").read_text(encoding="utf-8"))
            _sw = []
            import re
            for part in j["parts"]:
                if part["kind"] == "비트 스위치":
                    _sw.append((part["addr"], None))
                elif "스위치" in part["kind"]:
                    m = re.search(r"상수 쓰기 (\d+)", part["note"])
                    if m:
                        _sw.append((part["addr"], int(m.group(1))))
        except (OSError, ValueError, KeyError):
            _sw = []
    return _sw


def _route(item):
    """이 주소·값을 지금 있는 길로 쓸 수 있는가 → (시나리오 코드 한 줄 또는 "", 설명)"""
    st, addr, val = item["st"], item["addr"].strip().upper(), int(item["value"])
    if st == "ST1":
        sw = _st1_switches()
        if (addr, None) in sw:
            return (f'st1.press("{addr}")', "ST1 패널 스위치로 한 번 누름") if val == 1 else ("", "이 주소는 누름(값 1)만 됩니다")
        if (addr, val) in sw:
            return f'st1.press("{addr}={val}")', "ST1 패널 스위치로 값 쓰기"
        vals = sorted({v for a, v in sw if a == addr and v is not None})
        return "", ("이 주소는 패널에 있는 값만 쓸 수 있습니다: " + ", ".join(map(str, vals))) if vals else "PLC10의 이 주소에 쓰는 길이 아직 없습니다"
    if st == "ST2":
        if addr in ST2_ROUTE:
            fn, name = ST2_ROUTE[addr]
            if fn in ("set_control", "stop"):
                return f"st2.{fn}({bool(val)})", f"ST2 {name}으로 {'켬' if val else '끔'}"
            return (f"st2.{fn}()", f"ST2 {name} 누름") if val == 1 else ("", "이 주소는 누름(값 1)만 됩니다")
        return "", "PLC30의 이 주소에 쓰는 길이 아직 없습니다 (Studio에 쓰기 기능이 필요)"
    if st == "ST3":
        key = item["addr"].strip().replace(" ", "")
        if key in ST3_ROUTE:
            code, name = ST3_ROUTE[key]
            return code.format(on=bool(val)), f"ST3 {name} 명령"
        return "", "PLC40의 이 주소에 쓰는 길이 아직 없습니다 (ST3 Gateway에 쓰기 기능이 필요). 쓸 수 있는 이름: " + ", ".join(ST3_ROUTE)
    return "", "모르는 역"


PLC_HOST = {"ST1": "192.168.3.10", "ST2": "192.168.3.30", "ST3": "192.168.3.40"}
WRITE_LOG = HERE / "reset_write.log"
DIRECT = {"state": "", "log": []}     # 기본 순서 뒤에 PLC 전용 포트로 쓰는 일의 진행


def _ports():
    """역마다 새 앱 전용 PLC 포트 (0 = 꺼짐). settings.json plc_write"""
    saved = CFG.get("plc_write") or {}
    return {st: {"host": (saved.get(st) or {}).get("host") or PLC_HOST[st], "port": int((saved.get(st) or {}).get("port") or 0)} for st in PLC_HOST}


def _direct(item):
    """버튼·명령으로 못 쓰는 주소를 전용 포트로 쓸 수 있는가 → (됨, 설명)"""
    import plc_write
    port = _ports().get(item["st"], {}).get("port")
    why = plc_write.check(item["addr"], int(item["value"]))
    if why:
        return False, why
    if not port:
        return False, "이 역의 PLC 전용 포트가 아직 설정되지 않았습니다 (아래 [PLC 전용 포트]에서 설정)"
    return True, "PLC에 직접 쓰기 (포트 %d), 기본 순서가 끝난 뒤" % port


def _values():
    try:
        items = json.loads(VALUES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        items = []
    for x in items:
        code, how = _route(x)
        x["direct"] = False
        if not code:
            ok, why = _direct(x)
            if ok or __import__("plc_write").parse(x["addr"]):   # D·M 주소면 직접 쓰기 쪽 설명을 보여 준다
                x["direct"], how = ok, why
        x["can"], x["how"] = bool(code) or x["direct"], how
    return items


def _say(text, lv=""):
    import time
    DIRECT["log"].append({"t": time.strftime("%H:%M:%S"), "lv": lv, "text": text})
    try:
        with open(WRITE_LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))
    except OSError:
        pass


def _direct_run(items, mode):
    """통합 HMI의 기본 순서가 끝나기를 기다렸다가, 끝났을 때만 등록한 값을 PLC에 쓴다"""
    import time
    import plc_write
    busy = ("running", "confirm", "aborting")
    seen, t0 = False, time.time()
    while time.time() - t0 < 900:
        try:
            st = _hmi("/api/scn")["status"].get("state")
        except Exception:  # noqa: BLE001
            st = "?"
        seen = seen or st in busy
        if st not in busy and st != "?" and (seen or time.time() - t0 > 5):
            break
        time.sleep(1)
    if st != "done":
        _say("기본 순서가 끝나지 않아 PLC 직접 쓰기 %d개는 하지 않았습니다" % len(items), "e")
        DIRECT["state"] = ""
        return
    DIRECT["state"] = "writing"
    ports, bad = _ports(), 0
    for x in items:
        name = "%s %s = %s%s" % (x["st"], x["addr"], x["value"], " (%s)" % x["note"] if x.get("note") else "")
        if mode != "live":
            _say("(연습: 쓰지 않음) PLC 직접 쓰기: " + name, "s")
            continue
        try:
            old, new = plc_write.write(ports[x["st"]]["host"], ports[x["st"]]["port"], x["addr"], int(x["value"]))
            same = new == (int(x["value"]) & 0xFFFF)
            bad += 0 if same else 1
            _say("PLC 직접 쓰기: %s · 이전 %s → 지금 %s%s" % (name, old, new, "" if same else " (쓴 값과 다름: 래더가 다시 바꾼 것으로 보임)"), "ok" if same else "e")
        except Exception as e:  # noqa: BLE001
            bad += 1
            _say("PLC 직접 쓰기 실패: %s · %s" % (name, e), "e")
        time.sleep(0.2)
    _say("PLC 직접 쓰기 %d개 끝%s" % (len(items), "" if not bad else " · 안 된 것 %d개" % bad), "ok" if not bad else "e")
    DIRECT["state"] = ""


def _save_values(items):
    keep = [{k: x[k] for k in ("id", "st", "addr", "value", "note", "on")} for x in items]
    VALUES_FILE.write_text(json.dumps(keep, ensure_ascii=False, indent=1), encoding="utf-8")


import reset_base  # noqa: E402  (기본 순서: 화면에서 보고 고침)


def _scenario(items):
    """등록한 값(과 고친 기본 순서)을 넣은 시나리오 글. 기본 순서를 안 고쳤으면 통합 HMI의 reset_all 을 그대로 부른다."""
    ask = "라인을 처음 상태로 되돌리고 등록한 값을 적용합니다." if items else "라인을 처음 상태로 되돌립니다."
    lines = ['"""라인 처음으로 + 화면에서 등록한 초기화 값 적용. K2 라인 도우미가 자동으로 만든 파일 (직접 고치지 마세요)."""',
             'NAME = "라인 처음으로 + 설정값"', "AUTO_RESET = False", "", "", "def run(line):",
             "    st1, st2, st3 = line.st1, line.st2, line.st3"]
    if reset_base.changed():
        lines += reset_base.code(ask) + ["    return _values(line)", "", "", "def _values(line):", "    st1, st2, st3 = line.st1, line.st2, line.st3"]
    else:
        lines += ["    line.reset_all(%s)" % json.dumps(ask, ensure_ascii=False)]
    for x in items:
        code, _ = _route(x)
        label = json.dumps(f"설정값 적용: {x['st']} {x['addr']} = {x['value']}" + (f" ({x['note']})" if x.get("note") else ""), ensure_ascii=False)
        lines += [f"    line.log({label})", f"    {code}", "    line.sleep(0.5)"]
    lines += ['    line.log("등록한 값 %d개 적용 끝")' % len(items), "", "", "def on_abort(line):",
              '    line.log("초기화 중단: " + line.snapshot())', ""]
    return "\n".join(lines)


@app.get("/api/reset/values")
def values_get():
    import plc_write
    import value_src
    items, base = _values(), reset_base.view()
    try:        # 지금 값: 전용 포트가 있으면 PLC에서, 없으면 떠 있는 화면들에서 읽고 읽은 곳을 같이 보낸다
        now = value_src.lookup([(x["st"], x["addr"]) for x in items + base if x["addr"]], line_state._get,
                               json.loads((HERE / "line_sources.json").read_text(encoding="utf-8")), _ports(), plc_write.read)
    except Exception:  # noqa: BLE001
        now = {}
    for x in items + base:
        x["now"] = now.get((x["st"], x["addr"])) or {"value": None, "source": "", "note": ""}
        if x["now"]["value"] is None and x in base and x.get("value") is None and x["addr"]:
            x["now"]["note"] = "누르는 버튼이라 읽는 값이 없습니다"
    return {"items": items, "base": base, "base_changed": reset_base.changed(), "ports": _ports(), "st3_names": list(ST3_ROUTE), "st2_addrs": list(ST2_ROUTE),
            "st1_addrs": sorted({a for a, _ in _st1_switches()})}


@app.post("/api/reset/values")
def values_set(body: dict = Body(...)):
    import re
    import uuid
    items = _values()
    act = body.get("action")
    if act == "add":
        st, addr, note = str(body.get("st") or ""), str(body.get("addr") or "").strip()[:20], str(body.get("note") or "").strip()[:60]
        try:
            val = int(str(body.get("value")).strip())
        except ValueError:
            return {"ok": False, "error": "값은 숫자로 적어 주세요.", **values_get()}
        if st not in ("ST1", "ST2", "ST3") or not re.fullmatch(r"[A-Za-z]{1,2}\d{1,5}|[가-힣]{2,8}", addr) or not -32768 <= val <= 65535:
            return {"ok": False, "error": "역(ST1·ST2·ST3), 주소(예: D7225, M3105), 값(숫자)을 확인해 주세요.", **values_get()}
        if len(items) >= 40:
            return {"ok": False, "error": "40개까지 등록할 수 있습니다.", **values_get()}
        items.append({"id": uuid.uuid4().hex[:8], "st": st, "addr": addr.upper() if addr.isascii() else addr, "value": val, "note": note, "on": True})
    elif act in ("delete", "toggle"):
        for x in list(items):
            if x["id"] == body.get("id"):
                if act == "delete":
                    items.remove(x)
                else:
                    x["on"] = not x["on"]
    elif act in ("base_set", "base_default"):
        err = ""
        if act == "base_default":
            reset_base.reset()
        else:
            num = lambda k: int(body[k]) if str(body.get(k, "")).strip().lstrip("-").isdigit() else None
            if ("value" in body and num("value") is None) or ("wait" in body and num("wait") is None):
                err = "숫자로 적어 주세요."
            else:
                err = reset_base.update(str(body.get("id")), body.get("on") if isinstance(body.get("on"), bool) else None, num("value"), num("wait"))
        return {"ok": not err, "error": err, **values_get()}
    elif act == "ports":
        new = {}
        for st in PLC_HOST:
            try:
                n = int(str((body.get("ports") or {}).get(st) or 0).strip() or 0)
            except ValueError:
                n = -1
            if n != 0 and not 1024 <= n <= 65535:
                return {"ok": False, "error": "포트는 1024 ~ 65535 사이 숫자로, 끄려면 0으로 적어 주세요.", **values_get()}
            new[st] = {"host": _ports()[st]["host"], "port": n}
        CFG["plc_write"] = new
        (HERE / "settings.json").write_text(json.dumps(CFG, ensure_ascii=False, indent=1), encoding="utf-8")
        return {"ok": True, **values_get()}
    else:
        return {"ok": False, "error": "모르는 동작", **values_get()}
    _save_values(items)
    return {"ok": True, **values_get()}


# ---- 찌꺼기 값 점검: 초기화 뒤에도 남은 값을 찾아 위 목록에 추가하라고 추천한다 (읽기만)
import residue  # noqa: E402
import line_state  # noqa: E402
import addr_roles  # noqa: E402


def _how(st, addr, value):
    item = {"st": st, "addr": addr, "value": value}
    code, text = _route(item)
    if code:
        return True, text
    return _direct(item)


def _suggest(scan=True):
    src = json.loads((HERE / "line_sources.json").read_text(encoding="utf-8"))
    if not scan:
        return {"items": None, "baseline": residue.baseline_info()}
    out = residue.scan(line_state._get, src, lambda a: addr_roles.ROLE.get(a, ""), _how, {(x["st"], x["addr"]) for x in _values()})
    left = line_state.live(str(HERE / "line_sources.json")).get("leftovers") or []
    out["manual"] = [x for x in left if not x["clean"] and not re.fullmatch(r"[DM]\d+", x["item"])][:12]     # 주소로 지울 수 없는 것
    return out


@app.get("/api/reset/suggest")
def suggest_get(scan: int = 0):
    return _suggest(bool(scan))


@app.post("/api/reset/suggest")
def suggest_set(body: dict = Body(...)):
    act, err = body.get("action"), ""
    src = json.loads((HERE / "line_sources.json").read_text(encoding="utf-8"))
    if act == "baseline":
        missing = residue.save_baseline(line_state._get, src)
        err = ("읽지 못한 역은 기준에 없습니다: " + ", ".join(missing)) if missing else ""
    elif act == "ignore":
        residue.ignore(str(body.get("st"))[:4], str(body.get("addr"))[:8])
    elif act == "unignore":
        residue.clear_ignore()
    elif act in ("add", "add_all"):
        for x in (_suggest()["items"] or []):
            if x["kind"] == "add" and not x["registered"] and (act == "add_all" or (x["st"], x["addr"]) == (body.get("st"), body.get("addr"))):
                r = values_set({"action": "add", "st": x["st"], "addr": x["addr"], "value": x["want"], "note": (x["role"] or "찌꺼기 값 점검에서 추가")[:60]})
                err = err or (r.get("error") or "")
    else:
        return {"ok": False, "error": "모르는 동작", **_suggest(False)}
    return {"ok": not err, "error": err, **_suggest()}


# ---- 트리거: 읽은 값이 조건에 맞는 순간 등록해 둔 Python 파일을 실행한다 (LangGraph: 값 읽기 → 조건 확인 → 실행 → 기록)
import triggers  # noqa: E402
import stop_diag  # noqa: E402

_SRC = HERE / "line_sources.json"
triggers.start(line_state._get, lambda: json.loads(_SRC.read_text(encoding="utf-8")),
               lambda: line_state.board(str(_SRC), stop_diag.diagnose, str(cluster.ROOT / "stop_cases")), lambda: sys.executable)


@app.get("/api/triggers")
def triggers_get():
    return triggers.status()


@app.post("/api/triggers")
def triggers_set(request: Request, body: dict = Body(...)):
    who = request.client.host if request.client else ""
    act, items, err = body.get("action"), triggers.load(), ""
    one = next((x for x in items if x.get("id") == body.get("id")), None)
    if act == "add":
        item, err = triggers.check(body)
        if item and len(items) >= 30:
            err = "트리거는 30개까지입니다."
        elif item:
            items.append(item)
    elif act == "toggle" and one:
        one["on"] = not one.get("on")
    elif act == "delete" and one:
        items.remove(one)
    elif act == "test" and one:          # 조건과 상관없이 조치 그래프를 한 번 돌린다 (승인이 걸려 있으면 승인 대기까지)
        triggers.fire(one, "조건과 상관없이 지금 한 번", triggers.read_values(), test=True)
        import time
        time.sleep(1.2)
    elif act in ("approve", "reject"):
        err = triggers.decide(str(body.get("id")), act == "approve", who)
        if not err:
            import time
            time.sleep(1.2)
    elif act == "cause":
        err = triggers.set_cause(str(body.get("cause")), str(body.get("script") or ""))
    else:
        err = "모르는 동작이거나 없는 트리거입니다."
    if not err and act in ("add", "toggle", "delete"):
        triggers.save(items)
    return {**triggers.status(), "ok": not err, "error": err or triggers.status()["error"]}


# ---- 래더 동기화: PLC에 지금 들어 있는 래더를 읽어 스텝 도식을 다시 만든다 (읽기만 함)
import ladder_sync  # noqa: E402

try:                                    # 현황판이 동기화 파일을 찾도록 한 번 적어 둔다
    _s = json.loads(_SRC.read_text(encoding="utf-8"))
    if _s.get("ladder_sync") != str(ladder_sync.OUT):
        _s["ladder_sync"] = str(ladder_sync.OUT)
        _SRC.write_text(json.dumps(_s, ensure_ascii=False, indent=1), encoding="utf-8")
except (OSError, ValueError):
    pass


if any("auto" not in s for v in ladder_sync.load().values() if isinstance(v, dict) for s in (v.get("steps") or []) if isinstance(s, dict)):
    ladder_sync.refresh_names()        # 예전에 동기화해 둔 것에도 자동 이름을 붙인다


@app.get("/api/ladder")
def ladder_get():
    return ladder_sync.status()


@app.post("/api/ladder")
def ladder_do(body: dict = Body(default={})):
    if body.get("action") == "name":
        err = ladder_sync.rename(str(body.get("key")), body.get("step"), body.get("name"))
        line_state._cache["value"] = None
        return {"ok": not err, "error": err}
    out = ladder_sync.sync()
    line_state._cache["value"] = None       # 다음 현황판 읽기에 바로 반영
    return out


# ---- 업데이트: GitHub 에 새 버전이 있는지 보고, 이 PC 에서 누르면 받는다
import app_update  # noqa: E402

app_update._hooks["team"] = lambda: paths.full(CFG.get("team_rag", ""))


@app.get("/api/update")
def update_get(request: Request, force: int = 0):
    return {**app_update.check(force=bool(force)), "local": _local(request)}


@app.post("/api/update")
def update_do(request: Request, body: dict = Body(default={})):
    if not _local(request):
        return JSONResponse({"ok": False, "error": "업데이트 받기와 다시 켜기는 앱이 켜져 있는 PC 에서만 할 수 있습니다."}, status_code=403)
    act, out = body.get("action"), {"ok": True, "error": ""}
    if act == "apply":
        out = app_update.apply()
    elif act == "restart":
        err = app_update.restart()
        out = {"ok": not err, "error": err, "restarting": not err}
    return {**app_update.status(), **out, "local": True}


# ---- 값 하나 바로 쓰기 (시험용): 전용 포트가 설정된 역의 D·M 주소 하나를 쓰고, 되돌릴 수 있게 이전 값을 남긴다
import quick_write  # noqa: E402


def _quick_now(st, addr):
    import plc_write
    import value_src
    value_src._cache["v"] = None
    r = value_src.lookup([(st, addr)], line_state._get, json.loads((HERE / "line_sources.json").read_text(encoding="utf-8")), _ports(), plc_write.read)
    return {**r[(st, addr)], "role": addr_roles.ROLE.get(addr, "")}


def _quick_state(extra=None):
    ports = _ports()
    log = quick_write.rows(12)
    for x in log:
        x["role"] = addr_roles.ROLE.get(x["addr"], "")
    return {"ports": {k: bool(v["port"]) for k, v in ports.items()}, "log": log, **(extra or {})}


@app.get("/api/quick")
def quick_get(st: str = "", addr: str = ""):
    addr = addr.strip().upper()
    return _quick_state({"now": _quick_now(st, addr)} if st in PLC_HOST and __import__("plc_write").parse(addr) else None)


@app.post("/api/quick")
def quick_set(request: Request, body: dict = Body(...)):
    who = request.client.host if request.client else ""
    if body.get("sure") is not True:
        return _quick_state({"ok": False, "error": "확인이 필요합니다."})
    if body.get("action") == "undo":
        r = quick_write.undo(str(body.get("id")), _ports(), who)
    else:
        try:
            value = int(str(body.get("value")).strip())
        except ValueError:
            return _quick_state({"ok": False, "error": "값은 숫자로 적어 주세요."})
        r = quick_write.write(str(body.get("st")), str(body.get("addr") or ""), value, _ports(), who)
    line_state._cache["value"] = None
    return _quick_state({"ok": bool(r.get("ok")), "error": r.get("error", ""), "done": r if r.get("ok") else None})


def _reset_state(extra=None):
    try:
        s = _hmi("/api/scn")["status"]
    except Exception as e:  # noqa: BLE001
        return {"enabled": False, "error": f"통합 HMI에 닿지 않습니다: {type(e).__name__}"}
    mine = s.get("file") in RESET_FILES
    out = {"enabled": True, "state": s.get("state"), "mine": mine, "busy": s.get("state") in ("running", "confirm", "aborting"),
           "name": s.get("name"), "target": s.get("target"), "msg": s.get("msg"), "waiting": s.get("waiting"),
           "confirm": s.get("confirm") if s.get("state") == "confirm" else "",
           "log": [{"t": x.get("t"), "lv": x.get("lv"), "text": str(x.get("text"))[:240]} for x in (s.get("log") or [])[-14:]] if mine else []}
    if mine and DIRECT["log"]:
        out["log"] = (out["log"] + DIRECT["log"])[-20:]
    if DIRECT["state"] and not out["busy"]:
        out.update(busy=True, state="running", waiting="등록한 값을 PLC에 쓰는 중")
    out.update(extra or {})
    return out


@app.get("/api/reset")
def reset_state():
    return _reset_state()


@app.post("/api/reset")
def reset_do(body: dict = Body(...)):
    act = body.get("action")
    if act == "start":
        mode = "fake" if body.get("practice") else "live"
        if mode == "live" and body.get("sure") is not True:
            return _reset_state({"ok": False, "error": "실제 라인 초기화는 확인이 필요합니다."})
        if DIRECT["state"]:
            return _reset_state({"ok": False, "error": "앞선 초기화가 아직 끝나지 않았습니다."})
        every = [x for x in _values() if x["on"] and x["can"]]
        use, direct = [x for x in every if not x["direct"]], [x for x in every if x["direct"]]
        name = RESET_FILE
        if use or reset_base.changed():      # 등록한 값이 있거나 기본 순서를 고쳤으면 그것을 넣은 순서를 통합 HMI에 저장해 두고 그것을 돌린다
            r = _hmi("/api/scn/save", {"name": SET_FILE, "code": _scenario(use)})
            if not r.get("ok"):
                return _reset_state({"ok": False, "error": "등록한 값을 순서에 넣지 못했습니다: " + str(r.get("msg") or "")[:200]})
            name = SET_FILE
        r = _hmi("/api/scn/start", {"file": name, "mode": mode, "live": mode == "live"})
        DIRECT["log"] = []
        if r.get("ok") and direct:
            import threading
            DIRECT["state"] = "wait"
            threading.Thread(target=_direct_run, args=(direct, mode), daemon=True).start()
    elif act in ("confirm", "stop"):
        if not _reset_state().get("mine"):
            return _reset_state({"ok": False, "error": "초기화가 돌고 있지 않습니다."})
        r = _hmi("/api/scn/" + act, {})
    else:
        return _reset_state({"ok": False, "error": "모르는 동작"})
    return _reset_state({"ok": bool(r.get("ok")), "error": "" if r.get("ok") else str(r.get("msg") or "")[:300]})


if __name__ == "__main__":
    import uvicorn
    dev.prepare()
    print(f"K2 라인 도우미  http://{cluster.HOST}:{cluster.WEB_PORT}/#rag", flush=True)
    import socket
    socks = []
    for host in [cluster.HOST] + ([LAN_IP] if LAN_IP else []):     # 이 PC 안 주소와 공장 네트워크 주소, 딱 이 둘에만 연다
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind((host, cluster.WEB_PORT))
        socks.append(s)
    if LAN_IP:
        print(f"태블릿 접속 주소  http://{LAN_IP}:{cluster.WEB_PORT}/#rag", flush=True)
    uvicorn.Server(uvicorn.Config(app, proxy_headers=False, access_log=False)).run(sockets=socks)
