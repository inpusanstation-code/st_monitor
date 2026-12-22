# -*- coding: utf-8 -*-
"""값 하나 바로 쓰기 (시험용): 주소 하나에 값을 쓰고, 쓰기 전 값을 적어 두어 되돌릴 수 있게 한다.

PLC 전용 포트가 설정된 역의 D·M 주소만 쓴다. 쓸 때만 붙고 바로 끊는다. 모든 쓰기는 quick_write.jsonl 에 남는다.
"""
import json
import threading
import time
import uuid
from pathlib import Path

import plc_write

LOG = Path(__file__).resolve().parent / "quick_write.jsonl"
_lock = threading.Lock()


def rows(n=30):
    try:
        lines = LOG.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for x in lines:
        try:
            out.append(json.loads(x))
        except ValueError:
            pass
    undone = {r.get("undo_of") for r in out if r.get("undo_of") and r.get("ok")}
    for r in out:
        r["can_undo"] = bool(r.get("ok") and not r.get("undo_of") and r["id"] not in undone and r.get("old") is not None)
    return out[::-1][:n]


def _add(row):
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def write(st, addr, value, ports, who="", undo_of=""):
    """→ 기록 한 줄 (ok, old, new, error...)"""
    addr = str(addr).strip().upper()
    row = {"id": uuid.uuid4().hex[:8], "at": time.strftime("%Y-%m-%d %H:%M:%S"), "st": st, "addr": addr, "value": value, "who": who, "undo_of": undo_of,
           "ok": False, "old": None, "new": None, "error": "", "note": ""}
    p = ports.get(st) or {}
    why = plc_write.check(addr, value) if st in ports else "모르는 역입니다"
    if why:
        row["error"] = why
        return row                      # 모양이 틀린 요청은 기록에 남기지 않는다
    if not p.get("port"):
        row["error"] = "이 역의 PLC 전용 포트가 아직 설정되지 않았습니다. [초기화 때 적용할 값]의 [PLC 전용 포트]에서 먼저 설정하세요."
        return row
    with _lock:
        try:
            old, new = plc_write.write(p["host"], p["port"], addr, value)
            want = value & 0xFFFF
            row.update(old=old, new=new, ok=True, note="" if new == want else "쓴 값과 다시 읽은 값이 다릅니다. 래더가 이 주소를 계속 다시 쓰는 것으로 보입니다.")
        except Exception as e:  # noqa: BLE001
            row["error"] = f"쓰지 못했습니다: {e}"[:200]
        return _add(row)


def undo(row_id, ports, who=""):
    r = next((x for x in rows(500) if x["id"] == row_id), None)
    if not r or not r.get("can_undo"):
        return {"ok": False, "error": "되돌릴 수 없는 기록입니다."}
    return write(r["st"], r["addr"], r["old"], ports, who, undo_of=row_id)
