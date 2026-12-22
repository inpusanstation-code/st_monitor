# -*- coding: utf-8 -*-
"""[라인 전체 초기화]의 기본 순서: 화면에서 보고, 단계를 끄거나 값·기다리는 시간을 고칠 수 있게 한다.

기본값은 통합 HMI의 line.reset_all() 과 같은 순서다. 고친 것이 없으면 예전처럼 통합 HMI의 순서를 그대로 돌리고,
하나라도 고쳤으면 같은 순서를 이 목록대로 적은 시나리오를 만들어 돌린다. 사람 확인(한 번)과 값 읽힘 확인은 끌 수 없다.
"""
import json
from pathlib import Path

FILE = Path(__file__).resolve().parent / "reset_base.json"
# id, 역, 하는 일, 주소(역할은 화면에서 붙임), 언제, 값(None=누름), 기다리는 시간(초, 0=안 기다림)
DEFAULT = [
    ("s1_manual", "ST1", "수동으로 전환", "M694", "자동 모드일 때", None, 5),
    ("s1_stop", "ST1", "정지", "M681", "운전 중일 때", None, 10),
    ("s1_reset", "ST1", "리셋 (원점 복귀 → 운전 대기 1010)", "M682", "1010 대기가 아닐 때", None, 60),
    ("s1_home", "ST1", "원점 (리셋으로 안 돌아올 때만)", "M684", "리셋 뒤에도 1010이 아닐 때", None, 60),
    ("s2_control", "ST2", "제어권 (남은 시작 명령 지움)", "M3000", "항상", 0, 5),
    ("s2_reset", "ST2", "리셋", "M3104", "스텝이 98·99일 때", None, 1),
    ("s2_home", "ST2", "처음으로 (스텝 0)", "M3105", "스텝이 0이 아닐 때", None, 10),
    ("s2_stop", "ST2", "정지 요청", "M3003", "정지 요청이 켜져 있을 때", 0, 5),
    ("s3_wait", "ST3", "사이클이 끝날 때까지 기다림", "", "운전 중일 때", None, 120),
    ("s3_estop", "ST3", "비상정지 해제", "비상정지", "비상정지가 켜져 있을 때", 0, 5),
    ("s3_product", "ST3", "제품 표시", "제품표시", "제품 표시가 켜져 있을 때", 0, 0),
    ("s3_reset", "ST3", "리셋", "리셋", "보류일 때", None, 0),
    ("s3_ready", "ST3", "준비 완료가 될 때까지 기다림", "", "보류이거나 준비 안 됨일 때", None, 60),
]
VALUE_OK = {"s2_control": (0, 1), "s2_stop": (0, 1), "s3_product": (0, 1)}     # 값을 고칠 수 있는 단계 (그 밖은 누름·해제뿐)
KEYS = ("id", "st", "what", "addr", "when", "value", "wait")


def default():
    return [dict(zip(KEYS, x), on=True) for x in DEFAULT]


def load():
    base = default()
    try:
        saved = {x["id"]: x for x in json.loads(FILE.read_text(encoding="utf-8")) if isinstance(x, dict)}
    except (OSError, ValueError, KeyError, TypeError):
        saved = {}
    for x in base:
        s = saved.get(x["id"]) or {}
        x["on"] = bool(s.get("on", True))
        if x["id"] in VALUE_OK and s.get("value") in VALUE_OK[x["id"]]:
            x["value"] = s["value"]
        if x["wait"] and isinstance(s.get("wait"), int) and 1 <= s["wait"] <= 600:
            x["wait"] = s["wait"]
    return base


def view():
    d = {x["id"]: x for x in default()}
    out = load()
    for x in out:
        x["changed"] = any(x[k] != d[x["id"]][k] for k in ("on", "value", "wait"))
        x["value_edit"] = x["id"] in VALUE_OK
    return out


def changed():
    return any(x["changed"] for x in view())


def update(step_id, on=None, value=None, wait=None):
    """→ 오류 글 ("" = 됨)"""
    items = load()
    x = next((i for i in items if i["id"] == step_id), None)
    if not x:
        return "없는 단계입니다."
    if on is not None:
        x["on"] = bool(on)
    if value is not None:
        if step_id not in VALUE_OK or value not in VALUE_OK[step_id]:
            return "이 단계는 값을 고칠 수 없습니다 (누름·해제만 함)." if step_id not in VALUE_OK else "값은 0(끔) 또는 1(켬)입니다."
        x["value"] = value
    if wait is not None:
        if not x["wait"]:
            return "이 단계는 기다리지 않습니다."
        if not 1 <= wait <= 600:
            return "기다리는 시간은 1 ~ 600초입니다."
        x["wait"] = wait
    FILE.write_text(json.dumps([{k: i[k] for k in ("id", "on", "value", "wait")} for i in items], ensure_ascii=False, indent=1), encoding="utf-8")
    return ""


def reset():
    try:
        FILE.unlink()
    except OSError:
        pass


