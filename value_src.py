# -*- coding: utf-8 -*-
"""주소의 지금 값을 읽을 수 있는 곳에서 알아서 읽고, 어디서 읽었는지 같이 돌려준다. 읽기만 한다.

순서: ① 그 역의 PLC 전용 포트가 설정돼 있으면 PLC 에서 직접  ② 없거나 실패하면 이미 떠 있는 화면들
(ST1 = 통합 HMI → ST1 모니터, ST2 = ST2 웹 HMI, ST3 = ST3 Gateway).
"""
import time

ST3_NAME = {"비상정지": lambda d: (d.get("estop") or {}).get("on") if isinstance(d.get("estop"), dict) else d.get("estop"),
            "제품표시": lambda d: (d.get("main") or {}).get("product_present"),
            "D300": lambda d: (d.get("main") or {}).get("step"),
            "보류": lambda d: (d.get("main") or {}).get("hold"), "준비": lambda d: (d.get("main") or {}).get("ready")}
ST1_MON = {"D7203": "step", "D7204": "status", "D7205": "reason", "D7206": "step_time"}
_cache = {"t": 0.0, "v": None}


def _num(v):
    return int(v) if isinstance(v, (bool, int)) else None


def snapshot(get, src):
    """떠 있는 화면들에서 한 번에 읽는다 (2초 동안 다시 쓰기)."""
    if _cache["v"] and time.monotonic() - _cache["t"] < 2:
        return _cache["v"]
    out = {}
    d, base, _ = get(src.get("st2_web") or [], "/api/st2/values", 3)
    if isinstance(d, dict) and d.get("ok"):
        out["ST2"] = ({k: v for k, v in (d.get("values") or {}).items()}, "ST2 웹 HMI " + base.replace("http://", ""))
    d, base, _ = get(src.get("line_hmi") or [], "/api/st1/plc", 3) if src.get("line_hmi") else (None, "", "")
    if isinstance(d, dict) and d.get("ok"):
        out["ST1"] = ({k: v for k, v in (d.get("values") or {}).items()}, "통합 HMI " + base.replace("http://", ""))
    d, base, _ = get(src.get("st1_monitor") or [], "/state", 2) if src.get("st1_monitor") else (None, "", "")
    if isinstance(d, dict) and isinstance(d.get("st"), dict):
        vals = {a: d["st"].get(k) for a, k in ST1_MON.items()}
        vals.update({str(r[0]): r[2] for r in (d.get("plc") or []) if isinstance(r, list) and len(r) > 2})      # 모니터가 보여 주는 D 값
        vals.update(d.get("bits") or {})                                                                        # X·Y·B·M 비트
        out["ST1_MON"] = (vals, "ST1 모니터 " + base.replace("http://", ""))
    d, base, _ = get(src.get("st3_gateway") or [], "/api/state", 3)
    if isinstance(d, dict):
        out["ST3"] = ({k: f(d) for k, f in ST3_NAME.items()}, "ST3 Gateway " + base.replace("http://", ""))
    _cache.update(t=time.monotonic(), v=out)
    return out


def lookup(pairs, get, src, ports, plc_read=None):
    """pairs [(역, 주소)] → {(역, 주소): {"value": 값 또는 None, "source": 읽은 곳, "note": 못 읽은 까닭}}"""
    snap, out, dead = snapshot(get, src), {}, set()
    for st, addr in pairs:
        key = addr.replace(" ", "")
        res = {"value": None, "source": "", "note": ""}
        port = (ports.get(st) or {}).get("port")
        if port and plc_read and st not in dead and key[:1] in "DM" and key[1:].isdigit():
            try:
                res.update(value=plc_read(ports[st]["host"], port, key), source="PLC 직접 (전용 포트 %d)" % port)
            except Exception as e:      # 포트가 안 열렸으면 아래 화면들에서 읽는다
                dead.add(st)
                res["note"] = "전용 포트 %d 응답 없음" % port
        if res["value"] is None:
            for name in ((st, "ST1_MON") if st == "ST1" else (st,)):
                vals, where = snap.get(name, ({}, ""))
                v = _num(vals.get(key))
                if v is not None:
                    res.update(value=v, source=where)
                    break
        if res["value"] is None and not res["source"]:
            res["note"] = (res["note"] + " · " if res["note"] else "") + ("이 주소는 지금 읽을 곳이 없습니다" if st in snap or (st == "ST1" and "ST1_MON" in snap) else "이 역의 화면에 닿지 않습니다")
        out[(st, addr)] = res
    return out
