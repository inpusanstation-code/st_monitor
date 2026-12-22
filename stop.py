# -*- coding: utf-8 -*-
"""끄기: 켜기로 켠 것만 끈다 (이 폴더의 app.py·start.py 와 그 DB). 표준 라이브러리만."""
import subprocess

import paths

cfg = paths.load()[0]
here = str(paths.HERE).replace("'", "''")
ps = ("Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | Where-Object { $_.CommandLine -and "
      "($_.CommandLine.Contains('" + here + "\\app.py') -or $_.CommandLine.Contains('" + here + "\\start.py')) } | "
      "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }")
subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=False)
pidfile = paths.HERE / "start.pid"
if pidfile.is_file():        # 설정 전용 화면이 떠 있으면 그것도 끈다 (python 일 때만)
    pid = pidfile.read_text().strip()
    if pid.isdigit():
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        "Get-Process -Id %s -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -like 'python*' } | Stop-Process -Force" % pid], check=False)
    pidfile.unlink(missing_ok=True)
pg, data = paths.full(cfg.get("pg_bin", "")) / "pg_ctl.exe", paths.full(cfg.get("team_rag", "")) / "var" / "pgdata"
if pg.is_file() and data.is_dir():
    subprocess.run([str(pg), "-D", str(data), "-m", "fast", "-w", "stop"], check=False)
print("Stopped.")
