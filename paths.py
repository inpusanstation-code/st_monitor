# -*- coding: utf-8 -*-
"""이 PC에 맞는 폴더 경로와 설비 주소 설정. 표준 라이브러리만 쓴다(설치 전에도 설정 화면이 떠야 해서).

settings.json = 폴더 경로, line_sources.json = 설비 주소. 경로는 이 앱 폴더 기준 상대 경로도 된다.
"""
import html
import json
import re
from pathlib import Path
from urllib.parse import parse_qs

HERE = Path(__file__).resolve().parent
SETTINGS, SOURCES = HERE / "settings.json", HERE / "line_sources.json"
# (키, 화면 이름, 그 안에 있어야 하는 것, 설명)
PATHS = [
    ("team_rag", "팀 로그 도우미 폴더", "app/dev.py", "팀 저장소의 tools/db_dev 폴더"),
    ("hearth", "문서 검색 엔진 폴더", "server.py", "문서를 읽고 찾는 엔진이 들어 있는 폴더"),
    ("python", "Python 실행 파일", "", "비우면 문서 검색 엔진 폴더의 .venv 것을 씁니다"),
    ("pg_bin", "DB 프로그램 폴더 (PostgreSQL bin)", "pg_ctl.exe", "pg_ctl.exe가 들어 있는 폴더"),
    ("embed_model_dir", "검색 모델 폴더", "", "비우면 엔진 기본 위치를 씁니다"),
    ("docs", "문서 폴더", "", "질문에 답할 때 찾아볼 문서들이 있는 폴더"),
]
ADDRS = [
    ("st1_monitor", "ST1 모니터"), ("st2_web", "ST2 웹 HMI"), ("st3_gateway", "ST3 Gateway"),
    ("line_hmi", "통합 HMI (초기화 버튼이 부르는 곳)"), ("st2_vision", "ST2 비전"),
]
OPTIONAL = {"python", "embed_model_dir"}


def load():
    def read(p):
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
    return read(SETTINGS), read(SOURCES)


def full(value):
    """설정에 적힌 경로 → 실제 경로 (상대 경로는 이 앱 폴더 기준)"""
    p = Path(str(value or "").strip().strip('"'))
    return p if p.is_absolute() else (HERE / p)


def python_exe(cfg):
    return full(cfg["python"]) if str(cfg.get("python") or "").strip() else full(cfg.get("hearth", "")) / ".venv" / "Scripts" / "python.exe"


def check(cfg):
    """→ {키: 문제 설명}. 비어 있으면 켤 수 있다"""
    bad = {}
    for key, name, need, _ in PATHS:
        raw = str(cfg.get(key) or "").strip()
        if not raw:
            if key not in OPTIONAL:
                bad[key] = "비어 있습니다"
            continue
        p = full(raw)
        if key == "python":
            if not p.is_file():
                bad[key] = "이 파일이 없습니다"
        elif not p.is_dir():
            bad[key] = "이 폴더가 없습니다"
        elif need and not (p / need).is_file():
            bad[key] = "이 폴더 안에 %s 가 없습니다" % need
    if "hearth" not in bad and "python" not in bad and not python_exe(cfg).is_file():
        bad["python"] = "Python을 찾지 못했습니다: %s" % python_exe(cfg)
    return bad


_PS = r"""
Add-Type -AssemblyName System.Windows.Forms
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$o = New-Object Windows.Forms.Form -Property @{TopMost=$true; ShowInTaskbar=$false; Opacity=0}
$o.Show(); $o.Activate()
if ($env:K2_PICK_KIND -eq 'file') {
  $d = New-Object Windows.Forms.OpenFileDialog
  $d.Title = $env:K2_PICK_TITLE; $d.Filter = 'Python (python*.exe)|python*.exe|All files|*.*'
  if ($env:K2_PICK_INIT) { $d.InitialDirectory = $env:K2_PICK_INIT }
} else {
  $d = New-Object Windows.Forms.FolderBrowserDialog
  $d.Description = $env:K2_PICK_TITLE; $d.ShowNewFolderButton = $false
  if ($env:K2_PICK_INIT) { $d.SelectedPath = $env:K2_PICK_INIT }
}
if ($env:K2_PICK_TEST) { [Console]::Out.Write($env:K2_PICK_INIT) }
elseif ($d.ShowDialog($o) -eq 'OK') { if ($env:K2_PICK_KIND -eq 'file') { [Console]::Out.Write($d.FileName) } else { [Console]::Out.Write($d.SelectedPath) } }
$o.Close()
"""
_picking = []


