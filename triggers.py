# -*- coding: utf-8 -*-
"""트리거: 라인에서 읽은 값이 조건에 맞는 순간, 등록해 둔 Python 파일을 실행한다.

LangGraph 그래프 두 개로 돈다.
  지켜보기:  read(값 읽기) → match(조건 확인) → start(걸린 것마다 조치 그래프 시작).  맞은 조건이 없으면 match 에서 끝난다.
  조치:      diagnose(멈춤 진단) → choose(실행할 파일 고르기) → approve(사람 승인 대기, interrupt) → run(실행) ⟲ 실패하면 다시 시도 → record(기록)
조치 그래프는 승인을 기다리는 동안 상태를 저장해 두고(checkpointer) 멈췄다가, 사람이 승인·거절하면 그 자리에서 이어 간다.
이 모듈은 설비에 아무것도 쓰지 않는다. 값은 이미 떠 있는 웹 화면들에서 읽는다 (PLC 에 직접 붙지 않는다).
실행하는 파일은 이 앱 폴더의 trigger_scripts 안에 있는 .py 뿐이다.
"""
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

HERE = Path(__file__).resolve().parent
FILE, LOG, SCRIPTS = HERE / "triggers.json", HERE / "trigger_log.jsonl", HERE / "trigger_scripts"
MAP = HERE / "trigger_cause_map.json"
BY_CAUSE = "@cause"            # 실행할 파일 자리에 이것이 있으면: 멈춤 진단이 낸 원인에 연결해 둔 파일을 고른다
APPROVE_WAIT_S = 300           # 승인을 이만큼 기다리고, 넘으면 실행하지 않는다
CAUSES = {"MAIN_NO_GO": "MAIN의 GO(출발)가 안 옴", "MAIN_NO_SEND": "MAIN의 보내기 명령이 안 옴", "MAIN_NO_ACK": "MAIN의 완료 확인이 안 옴",
          "GO_ONLY_ST3": "GO가 ST3에만 감", "ST2_STOPPER_STUCK": "ST2 스토퍼가 안 내려감", "ST2_NO_LEAVE": "ST2에서 제품이 안 빠져나감", "ST2_HOLD": "ST2 보류·정지",
          "ST3_HOLD": "ST3 보류", "ST3_ESTOP": "ST3 비상정지", "ST3_INSPECT_TIMEOUT": "ST3 검사 시간 초과", "ST3_BIN_FULL": "ST3 배출 자리 가득",
          "ST3_STOPPER_DOWN": "ST3 스토퍼 내려가 있음", "ST3_STOPPER_LADDER": "ST3 스토퍼 래더 조건", "ST3_GATEWAY_ALIVE": "ST3 Gateway 응답 이상"}
_pending = {}                  # 승인 대기: run_id → 보여 줄 정보
_saver = MemorySaver()
OPS = {"==": "같아질 때", "!=": "달라질 때", ">=": "이상이 될 때", "<=": "이하가 될 때", "changes": "바뀔 때마다"}
PERIOD_S, TIMEOUT_S = 2.0, 60
_lock = threading.Lock()
_state = {"prev": None, "was": {}, "last": {}, "running": False, "at": "", "error": "", "rounds": 0}
_hooks = {"get": None, "sources": None, "board": None, "python": None}


def load():
    try:
        items = json.loads(FILE.read_text(encoding="utf-8"))
        return items if isinstance(items, list) else []
    except (OSError, ValueError):
        return []


def save(items):
    FILE.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")


def cause_map():
    try:
        d = json.loads(MAP.read_text(encoding="utf-8"))
        return {k: v for k, v in d.items() if k in CAUSES and v in scripts()} if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def set_cause(cause, script):
    """원인 하나에 실행할 파일을 연결한다 (빈 글이면 끊는다). → 오류 글"""
    if cause not in CAUSES:
        return "모르는 원인입니다."
    if script and script not in scripts():
        return "실행할 파일은 trigger_scripts 폴더 안의 .py 파일이어야 합니다."
    d = cause_map()
    d.pop(cause, None)
    if script:
        d[cause] = script
    MAP.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return ""


