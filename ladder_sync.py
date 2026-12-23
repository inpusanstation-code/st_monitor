# -*- coding: utf-8 -*-
"""래더 동기화: PLC에 지금 들어 있는 래더를 읽어 스텝 구조(스텝 번호, 넘어가는 조건, 다음 스텝, 켜는 출력)를 뽑는다.

읽기만 한다. PLC30·PLC40 은 PLC 의 FTP 서버에서 프로그램 파일을 받기만 하고(받기용 명령만 보냄), 해독은 래더 뷰어의 해독기를 빌려 쓴다.
받은 파일은 이 앱 폴더 ladder_read\\<PLC>\\<시각> 에 두고, 뽑은 구조는 ladder_sync.json 에 적는다. 현황판은 이 파일이 있으면 그것으로 도식을 그린다.
"""
import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT, READ = HERE / "ladder_sync.json", HERE / "ladder_read"
VIEWER = Path(r"D:\HSJ\Project\indy_studio\ladder_viewer")
VIEWER_PY = Path(r"D:\HSJ\Project\ST2_래더뷰어\.venv\Scripts\python.exe")
STATIONS = {"st2": {"plc": "PLC30", "addr": "D200", "prefix": "ST2_"}, "st3": {"plc": "PLC40", "addr": "D300", "prefix": "ST3_"}}
CONTACT = re.compile(r"^(LD|AND|OR|ANI|ORI|LDI|ANB|ORB|LDP|LDF|ANDP|ANDF|ORP|ORF|MPS|MRD|MPP|INV|MEP|MEF)([=<>]*)$")
_lock = threading.Lock()
_busy = {"on": False, "msg": ""}


def rungs(text):
    """IL 글 → 회로 묶음 [(접점들, 출력들)]. 출력 다음에 LD 가 오면 새 회로."""
    out, cons, outs = [], [], []
    for line in text.splitlines():
        p = line.split(";")[0].split()
        if not p:
            continue
        m = CONTACT.match(p[0])
        if m and (p[0].startswith("LD") and outs):
            out.append((cons, outs))
            cons, outs = [], []
        if p[0].startswith("??"):      # 해독하지 못한 명령: 회로를 끊지 않고 건너뛴다
            continue
        elif m:
            cons.append(p)
        else:
            outs.append(p)
    if cons or outs:
        out.append((cons, outs))
    return out


def _say(p):
    """접점 하나를 읽기 쉬운 글로."""
    op, args = p[0], p[1:]
    m = CONTACT.match(op)
    base, cmp_ = m.group(1), m.group(2)
    if base in ("ANB", "ORB", "MPS", "MRD", "MPP", "INV", "MEP", "MEF") or not args:
        return ""
    join = "또는 " if base.startswith("OR") else ""
    if cmp_:
        v = args[1][1:] if len(args) > 1 and args[1][:1] == "K" else (args[1] if len(args) > 1 else "")
        return f"{join}{args[0]} {cmp_.replace('<>', '≠')} {v}"
    tail = " OFF" if base.endswith("I") else " 켜지는 순간" if base.endswith("P") else " 꺼지는 순간" if base.endswith("F") else ""
    return f"{join}{args[0]}{tail}"


def steps_of(text, addr):
    """→ {스텝: {"next": [{"to", "cond"}], "outs": [..]}}"""
    found, all_rungs, relay = {}, rungs(text), {}
    at = lambda cons: [int(p[2][1:]) for p in cons if CONTACT.match(p[0]).group(2) == "=" and len(p) > 2 and p[1] == addr and re.fullmatch(r"K\d+", p[2])]
    for cons, outs in all_rungs:            # 스텝 조건으로 켜지는 보조 릴레이: 그 릴레이로 넘어가는 회로는 그 스텝에서 넘어가는 것으로 본다
        for p in outs:
            if p[0] == "OUT" and len(p) > 1 and re.fullmatch(r"M\d+", p[1]) and at(cons):
                relay.setdefault(p[1], []).extend(at(cons))
    for cons, outs in all_rungs:
        here = at(cons)
        if not here and any(p[0] in ("MOV", "MOVP") and len(p) > 2 and p[2] == addr for p in outs):
            here = sorted({n for p in cons if len(p) > 1 and not CONTACT.match(p[0]).group(1).endswith("I") for n in relay.get(p[1], [])})
            via = True
        else:
            via = False
        if not here:
            continue
        cond = " · ".join(x for x in (_say(p) for p in cons if not (len(p) > 1 and p[1] == addr)) if x)
        if via:
            cond += " (보조 릴레이를 거친 연결, 추정)"
        to = [int(p[1][1:]) for p in outs if p[0] in ("MOV", "MOVP") and len(p) > 2 and p[2] == addr and re.fullmatch(r"K\d+", p[1])]
        coil = [f"{p[1]} {'켬' if p[0] in ('SET', 'OUT') else '끔'}" for p in outs if p[0] in ("SET", "RST", "OUT") and len(p) > 1 and re.fullmatch(r"Y[0-9A-F]+", p[1])]
        for n in here:
            s = found.setdefault(n, {"next": [], "outs": []})
            for t in to:
                if t != n and {"to": t, "cond": cond} not in s["next"]:
                    s["next"].append({"to": t, "cond": cond})
            for c in coil:
                if c not in s["outs"]:
                    s["outs"].append(c)
    for s in list(found.values()):                       # 가는 곳으로만 나오는 스텝도 넣는다
        for nx in s["next"]:
            found.setdefault(nx["to"], {"next": [], "outs": []})
    return found