def pick(key, timeout=300):
    """이 PC 화면에 Windows 탐색기 고르기 창을 띄운다 → 고른 경로 (취소하면 빈 글). 설정 화면은 이 PC에서만 열린다"""
    import os
    import subprocess
    names = {k: n for k, n, *_ in PATHS}
    if key not in names:
        return {"ok": False, "error": "모르는 항목"}
    if _picking:
        return {"ok": False, "error": "고르기 창이 이미 열려 있습니다. 작업 표시줄에서 그 창을 먼저 닫아 주세요."}
    cfg = load()[0]
    now = full(cfg[key]) if str(cfg.get(key) or "").strip() else HERE
    start = now if now.is_dir() else now.parent if now.parent.is_dir() else HERE
    env = dict(os.environ, K2_PICK_KIND="file" if key == "python" else "folder", K2_PICK_TITLE=names[key] + " 고르기", K2_PICK_INIT=str(start))
    _picking.append(key)
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", _PS], env=env, capture_output=True, timeout=timeout)
        got = r.stdout.decode("utf-8", "replace").strip()
        return {"ok": True, "path": got.replace("\\", "/")}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "고르기 창이 오래 열려 있어 닫았습니다."}
    except OSError as e:
        return {"ok": False, "error": "고르기 창을 열지 못했습니다: %s" % e}
    finally:
        _picking.clear()


def apply(body):
    """설정 화면에서 온 값(urlencoded)을 저장 → (경로 문제, 주소 문제)"""
    form = {k: v[0].strip() for k, v in parse_qs(body, keep_blank_values=True).items()}
    cfg, src = load()
    for key, *_ in PATHS:
        if key in form:
            cfg[key] = form[key].strip('"').replace("\\", "/")[:400]
    addr_bad = {}
    if "d_use" in form:
        host, port = form.get("d_host", ""), form.get("d_port", "") or "5432"
        if form["d_use"] == "external" and not re.fullmatch(r"[A-Za-z0-9.\-]{1,100}", host):
            addr_bad["db"] = "DB 주소를 적어 주세요 (예: 192.168.3.21)"
        elif not port.isdigit() or not 1 <= int(port) <= 65535:
            addr_bad["db"] = "DB 포트는 숫자로 적어 주세요 (보통 5432)"
        elif any(not re.fullmatch(r"[A-Za-z0-9_.\-]{0,63}", form.get(k, "")) for k in ("d_name", "d_user")):
            addr_bad["db"] = "DB 이름과 사용자는 영문·숫자·_ 로 적어 주세요"
        else:
            cfg["db"] = {"use": "external" if form["d_use"] == "external" else "local", "host": host, "port": int(port),
                         "name": form.get("d_name", ""), "user": form.get("d_user", "")}
    for key, _ in ADDRS:
        if "a_" + key not in form:
            continue
        urls = [u.strip().rstrip("/") for u in re.split(r"[,\s]+", form["a_" + key]) if u.strip()]
        if any(not re.fullmatch(r"https?://[A-Za-z0-9.\-]{1,100}(:\d{1,5})?", u) for u in urls):
            addr_bad[key] = "http://주소:포트 모양으로 적어 주세요 (여러 개는 쉼표로)"
        else:
            src[key] = urls[:4]
    SETTINGS.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    SOURCES.write_text(json.dumps(src, ensure_ascii=False, indent=1), encoding="utf-8")
    return check(cfg), addr_bad