def scripts():
    return sorted(p.name for p in SCRIPTS.glob("*.py")) if SCRIPTS.is_dir() else []


def check(item):
    """등록 전에 모양을 본다. → (고친 항목, 오류 글)"""
    st, addr, op = str(item.get("st", "")).upper(), str(item.get("addr", "")).upper().strip(), str(item.get("op", "=="))
    name, script = str(item.get("name", "")).strip()[:40], str(item.get("script", ""))
    if st not in ("ST1", "ST2", "ST3", "LINE"):
        return None, "역은 ST1, ST2, ST3, 라인 전체 중 하나여야 합니다."
    if st == "LINE":
        addr = addr if addr in ("LEVEL", "MAIN", "CAUSE") else ""
        if not addr:
            return None, "라인 전체는 LEVEL(라인 상태), MAIN(MAIN 신호 상태), CAUSE(멈춤 원인) 중 하나를 고릅니다."
    elif not re.fullmatch(r"[DMXY][0-9A-F]{1,5}", addr):
        return None, "주소는 D200, M3000, X10, Y20 처럼 적습니다."
    if op not in OPS:
        return None, "조건을 고르세요."
    value = str(item.get("value", "")).strip()
    if op != "changes":
        if st != "LINE":
            if not re.fullmatch(r"-?\d{1,6}", value):
                return None, "값은 숫자로 적습니다."
            value = int(value)
        elif not value:
            return None, "값을 적으세요. 예: stop"
    if script != BY_CAUSE and script not in scripts():
        return None, "실행할 파일은 trigger_scripts 폴더 안의 .py 파일이어야 합니다."
    try:
        retry = max(0, min(3, int(item.get("retry", 0) or 0)))
    except (TypeError, ValueError):
        retry = 0
    try:
        cool = max(2, min(3600, int(item.get("cooldown_s", 10))))
    except (TypeError, ValueError):
        cool = 10
    return {"id": item.get("id") or f"t{int(time.time() * 1000)}", "name": name or f"{st} {addr}", "on": bool(item.get("on", False)), "st": st, "addr": addr,
            "op": op, "value": None if op == "changes" else value, "script": script, "cooldown_s": cool,
            "approve": item.get("approve") in (True, "on", "1", 1, "true"), "retry": retry}, ""


def read_values():
    """→ {"ST1": {...}, "ST2": {...}, "ST3": {...}, "LINE": {...}}  못 읽은 역은 빈 칸."""
    get, src = _hooks["get"], _hooks["sources"]()
    out = {"ST1": {}, "ST2": {}, "ST3": {}, "LINE": {}}
    d2 = get(src.get("st2_web") or [], "/api/st2/values", 3)[0]
    if isinstance(d2, dict) and d2.get("ok"):
        out["ST2"] = {k: int(v) for k, v in (d2.get("values") or {}).items() if re.fullmatch(r"[DMXY][0-9A-F]{1,5}", k) and isinstance(v, (int, bool))}
    if src.get("line_hmi"):
        d1 = get(src["line_hmi"], "/api/st1/plc", 3)[0]
        if isinstance(d1, dict) and d1.get("ok"):
            out["ST1"] = {k: int(v) for k, v in (d1.get("values") or {}).items() if isinstance(v, (int, bool))}
    d3 = get(src.get("st3_gateway") or [], "/api/state", 3)[0]
    if isinstance(d3, dict):
        m = d3.get("main") or {}
        out["ST3"] = {k: v for k, v in {"D300": m.get("step"), "D303": (m.get("hold_reason") or 0) if m.get("hold") else 0}.items() if isinstance(v, int)}
    return out


