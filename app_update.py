# -*- coding: utf-8 -*-
"""업데이트: GitHub 에 새 버전이 올라왔는지 보고, 이 PC 에서 누르면 받아서 바꾼다.

두 군데를 본다.
  앱(이 폴더)        GitHub 저장소의 version.json 과 이 폴더의 version.json 을 견준다. 받을 때는 저장소 main 을 zip 으로 받아
                     저장소에 들어 있는 파일만 덮어쓴다. 설정·기록·받은 PLC 파일은 저장소에 없으므로 건드리지 않는다.
  화면(팀 RAG 폴더)  git 으로 받아 둔 폴더일 때만: 원격 가지보다 뒤처졌는지 보고, 고친 파일이 없을 때만 git pull --ff-only 한다.
받기 전에 바뀌는 파일을 _update_backup/<시각>/ 에 복사해 둔다. 바꾼 뒤에는 앱을 다시 켜야 적용된다.
"""
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO, BRANCH = "inpusanstation-code/st_monitor", "main"
BASE = os.environ.get("K2_UPDATE_BASE", "").rstrip("/")       # 시험할 때만: 다른 곳(이 PC 안)을 GitHub 대신 본다
VERSION_URL = (BASE + "/version.json") if BASE else f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/version.json"
ZIP_URL = (BASE + "/main.zip") if BASE else f"https://codeload.github.com/{REPO}/zip/refs/heads/{BRANCH}"
BACKUP = HERE / "_update_backup"
KEEP = {"settings.json", "ladder_sync.json", "reset_values.json", "reset_base.json", "triggers.json", "trigger_cause_map.json", "line_sources.json"}   # 저장소에 있어도 덮어쓰지 않는다
CHECK_EVERY_S = 600
_state = {"at": 0.0, "remote": None, "error": "", "team": None, "done": None, "busy": False}
_lock = threading.Lock()
_hooks = {"team": None}        # app.py 가 넣는다: 팀 RAG 폴더 경로를 주는 함수


def _get(url, limit, timeout=8):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "k2-line-helper", "Cache-Control": "no-cache"}), timeout=timeout) as r:
        return r.read(limit + 1)


def _ver(v):
    return tuple(int(x) for x in str(v or "0").split(".") if x.isdigit())


def local():
    try:
        d = json.loads((HERE / "version.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _git(folder, *args, timeout=20):
    r = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                       env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"})
    return r.returncode, (r.stdout or b"").decode("utf-8", "replace").strip(), (r.stderr or b"").decode("utf-8", "replace").strip()


def team_state():
    """팀 RAG 폴더가 git 으로 받은 것이면 원격보다 뒤처졌는지. 읽기만 한다(fetch 도 하지 않고 ls-remote 만)."""
    folder = _hooks["team"]() if _hooks["team"] else None
    if not folder or not Path(folder).is_dir():
        return {"git": False, "note": "화면 쪽 폴더를 찾지 못했습니다."}
    try:
        code, top, _ = _git(folder, "rev-parse", "--show-toplevel")
        if code:
            return {"git": False, "note": "화면 쪽 폴더는 git 으로 받은 것이 아니라 여기서 업데이트할 수 없습니다."}
        _, branch, _ = _git(top, "rev-parse", "--abbrev-ref", "HEAD")
        _, head, _ = _git(top, "rev-parse", "HEAD")
        _, dirty, _ = _git(top, "status", "--porcelain", "--untracked-files=no")
        code, out, err = _git(top, "ls-remote", "--heads", "origin", branch)
        if code or not out:
            return {"git": True, "top": top, "branch": branch, "head": head[:7], "dirty": bool(dirty), "note": "GitHub 의 화면 쪽 가지를 확인하지 못했습니다." + (" (이 가지가 GitHub 에 없음)" if not code else "")}
        remote = out.split()[0]
        code, _, _ = _git(top, "merge-base", "--is-ancestor", remote, "HEAD")      # 원격 커밋이 이미 내 쪽에 있으면 받을 것이 없다
        behind = remote != head and code != 0
        return {"git": True, "top": top, "branch": branch, "head": head[:7], "remote": remote[:7], "behind": behind, "dirty": bool(dirty),
                "note": "" if not behind else ("고치던 파일이 있어 자동으로 받지 않습니다. 직접 정리한 뒤 받아야 합니다." if dirty else "")}
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"git": False, "note": f"화면 쪽을 확인하지 못했습니다: {type(e).__name__}"}


def check(force=False):
    if force or time.time() - _state["at"] > CHECK_EVERY_S:
        _state["at"] = time.time()
        try:
            d = json.loads(_get(VERSION_URL + ("" if BASE else "?t=%d" % time.time()), 20000).decode("utf-8"))      # 주소를 매번 달리해 오래된 사본을 받지 않는다
            _state.update(remote=d if isinstance(d, dict) else None, error="" if isinstance(d, dict) else "버전 정보 형식이 다릅니다.")
        except Exception as e:      # 인터넷이 안 되면 조용히 넘어간다
            _state.update(remote=None, error=f"GitHub 를 확인하지 못했습니다 ({type(e).__name__}). 인터넷 연결을 확인하세요.")
        _state["team"] = team_state()
    return status()


def status():
    me, remote, team = local(), _state["remote"] or {}, _state["team"] or {}
    app_new = bool(remote) and _ver(remote.get("version")) > _ver(me.get("version"))
    team_new = bool(team.get("behind"))
    return {"version": me.get("version", "알 수 없음"), "remote": remote.get("version", ""), "notes": [str(x)[:200] for x in (remote.get("notes") or [])][:8] if app_new else [],
            "app_new": app_new, "team_new": team_new, "team": team, "available": app_new or team_new, "error": _state["error"], "busy": _state["busy"],
            "checked": time.strftime("%H:%M", time.localtime(_state["at"])) if _state["at"] else "", "done": _state["done"], "repo": "github.com/" + REPO}


def _apply_app(stamp, report):
    raw = _get(ZIP_URL, 30_000_000, timeout=60)
    if len(raw) > 30_000_000:
        raise RuntimeError("받은 파일이 너무 큽니다.")
    z = zipfile.ZipFile(io.BytesIO(raw))
    names = [n for n in z.namelist() if not n.endswith("/")]
    root = names[0].split("/")[0] + "/" if names and all(n.startswith(names[0].split("/")[0] + "/") for n in names) else ""
    files = {n[len(root):]: n for n in names}
    if "app.py" not in files or "version.json" not in files:
        raise RuntimeError("받은 묶음이 이 앱이 아닙니다 (app.py, version.json 이 없음).")
    changed = []
    for rel, name in sorted(files.items()):
        dest = (HERE / rel).resolve()
        if HERE not in dest.parents or rel in KEEP or rel.startswith(".git") or ".." in Path(rel).parts:
            continue
        data = z.read(name)
        if dest.is_file() and dest.read_bytes().replace(b"\r\n", b"\n") == data.replace(b"\r\n", b"\n"):
            continue
        if dest.is_file():
            b = BACKUP / stamp / rel
            b.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dest, b)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        changed.append(rel)
    report.append({"part": "앱", "ok": True, "text": f"파일 {len(changed)}개를 바꿨습니다." if changed else "바뀐 파일이 없습니다.", "files": changed[:40]})
    return bool(changed)