def page(saved=False, addr_bad=None, running=True, post="/settings", db_note="", db_pw=False):
    cfg, src = load()
    bad, e = check(cfg), html.escape
    rows = ""
    for key, name, _, hint in PATHS:
        raw = str(cfg.get(key) or "")
        state = '<span class="no">%s</span>' % e(bad[key]) if key in bad else '<span class="ok">%s</span>' % ("확인됨" if raw else "기본값 사용")
        rows += ('<label><b>%s</b> %s<span class="pickrow"><input name="%s" value="%s" spellcheck="false"><button type="button" class="pick" data-k="%s">찾아보기</button></span><small>%s</small></label>'
                 % (e(name), state, key, e(raw), key, e(hint)))
    arows = ""
    for key, name in ADDRS:
        err = (addr_bad or {}).get(key)
        arows += '<label><b>%s</b> %s<input name="a_%s" value="%s" spellcheck="false"></label>' % (
            e(name), '<span class="no">%s</span>' % e(err) if err else "", key, e(", ".join(src.get(key) or [])))
    d = cfg.get("db") or {}
    ext = d.get("use") == "external"
    dberr = (addr_bad or {}).get("db")
    dbrows = ('<label><b>기록을 읽을 DB</b><select name="d_use"><option value="local"%s>이 PC 안 DB (기본)</option><option value="external"%s>다른 곳의 PostgreSQL DB (읽기 전용)</option></select></label>'
              '<div class="two"><label><b>주소</b><input name="d_host" value="%s" placeholder="예: 192.168.3.21" spellcheck="false"></label><label><b>포트</b><input name="d_port" value="%s" inputmode="numeric"></label></div>'
              '<div class="two"><label><b>DB 이름</b><input name="d_name" value="%s" spellcheck="false"></label><label><b>사용자</b><input name="d_user" value="%s" spellcheck="false" autocomplete="off"></label></div>'
              % ("" if ext else " selected", " selected" if ext else "", e(str(d.get("host") or "")), e(str(d.get("port") or 5432)), e(str(d.get("name") or "")), e(str(d.get("user") or ""))))
    if running:
        dbrows += '<label><b>비밀번호</b> <span class="ok">%s</span><input name="db_password" type="password" autocomplete="new-password" placeholder="바꿀 때만 적습니다"><small>설정 파일이 아니라 Windows 자격 증명 관리자에 저장합니다. 화면에 다시 보이지 않습니다.</small></label>' % ("저장돼 있음" if db_pw else "")
    else:
        dbrows += "<small>비밀번호는 프로그램이 켜진 뒤 [설정]에서 넣습니다.</small>"
    if dberr:
        dbrows += '<p class="no">%s</p>' % e(dberr)
    if db_note:
        dbrows += '<p class="%s">%s</p>' % ("ok" if db_note.startswith(("연결됨", "이 PC")) else "no", e(db_note))
    if bad:
        top = '<p class="msg no">표시된 %d곳을 이 PC에 맞게 고쳐 주세요. 다 맞으면 프로그램이 켜집니다.</p>' % len(bad)
    elif addr_bad:
        top = '<p class="msg no">표시된 %d곳은 모양이 맞지 않아 저장하지 않았습니다. 나머지는 저장했습니다.</p>' % len(addr_bad)
    elif saved:
        top = '<p class="msg ok">저장했습니다. %s</p>' % ("바뀐 내용은 프로그램을 껐다 켜면 적용됩니다 (끄기 → 켜기)." if running else "프로그램을 켜는 중입니다. 잠시 뒤 화면이 바뀝니다.")
    else:
        top = '<p class="msg">이 PC에 맞는 폴더와 설비 주소입니다. 고친 뒤 [저장]을 누르세요.</p>'
    back = '<a href="/#rag">← 화면으로 돌아가기</a>' if running and not bad else ""
    refresh = '<meta http-equiv="refresh" content="12">' if saved and not bad and not running else ""
    return """<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">%s<title>K2 라인 도우미 설정</title>
<style>body{margin:0;font:15px/1.5 system-ui,'Malgun Gothic',sans-serif;background:#f3f6f9;color:#1c2b3a}header{background:#10253e;color:#fff;padding:14px 20px;font-weight:700;font-size:17px}
main{max-width:760px;margin:0 auto;padding:18px 16px 40px}section{background:#fff;border:1px solid #dbe3ea;border-radius:12px;padding:16px 18px;margin-bottom:14px}
h2{margin:0 0 4px;font-size:16px;color:#10253e}section>p{margin:0 0 10px;color:#536a80;font-size:13px}label{display:block;margin-top:12px}
.pickrow{display:flex;gap:8px;margin-top:4px}.pickrow input{margin:0;flex:1;min-width:0}.pick{background:#fff;color:#0d6b63;border:1px solid #0d6b63;padding:6px 14px;min-height:40px;white-space:nowrap}.pick:disabled{opacity:.5}
.two{display:grid;grid-template-columns:2fr 1fr;gap:0 12px}select,input{display:block;width:100%%;box-sizing:border-box;margin-top:4px;font:inherit;padding:9px 10px;border:1px solid #c5d2de;border-radius:8px}
small{color:#7b8a99}.ok{color:#0d6b63;font-weight:600;font-size:13px}.no{color:#b3261e;font-weight:600;font-size:13px}
.msg{background:#fff;border:1px solid #dbe3ea;border-left:6px solid #8a97a6;border-radius:8px;padding:10px 14px;font-size:14px}.msg.ok{border-left-color:#0d6b63}.msg.no{border-left-color:#b3261e}
button{font:inherit;font-weight:700;background:#0d6b63;color:#fff;border:0;border-radius:8px;padding:11px 26px;min-height:44px;cursor:pointer}a{color:#0d6b63;margin-left:14px}</style>
<header>K2 라인 도우미 설정</header><main>%s<form method="post" action="%s">
<section><h2>폴더</h2><p>다른 PC로 옮겼으면 그 PC의 위치로 바꿉니다. 이 프로그램 폴더 기준 상대 경로도 됩니다.</p>%s</section>
<section><h2>설비 주소</h2><p>현황판이 값을 읽어 오는 곳입니다. 여러 개를 쉼표로 적으면 앞에서부터 시도합니다.</p>%s</section>
<section><h2>DB (PostgreSQL)</h2><p>기본은 이 PC 안에 만들어 쓰는 DB입니다(127.0.0.1:55462). 다른 곳의 PostgreSQL DB를 고르면 기록 조회와 질문 답이 그 DB를 읽기 전용으로 읽습니다. QR·사진·비전 기록과 저장은 계속 이 PC 안 DB를 씁니다.</p>%s</section>
<button>저장</button>%s</form></main>
<script>document.querySelectorAll('.pick').forEach(function(b){b.onclick=async function(){var i=b.parentNode.querySelector('input'),old=b.textContent;b.disabled=true;b.textContent='창에서 고르는 중…';
try{var r=await fetch('%s',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({key:b.dataset.k})}),d=await r.json();if(d.path){i.value=d.path;i.focus()}else if(d.error){alert(d.error)}}catch(x){alert('고르기 창을 열지 못했습니다.')}
b.disabled=false;b.textContent=old}})</script></html>""" % (refresh, top, post, rows, arows, dbrows, back, post.rstrip("/") + "/pick")
