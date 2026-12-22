# -*- coding: utf-8 -*-
"""초기화 뒤에도 남아 있는 찌꺼기 값 찾기 (읽기만 한다).

읽는 곳: ST2 웹 HMI의 값 목록, 통합 HMI가 읽는 ST1(PLC10) 값. PLC에 직접 붙지 않는다.
찾는 법: ① 1초 간격으로 두 번 읽어 스스로 변하는 값(타이머·하트비트)은 뺀다.
        ② "깨끗한 상태 기준"이 저장돼 있으면 그것과 다른 값, 없으면 대기 때 0이어야 한다고 아는 값 중 0이 아닌 것.
"""
import json
import re
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE, IGNORE = HERE / "reset_baseline.json", HERE / "reset_ignore.json"
# 기준이 없을 때 쓰는 목록: 대기 상태에서 0이어야 한다고 확인된 값
ZERO = {"ST2": ["D206", "D7022", "D7029", "D1029", "M3003"], "ST1": ["D7205"]}
# 써도 소용없는 값: 래더가 스스로 관리해서 기본 순서의 버튼(리셋·처음으로)으로만 지워진다
LADDER = {"ST2": {"D200": "M3104(ST2 리셋) 뒤 M3105(ST2 처음으로)", "M3000": "제어권 버튼"},
          "ST1": {"D7203": "M682(ST1 리셋)", "D7204": "M681(ST1 정지) 뒤 M682(ST1 리셋)", "M720": "M694(ST1 수동 전환)"}}


def _load(p, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def read(get, src):
    """→ {"ST1": {주소: 값}, "ST2": {...}}, 못 읽은 역 목록"""
    out, missing = {}, []
    d2 = get(src.get("st2_web") or [], "/api/st2/values", 4)[0]
    d1 = get(src.get("line_hmi") or [], "/api/st1/plc", 4)[0]
    for st, d in (("ST1", d1), ("ST2", d2)):
        vals = (d or {}).get("values") if isinstance(d, dict) else None
        if not vals or (st == "ST1" and not d.get("ok")):
            missing.append(st)
            continue
        out[st] = {k: int(v) for k, v in vals.items() if re.fullmatch(r"[DM]\d{1,5}", k) and isinstance(v, (int, bool))}
    return out, missing


def baseline_info():
    b = _load(BASE, {})
    return {"time": b.get("time", ""), "count": sum(len(v) for v in (b.get("values") or {}).values())}


def save_baseline(get, src):
    a, missing = read(get, src)
    time.sleep(1.2)
    b, _ = read(get, src)
    keep = {st: {k: v for k, v in vals.items() if b.get(st, {}).get(k) == v} for st, vals in a.items()}     # 스스로 변하는 값은 기준에서 뺀다
    BASE.write_text(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M"), "values": keep}, ensure_ascii=False), encoding="utf-8")
    return missing


def ignore(st, addr, on=True):
    cur = set(map(tuple, _load(IGNORE, [])))
    (cur.add if on else cur.discard)((st, addr))
    IGNORE.write_text(json.dumps(sorted(cur), ensure_ascii=False), encoding="utf-8")


def clear_ignore():
    IGNORE.unlink(missing_ok=True)


def scan(get, src, role, how, registered):
    """role(주소)→역할 글, how(역,주소,값)→(쓸 수 있나, 설명), registered = {(역,주소)}"""
    a, missing = read(get, src)
    time.sleep(1.2)
    b, _ = read(get, src)
    base = _load(BASE, {}).get("values") or {}
    skip = set(map(tuple, _load(IGNORE, [])))
    found = []
    for st, vals in a.items():
        ref = base.get(st)
        keys = [k for k in vals if k in ref] if ref else ZERO.get(st, []) + list(LADDER.get(st, {}))
        for k in keys:
            now = vals.get(k)
            if now is None or b.get(st, {}).get(k) != now:        # 스스로 변하는 값
                continue
            want = ref[k] if ref else (1010 if k == "D7203" else 0)
            if now == want or (st, k) in skip:
                continue
            item = {"st": st, "addr": k, "now": now, "want": want, "role": role(k), "registered": (st, k) in registered}
            if k in LADDER.get(st, {}):
                item.update(kind="ladder", how="래더가 관리하는 값이라 직접 써도 소용없습니다. 지우는 길: " + LADDER[st][k] + ". 초기화 뒤에도 남아 있으면 기본 순서가 끝까지 안 된 것입니다.")
            elif st == "ST2" and re.fullmatch(r"D70[01]\d", k):
                item.update(kind="main", how="MAIN이 ST2에 써 주는 값으로 보입니다. 여기서 지워도 MAIN이 다시 쓸 수 있어 MAIN에서 지워야 합니다.")
            else:
                ok, text = how(st, k, want)
                item.update(kind="add" if ok else "noway", how=text)
            found.append(item)
    order = {"add": 0, "noway": 1, "main": 2, "ladder": 3}
    found.sort(key=lambda x: (order[x["kind"]], x["st"], x["addr"]))
    return {"items": found[:60], "missing": missing, "baseline": baseline_info(), "ignored": len(skip),
            "checked": sum(len(v) for v in a.values()), "at": time.strftime("%H:%M:%S")}