def holds(t, now, prev):
    """조건이 지금 맞는가 → (맞음, 이유 글). 값을 못 읽었으면 (None, "")."""
    cur = (now.get(t["st"]) or {}).get(t["addr"])
    if cur is None:
        return None, ""
    if t["op"] == "changes":
        old = (prev or {}).get(t["st"], {}).get(t["addr"])
        return (old is not None and old != cur), f"{t['st']} {t['addr']} {old} → {cur}"
    want = t["value"]
    ok = {"==": cur == want, "!=": cur != want, ">=": isinstance(cur, int) and isinstance(want, int) and cur >= want,
          "<=": isinstance(cur, int) and isinstance(want, int) and cur <= want}[t["op"]]
    return ok, f"{t['st']} {t['addr']} {t['op']} {want}, 지금 {cur}"


class Round(TypedDict, total=False):
    values: dict
    fired: list
    results: list


def _read(state: Round) -> dict:
    values = read_values()
    if any(t.get("on") and t["st"] == "LINE" for t in load()) and _hooks["board"]:
        b = _hooks["board"]() or {}
        values["LINE"] = {"LEVEL": b.get("level"), "CAUSE": b.get("cause"), "MAIN": (b.get("main") or {}).get("level")}
    return {"values": values}


def _match(state: Round) -> dict:
    now, fired, clock = state["values"], [], time.monotonic()
    for t in load():
        if not t.get("on"):
            _state["was"].pop(t["id"], None)
            continue
        ok, why = holds(t, now, _state["prev"])
        if ok is None:
            continue
        rising = ok and (t["op"] == "changes" or _state["was"].get(t["id"]) is False)     # 조건이 "안 맞음 → 맞음"으로 바뀌는 순간만
        _state["was"][t["id"]] = ok
        if rising and clock - _state["last"].get(t["id"], -1e9) >= t.get("cooldown_s", 10):
            _state["last"][t["id"]] = clock
            fired.append({"trigger": t, "why": why})
    _state["prev"] = now
    return {"fired": fired}