def from_folder(folder, key):
    st, found, used = STATIONS[key], {}, []
    for f in sorted(Path(folder).glob(st["prefix"] + "*.txt")):
        for n, s in steps_of(f.read_text(encoding="utf-8"), st["addr"]).items():
            d = found.setdefault(n, {"next": [], "outs": []})
            d["next"] += [x for x in s["next"] if x not in d["next"]]
            d["outs"] += [x for x in s["outs"] if x not in d["outs"]]
        used.append(f.stem)
    return found, used


def read_plc(plc):
    """뷰어의 읽기 전용 FTP 리더로 PLC 프로그램을 받아 해독한다. → (폴더, 읽은 시각, 문제 글)"""
    code = ("import sys,json;sys.stdout.reconfigure(encoding='utf-8');import plc_program as P;from pathlib import Path;"
            "r=P.read_plc_ftp(sys.argv[1],out_root=Path(sys.argv[2]));print('K2SYNC'+json.dumps({k:r.get(k) for k in ('folder','at','problems','source')},ensure_ascii=False))")
    r = subprocess.run([str(VIEWER_PY), "-c", code, plc, str(READ / plc)], cwd=str(VIEWER), capture_output=True, timeout=90,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    text = (r.stdout or b"").decode("utf-8", "replace")
    m = re.search(r"K2SYNC(\{.*\})", text)
    if not m:
        err = ((r.stderr or b"").decode("utf-8", "replace").strip().splitlines() or ["알 수 없는 오류"])[-1]
        raise RuntimeError(err[:200])
    return json.loads(m.group(1))


DEV = {0x90: ("M", 10), 0x9C: ("X", 16), 0x9D: ("Y", 16), 0xA8: ("D", 10), 0xC2: ("T", 10), 0xC5: ("C", 10), 0x92: ("L", 10), 0x93: ("F", 10), 0xA0: ("B", 16), 0xB4: ("W", 16)}
TOKEN = re.compile(r"\b([MXYDTCLFBW])([0-9A-F]+)\b")


def comments(folder):
    """PLC 에서 받은 COMMENT.QCD(디바이스 주석)를 읽는다. → {"M3152": "JOB 완료", ...}. 못 읽으면 빈 dict."""
    try:
        b = (Path(folder) / "COMMENT.QCD").read_bytes()
        n = int.from_bytes(b[72:74], "little")
        out = {}
        for i in range(n):
            e = b[74 + i * 10: 84 + i * 10]
            code, start, cnt, idx = int.from_bytes(e[0:2], "little"), int.from_bytes(e[2:6], "little"), int.from_bytes(e[6:8], "little"), int.from_bytes(e[8:10], "little")
            if code not in DEV:
                continue
            letter, base = DEV[code]
            for k in range(cnt):
                raw = b[84 + n * 10 - 2 + (idx + k) * 40: 84 + n * 10 - 2 + (idx + k + 1) * 40]
                text = " ".join(raw.decode("cp949", "replace").split())
                if len(raw) == 40 and text and "\ufffd" not in text:
                    out[letter + (format(start + k, "X") if base == 16 else str(start + k))] = text
        return out
    except Exception:
        return {}


def auto_name(s, cm, common=()):
    """래더 조건과 PLC 주석으로 스텝 이름을 만든다. 켜지기를 기다리는 조건 → 꺼지기를 기다리는 조건 → 켜는 출력 → 다음 스텝 순으로 찾는다.
    common: 거의 모든 스텝에 붙는 주소(보류 같은 공통 조건). 이름에 쓰지 않는다."""
    nexts = sorted(s.get("next") or [], key=lambda x: (x.get("to") in (90, 91, 97, 98, 99), "추정" in str(x.get("cond", ""))))
    parts = [(part, TOKEN.search(part)) for x in nexts for part in str(x.get("cond", "")).split(" · ")]
    parts = [(part, m) for part, m in parts if m and cm.get(m.group(0)) and m.group(0) not in common]
    for part, m in parts:
        if " OFF" not in part and "≠" not in part:
            c = cm[m.group(0)]
            return (f"{c} 시간이 지나기를 기다림" if m.group(1) == "T" else f"{c} 기다림") + f" ({m.group(0)})"
    for part, m in parts:
        if " OFF" in part:
            return f"{cm[m.group(0)]} 신호가 꺼지기를 기다림 ({m.group(0)})"
    for o in s.get("outs") or []:
        m = TOKEN.search(o)
        if m and cm.get(m.group(0)):
            return f"{cm[m.group(0)]} {o.split()[-1]} ({m.group(0)})"
    if nexts:
        return f"스텝 {nexts[0].get('to')}(으)로 넘어가기 전 단계"
    return ""


def _fill(entry):
    """스텝마다 자동 이름을 붙이고, 조건·출력에 나오는 주소의 주석을 모아 둔다."""
    cm = comments(entry.get("folder") or "")
    used = {}
    steps = entry.get("steps") or []
    seen = {}
    for s in steps:
        for d in {m.group(0) for x in s.get("next") or [] for m in TOKEN.finditer(str(x.get("cond", "")))}:
            seen[d] = seen.get(d, 0) + 1
    common = {d for d, n in seen.items() if len(steps) >= 6 and n * 2 > len(steps)}
    for s in steps:
        s["auto"] = auto_name(s, cm, common)
        for text in [x.get("cond", "") for x in s.get("next") or []] + list(s.get("outs") or []):
            for m in TOKEN.finditer(str(text)):
                if m.group(0) in cm:
                    used[m.group(0)] = cm[m.group(0)]
    entry["comments"] = used
    entry["comment_count"] = len(cm)
    return entry


def refresh_names():
    """PLC 를 다시 읽지 않고, 지난번 받아 둔 파일로 자동 이름만 다시 만든다."""
    d = load()
    for key in STATIONS:
        if isinstance(d.get(key), dict):
            _fill(d[key])
    OUT.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return d


def rename(key, step, name):
    """사람이 붙이는 스텝 이름. 빈 글이면 지운다. 다시 동기화해도 남는다. → 오류 글"""
    d = load()
    name = " ".join(str(name or "").split())[:60]
    try:
        step = int(step)
    except (TypeError, ValueError):
        return "스텝 번호가 숫자가 아닙니다."
    if key not in STATIONS:
        return "모르는 역입니다."
    names = d.setdefault("names", {}).setdefault(key, {})
    names.pop(str(step), None)
    if name:
        names[str(step)] = name
    OUT.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return ""


def load():
    try:
        d = json.loads(OUT.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def sync(keys=("st2", "st3"), reader=read_plc):
    """PLC 를 읽어 ladder_sync.json 을 새로 쓴다. 못 읽은 역은 이전 것을 그대로 둔다."""
    if not _lock.acquire(blocking=False):
        return {"ok": False, "error": "이미 동기화하는 중입니다."}
    try:
        _busy.update(on=True, msg="")
        data, report = load(), []
        for key in keys:
            st = STATIONS[key]
            try:
                r = reader(st["plc"])
                found, used = from_folder(r["folder"], key)
                if not found:
                    raise RuntimeError(f"{st['addr']} 을 쓰는 회로를 찾지 못했습니다.")
                old = {int(s["step"]) for s in (data.get(key) or {}).get("steps", [])}
                new = set(found)
                data[key] = {"plc": st["plc"], "addr": st["addr"], "at": r.get("at") or time.strftime("%Y-%m-%d %H:%M:%S"), "source": r.get("source") or "", "folder": r["folder"],
                             "programs": used, "problems": r.get("problems") or {},
                             "steps": [{"step": n, "next": found[n]["next"], "outs": found[n]["outs"]} for n in sorted(found)]}
                _fill(data[key])
                report.append({"key": key, "plc": st["plc"], "ok": True, "at": data[key]["at"], "steps": len(new),
                               "added": sorted(new - old) if old else [], "removed": sorted(old - new), "first": not old,
                               "problems": data[key]["problems"]})
            except Exception as e:      # 한 역이 안 돼도 다른 역은 한다
                report.append({"key": key, "plc": st["plc"], "ok": False, "error": f"{type(e).__name__}: {e}"[:220]})
        OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        return {"ok": any(x["ok"] for x in report), "report": report}
    finally:
        _busy["on"] = False
        _lock.release()


def status():
    d = load()
    return {"busy": _busy["on"], "stations": [{"key": k, "plc": v["plc"], "addr": v["addr"], "at": (d.get(k) or {}).get("at", ""), "steps": len((d.get(k) or {}).get("steps", [])),
                                               "problems": (d.get(k) or {}).get("problems", {})} for k, v in STATIONS.items()],
            "st1": "ST1은 ST1 모니터가 주는 단계 표를 5초마다 그대로 씁니다."}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    for k, folder in (("st2", r"D:\HSJ\Project\ST2_gxw\plc_read\20261222_145058"), ("st3", r"D:\HSJ\Project\PLC_read\PLC40\20261222_145058")):
        f, used = from_folder(folder, k)
        print(k, used, len(f), sorted(f))
        for n in sorted(f)[:60]:
            print("  ", n, "|", " / ".join(f"→{x['to']}: {x['cond']}" for x in f[n]["next"])[:230], "|", ", ".join(f[n]["outs"]))