def code(ask="라인을 처음 상태로 되돌립니다."):
    """목록대로 적은 기본 순서 (시나리오 run() 안에 들어갈 줄들, 4칸 들여쓰기)."""
    s = {x["id"]: x for x in load()}
    off = [x for x in s.values() if not x["on"]]
    L = ['line.log("── 처음 상태로 되돌리기 (지금: %s)" % line.snapshot(), "s")',
         'line.check(lambda: st1.ok, "ST1 값 읽힘 (안 되면 통합 HMI의 PLC10 연결 확인)")',
         'line.check(lambda: st2.ok, "ST2 값 읽힘 (안 되면 ST2 PC의 웹 HMI 8102 확인)")',
         'line.check(lambda: st3.ok, "ST3 값 읽힘 (안 되면 ST3 Gateway 8080 확인)")',
         "line.confirm(%s, fake=\"reset_clear\")" % json.dumps(
             ask + " 남은 단계·정지·이상을 지우고 원점으로 돌립니다. (기본 순서를 고쳐서 씀" + (": 끈 단계 %d개" % len(off) if off else "") + ")"
             " 로봇 주변에 사람이 없고, 컨베이어 위에 남은 제품·팔레트를 치웠고(ST1 컨3 끝·ST2 컨베이어·ST3 판 위), ST1 투입부에 이번에 쓸 제품을 놓았나요?", ensure_ascii=False),
         "if not line.live:",
         '    line.log("(누르지 않음) 처음 상태로 되돌리기는 건너뜀 · 누르지 않는 실행이라 지금 상태 그대로 진행", "w")',
         "    return _values(line)"]
    for x in off:
        L.append("line.log(%s, \"w\")" % json.dumps("기본 순서에서 끈 단계라 건너뜀: %s %s" % (x["st"], x["what"]), ensure_ascii=False))
    w = lambda k: s[k]["wait"]
    if s["s1_manual"]["on"]:
        L += ["if st1.auto:", "    st1.manual()", '    line.wait_until(lambda: not st1.auto, timeout=%d, what="ST1 운전 모드 = 수동")' % w("s1_manual")]
    if s["s1_stop"]["on"] or s["s1_reset"]["on"]:
        L.append("if not (st1.step == 1010 and st1.status in (0, 5)):")
        if s["s1_stop"]["on"]:
            L += ["    if st1.status in (1, 2):", "        st1.stop()", '        line.wait_until(lambda: st1.status == 3, timeout=%d, what="ST1 정지됨")' % w("s1_stop")]
        if s["s1_reset"]["on"]:
            L.append("    st1.reset()")
            wait = 'line.wait_until(lambda: st1.step == 1010 and st1.status in (0, 5), timeout=%d, what="ST1 리셋 → 원점 복귀 → 운전 대기(1010)")' % w("s1_reset")
            if s["s1_home"]["on"]:
                L += ["    try:", "        " + wait, "    except Exception as e:", '        if getattr(e, "by_user", False) or st1.status == 4:', "            raise",
                      "        st1.home()", '        line.wait_until(lambda: st1.step == 1010 and st1.status in (0, 5), timeout=%d, what="ST1 원점(M684) → 운전 대기(1010)")' % w("s1_home")]
            else:
                L.append("    " + wait)
        if not s["s1_reset"]["on"] and not s["s1_stop"]["on"]:
            L.append("    pass")
    if s["s2_control"]["on"]:
        v = s["s2_control"]["value"]
        L += ["st2.set_control(%s)" % bool(v), 'line.wait_until(lambda: st2.control == %d, timeout=%d, what="ST2 제어 %s")' % (v, w("s2_control"), "켬" if v else "끔 (남은 시작 명령 지움)")]
    if s["s2_reset"]["on"]:
        L += ["if st2.step in (98, 99):", "    st2.reset()", "    line.sleep(%d)" % w("s2_reset")]
    if s["s2_home"]["on"]:
        L += ["if st2.step != 0:", "    st2.home()", 'line.wait_until(lambda: st2.step == 0, timeout=%d, what="ST2 처음으로 → 스텝 0 (안 되면 ST2 비상정지 확인)")' % w("s2_home")]
    if s["s2_stop"]["on"]:
        v = s["s2_stop"]["value"]
        L += ["if bool(st2.stop_req) != %s:" % bool(v), "    st2.stop(%s)" % bool(v),
              '    line.wait_until(lambda: bool(st2.stop_req) == %s, timeout=%d, what="ST2 정지 요청 %s")' % (bool(v), w("s2_stop"), "켜짐" if v else "꺼짐")]
    if s["s3_wait"]["on"]:
        L += ["if st3.running:", '    line.wait_until(lambda: not st3.running, timeout=%d, what="ST3 사이클 끝 (운전 중이라 기다림)")' % w("s3_wait")]
    if s["s3_estop"]["on"]:
        L += ["if st3.estop_on:", "    st3.estop(False)", '    line.wait_until(lambda: not st3.estop_on, timeout=%d, what="ST3 비상정지 해제")' % w("s3_estop")]
    if s["s3_product"]["on"]:
        v = s["s3_product"]["value"]
        L += ["if bool(st3.product_present) != %s:" % bool(v), "    st3.product(%s)" % bool(v)]
    if s["s3_reset"]["on"]:
        L += ["if st3.hold:", "    st3.reset()"]
    if s["s3_ready"]["on"]:
        L += ["if st3.hold or not st3.ready:", '    line.wait_until(lambda: st3.ready and not st3.hold, timeout=%d, what="ST3 준비 완료 (안 되면 ST3 로봇 연결·안전 위치, 판 위 비었는지, ST3 HMI 알람 확인)")' % w("s3_ready")]
    L.append('line.log("── 기본 순서 끝: %s" % line.snapshot(), "ok")')
    return ["    " + x for x in L]