def run_script(t, why, values, test=False, script=None, diag=None, attempt=1):
    script = script or t["script"]
    path = (SCRIPTS / script).resolve()
    row = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "name": t["name"], "why": ("시험 실행 · " if test else "") + why, "script": script, "ok": False, "out": "", "ms": 0}
    if path.parent != SCRIPTS.resolve() or path.suffix != ".py" or not path.is_file():
        row["out"] = "실행할 파일이 trigger_scripts 폴더에 없습니다."
        return row
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
           "K2_TRIGGER": json.dumps({"name": t["name"], "why": row["why"], "at": row["at"], "test": test, "attempt": attempt, "diagnosis": diag or {}, "values": values}, ensure_ascii=False)}
    t0 = time.monotonic()
    try:
        r = subprocess.run([_hooks["python"](), "-B", str(path)], cwd=str(SCRIPTS), env=env, capture_output=True, timeout=TIMEOUT_S,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        row["ok"] = r.returncode == 0
        row["out"] = ((r.stdout or b"").decode("utf-8", "replace") + (r.stderr or b"").decode("utf-8", "replace")).strip()[-600:]
    except subprocess.TimeoutExpired:
        row["out"] = f"{TIMEOUT_S}초 안에 끝나지 않아 멈췄습니다."
    except OSError as e:
        row["out"] = f"실행하지 못했습니다: {type(e).__name__}"
    row["ms"] = int((time.monotonic() - t0) * 1000)
    return row


# ---- 조치 그래프: 걸린 트리거 하나를 끝까지 처리한다
class Action(TypedDict, total=False):
    run_id: str
    trigger: dict
    why: str
    values: dict
    test: bool
    diag: dict
    script: str
    skip: str          # 실행하지 않는 까닭
    approved: bool
    by: str            # 누가 승인·거절했는가
    tries: int
    result: dict
    path: list         # 지나온 단계 (기록에 남긴다)


def _diagnose(s: Action) -> dict:
    b = (_hooks["board"]() if _hooks["board"] else None) or {}
    m = b.get("main") or {}
    diag = {"level": b.get("level"), "cause": b.get("cause"), "cause_name": CAUSES.get(b.get("cause"), ""), "title": b.get("title"), "main": m.get("level"), "main_title": m.get("title")}
    return {"diag": diag, "path": ["진단"], "tries": 0}


def _choose(s: Action) -> dict:
    t, cause = s["trigger"], (s.get("diag") or {}).get("cause")
    if t["script"] != BY_CAUSE:
        return {"script": t["script"], "path": s["path"] + ["파일 정함"]}
    script = cause_map().get(cause)
    if not script:
        return {"skip": f"지금 원인({CAUSES.get(cause) or ('멈춤 아님' if cause in (None, 'NOT_WAITING') else cause)})에 연결된 파일이 없어 실행하지 않음", "path": s["path"] + ["맞는 조치 없음"]}
    return {"script": script, "path": s["path"] + [f"원인에 맞는 파일 고름: {CAUSES.get(cause, cause)}"]}


def _approve(s: Action) -> dict:
    if not s["trigger"].get("approve"):
        return {"approved": True, "by": "", "path": s["path"]}
    ans = interrupt({"run_id": s["run_id"], "script": s["script"]})      # 여기서 멈추고 사람의 답을 기다린다. 답이 오면 이 줄부터 이어 간다
    ok = bool(isinstance(ans, dict) and ans.get("ok"))
    by = str((ans or {}).get("by", "")) if isinstance(ans, dict) else ""
    return {"approved": ok, "by": by, "skip": "" if ok else f"승인되지 않아 실행하지 않음 ({by or '거절'})", "path": s["path"] + [f"{'승인' if ok else '거절'} ({by})" if by else ("승인" if ok else "거절")]}


def _act(s: Action) -> dict:
    n = s.get("tries", 0) + 1
    if n > 1:
        time.sleep(2)
    r = run_script(s["trigger"], s["why"], s["values"], bool(s.get("test")), s["script"], s.get("diag"), n)
    return {"result": r, "tries": n, "path": s["path"] + [("실행" if n == 1 else f"다시 시도 {n - 1}") + (" 성공" if r["ok"] else " 실패")]}


def _record(s: Action) -> dict:
    t, r = s["trigger"], s.get("result")
    row = dict(r) if r else {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "name": t["name"], "why": ("시험 실행 · " if s.get("test") else "") + s["why"], "script": s.get("script") or "", "ok": False, "out": "", "ms": 0}
    row.update(skipped=s.get("skip", "") if not r else "", tries=s.get("tries", 0), by=s.get("by", ""), cause=(s.get("diag") or {}).get("cause") or "", path=" → ".join(s.get("path") or []))
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {}


def build_action():
    g = StateGraph(Action)
    for name, fn in (("diagnose", _diagnose), ("choose", _choose), ("approve", _approve), ("run", _act), ("record", _record)):
        g.add_node(name, fn)
    g.add_edge(START, "diagnose")
    g.add_edge("diagnose", "choose")
    g.add_conditional_edges("choose", lambda s: "record" if s.get("skip") else "approve", {"record": "record", "approve": "approve"})
    g.add_conditional_edges("approve", lambda s: "run" if s.get("approved") else "record", {"run": "run", "record": "record"})
    g.add_conditional_edges("run", lambda s: "record" if s["result"]["ok"] or s["tries"] > s["trigger"].get("retry", 0) else "run", {"run": "run", "record": "record"})
    g.add_edge("record", END)
    return g.compile(checkpointer=_saver)


ACTION = build_action()


def _go(run_id, payload):
    """조치 그래프를 돌린다. 승인 대기에서 멈추면 대기 목록에 올린다."""
    cfg = {"configurable": {"thread_id": run_id}}
    try:
        ACTION.invoke(payload, cfg)
        st = ACTION.get_state(cfg)
        if st.next:                                   # approve 에서 멈춤
            v = st.values
            _pending[run_id] = {"id": run_id, "name": v["trigger"]["name"], "why": ("시험 실행 · " if v.get("test") else "") + v["why"], "script": v.get("script"),
                                "cause": (v.get("diag") or {}).get("cause_name") or "", "title": (v.get("diag") or {}).get("title") or "",
                                "at": time.strftime("%H:%M:%S"), "until": time.time() + APPROVE_WAIT_S, "wait_s": APPROVE_WAIT_S}
        else:
            _pending.pop(run_id, None)
    except Exception as e:      # 조치 하나가 실패해도 지켜보기는 계속한다
        _pending.pop(run_id, None)
        _state["error"] = f"조치 실패: {type(e).__name__}: {e}"[:160]


def fire(t, why, values, test=False, wait=False):
    """트리거 하나의 조치를 시작한다 (따로 도는 실). → run_id"""
    run_id = "r%d_%s" % (int(time.time() * 1000), t["id"])
    th = threading.Thread(target=_go, args=(run_id, {"run_id": run_id, "trigger": t, "why": why, "values": values, "test": test}), daemon=True)
    th.start()
    if wait:
        th.join(TIMEOUT_S * 4 + 10)
    return run_id


def decide(run_id, ok, by=""):
    """승인 대기 중인 조치를 승인(ok)하거나 거절한다. → 오류 글"""
    if _pending.pop(run_id, None) is None:
        return "이미 처리됐거나 시간이 지난 요청입니다."
    threading.Thread(target=_go, args=(run_id, Command(resume={"ok": bool(ok), "by": by})), daemon=True).start()
    return ""


def _expire():
    for run_id, p in list(_pending.items()):
        if time.time() > p["until"]:
            decide(run_id, False, "시간 초과")


def _start(state: Round) -> dict:
    return {"results": [fire(f["trigger"], f["why"], state["values"]) for f in state["fired"]]}


def build():
    g = StateGraph(Round)
    for name, fn in (("read", _read), ("match", _match), ("start", _start)):
        g.add_node(name, fn)
    g.add_edge(START, "read")
    g.add_edge("read", "match")
    g.add_conditional_edges("match", lambda s: "start" if s.get("fired") else END, {"start": "start", END: END})
    g.add_edge("start", END)
    return g.compile()


GRAPH = build()


def recent(n=20):
    try:
        lines = LOG.read_text(encoding="utf-8").splitlines()[-n:]
    except OSError:
        return []
    out = []
    for x in reversed(lines):
        try:
            out.append(json.loads(x))
        except ValueError:
            pass
    return out


def _loop():
    while True:
        try:
            _expire()
            if any(t.get("on") for t in load()):
                with _lock:
                    GRAPH.invoke({})
                _state.update(running=True, at=time.strftime("%H:%M:%S"), error="", rounds=_state["rounds"] + 1)
            else:
                _state.update(running=False, prev=None)
                _state["was"].clear()
        except Exception as e:      # 한 바퀴가 실패해도 지켜보기는 계속한다
            _state["error"] = f"{type(e).__name__}: {e}"[:160]
        time.sleep(PERIOD_S)


def start(get, sources, board, python):
    _hooks.update(get=get, sources=sources, board=board, python=python)
    threading.Thread(target=_loop, daemon=True, name="k2-triggers").start()


def status():
    return {"items": load(), "scripts": scripts(), "ops": OPS, "log": recent(), "watching": _state["running"], "at": _state["at"], "error": _state["error"],
            "folder": str(SCRIPTS), "period_s": PERIOD_S, "steps": ["값 읽기", "조건 확인", "멈춤 진단", "실행할 파일 고르기", "사람 승인", "실행 (실패하면 다시 시도)", "기록"],
            "pending": sorted(({**p, "left_s": max(0, int(p["until"] - time.time()))} for p in _pending.values()), key=lambda p: p["at"]),
            "causes": [{"cause": c, "name": n, "script": cause_map().get(c, "")} for c, n in CAUSES.items()], "by_cause": BY_CAUSE, "approve_wait_s": APPROVE_WAIT_S}
