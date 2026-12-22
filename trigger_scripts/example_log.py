# -*- coding: utf-8 -*-
"""예시: 트리거가 걸리면 한 줄을 파일에 적는다. 이 파일을 복사해서 하고 싶은 일을 적으면 된다.

앱이 넘겨주는 것 (환경 변수 K2_TRIGGER, JSON):
  name   트리거 이름
  why    걸린 이유 (예: "ST2 D200 == 31, 지금 31")
  at     걸린 시각
  values 그때 읽은 값 {"ST2": {"D200": 31, ...}, "ST1": {...}, "ST3": {...}, "LINE": {...}}
print 한 글은 앱의 실행 기록에 남는다.
"""
import json
import os
from pathlib import Path

info = json.loads(os.environ.get("K2_TRIGGER", "{}"))
line = f"{info.get('at', '')}  {info.get('name', '')}  {info.get('why', '')}\n"
out = Path(__file__).with_name("example_log.txt")
with out.open("a", encoding="utf-8") as f:
    f.write(line)
print("기록함:", line.strip())