def _apply_team(report):
    t = team_state()
    if not t.get("behind"):
        return False
    if t.get("dirty"):
        report.append({"part": "화면", "ok": False, "text": "고치던 파일이 있어 받지 않았습니다. 직접 정리한 뒤 받아야 합니다."})
        return False
    code, out, err = _git(t["top"], "pull", "--ff-only", "origin", t["branch"], timeout=120)
    report.append({"part": "화면", "ok": code == 0, "text": f"{t['head']} → {t.get('remote', '')} 로 받았습니다." if code == 0 else "받지 못했습니다: " + (err or out)[-200:]})
    return code == 0


def apply():
    """새 버전을 받아 파일을 바꾼다. 이 PC 에서만 부른다."""
    if not _lock.acquire(blocking=False):
        return {"ok": False, "error": "이미 받는 중입니다."}
    _state["busy"] = True
    stamp, report, changed = time.strftime("%Y%m%d_%H%M%S"), [], False
    try:
        st = check(force=True)
        if not st["available"]:
            return {"ok": False, "error": st["error"] or "받을 새 버전이 없습니다."}
        if st["app_new"]:
            try:
                changed = _apply_app(stamp, report) or changed
            except Exception as e:
                report.append({"part": "앱", "ok": False, "text": f"받지 못했습니다: {type(e).__name__}: {e}"[:220]})
        if st["team_new"]:
            try:
                changed = _apply_team(report) or changed
            except Exception as e:
                report.append({"part": "화면", "ok": False, "text": f"받지 못했습니다: {type(e).__name__}"})
        _state["done"] = {"at": time.strftime("%H:%M:%S"), "report": report, "restart": changed, "backup": str(BACKUP / stamp) if (BACKUP / stamp).is_dir() else ""}
        _state["at"] = 0
        return {"ok": all(r["ok"] for r in report) and bool(report), "error": ""}
    finally:
        _state["busy"] = False
        _lock.release()


def restart():
    """앱을 껐다 켠다 (stop.py → start.py). 따로 떨어진 프로그램으로 돌려서 이 앱이 꺼져도 이어진다."""
    if not (HERE / "stop.py").is_file() or not (HERE / "start.py").is_file():
        return "켜기·끄기 파일을 찾지 못했습니다."
    subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()), "--restart"], cwd=str(HERE), env={**os.environ, "K2_NO_BROWSER": "1"},
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
                     creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0))
    return ""


if __name__ == "__main__" and "--restart" in sys.argv:      # 끄기가 app.py·start.py 만 끄므로 이 도우미는 살아남는다
    log = HERE / "restart.log"
    time.sleep(2)
    with log.open("w", encoding="utf-8") as f:
        for name in ("stop.py", "start.py"):
            r = subprocess.run([sys.executable, "-B", str(HERE / name)], cwd=str(HERE), stdin=subprocess.DEVNULL, stdout=f, stderr=f,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            f.write(f"{name} -> {r.returncode}\n")
            f.flush()
            time.sleep(3)
