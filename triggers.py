# -*- coding: utf-8 -*-
"""트리거: 라인에서 읽은 값이 조건에 맞는 순간, 등록해 둔 Python 파일을 실행한다.

LangGraph 로 한 바퀴를 묶는다:  read(값 읽기) → match(조건 확인) → run(실행) → record(기록).  맞은 조건이 없으면 match 에서 끝난다.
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

from langgraph.graph import END, START, StateGraph

HERE = Path(__file__).resolve().parent
FILE, LOG, SCRIPTS = HERE / "triggers.json", HERE / "trigger_log.jsonl", HERE / "trigger_scripts"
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
    if script not in scripts():
        return None, "실행할 파일은 trigger_scripts 폴더 안의 .py 파일이어야 합니다."
    try:
        cool = max(2, min(3600, int(item.get("cooldown_s", 10))))
    except (TypeError, ValueError):
        cool = 10
    return {"id": item.get("id") or f"t{int(time.time() * 1000)}", "name": name or f"{st} {addr}", "on": bool(item.get("on", False)), "st": st, "addr": addr,
            "op": op, "value": None if op == "changes" else value, "script": script, "cooldown_s": cool}, ""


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


def run_script(t, why, values, test=False):
    path = (SCRIPTS / t["script"]).resolve()
    row = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "name": t["name"], "why": ("시험 실행 · " if test else "") + why, "script": t["script"], "ok": False, "out": "", "ms": 0}
    if path.parent != SCRIPTS.resolve() or path.suffix != ".py" or not path.is_file():
        row["out"] = "실행할 파일이 trigger_scripts 폴더에 없습니다."
        return row
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
           "K2_TRIGGER": json.dumps({"name": t["name"], "why": row["why"], "at": row["at"], "test": test, "values": values}, ensure_ascii=False)}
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


def _run(state: Round) -> dict:
    return {"results": [run_script(f["trigger"], f["why"], state["values"]) for f in state["fired"]]}


def _record(state: Round) -> dict:
    with LOG.open("a", encoding="utf-8") as f:
        for row in state.get("results") or []:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {}


def build():
    g = StateGraph(Round)
    for name, fn in (("read", _read), ("match", _match), ("run", _run), ("record", _record)):
        g.add_node(name, fn)
    g.add_edge(START, "read")
    g.add_edge("read", "match")
    g.add_conditional_edges("match", lambda s: "run" if s.get("fired") else END, {"run": "run", END: END})
    g.add_edge("run", "record")
    g.add_edge("record", END)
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
            "folder": str(SCRIPTS), "period_s": PERIOD_S, "steps": ["값 읽기", "조건 확인", "실행", "기록"]}
