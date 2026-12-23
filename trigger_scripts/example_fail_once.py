# -*- coding: utf-8 -*-
"""예시: 첫 번째 실행은 일부러 실패하고, 다시 시도에서 성공한다. '실패하면 다시 시도'를 눈으로 확인하는 용도."""
import json
import os
import sys

info = json.loads(os.environ.get("K2_TRIGGER", "{}"))
n = info.get("attempt", 1)
cause = (info.get("diagnosis") or {}).get("cause_name") or "멈춤 아님"
if n == 1:
    print("첫 번째 실행: 일부러 실패 (원인: %s)" % cause)
    sys.exit(1)
print("%d번째 실행: 성공 (원인: %s)" % (n, cause))
