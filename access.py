# -*- coding: utf-8 -*-
"""다른 기기(태블릿)에서 접속할 때의 규칙.

- 이 PC에서 연 화면: 모두 가능.
- 같은 공장 네트워크의 다른 기기: 보기는 가능, 조작(POST)은 조작 비밀번호가 맞을 때만.
- 그 밖의 주소: 거절.
비밀번호는 글자 그대로 두지 않고 소금 친 해시만 설정 파일에 둔다.
"""
import hashlib
import hmac
import ipaddress
import os
import socket
import time
from urllib.parse import unquote

FAILS = {}          # 기기 주소 → [틀린 횟수, 마지막 시각]
MAX_FAILS, WAIT_S = 5, 60


def lan_ip(toward):
    """toward(공장 설비 주소)로 나갈 때 이 PC가 쓰는 주소. 없으면 빈 글 (그러면 이 PC에서만 열린다)"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((toward, 9))          # 실제로 보내는 것은 없다. 길만 물어본다
            ip = s.getsockname()[0]
    except OSError:
        return ""
    return "" if ip.startswith("127.") or ip == "0.0.0.0" else ip


def make_key(password):
    salt = os.urandom(16).hex()
    return {"salt": salt, "hash": _hash(password, salt)}


def _hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 200_000).hex()


def key_ok(saved, sent):
    if not saved or not sent:
        return False
    return hmac.compare_digest(_hash(unquote(sent), saved["salt"]), saved["hash"])


def is_local(client, me):
    return client in ("127.0.0.1", "::1") or (bool(me) and client == me)


def decide(client, method, sent, me, saved, now=None):
    """→ (허용, 상태 코드, 이유)"""
    now = now or time.time()
    if is_local(client, me):
        return True, 200, ""
    try:
        near = bool(me) and ipaddress.ip_address(client) in ipaddress.ip_network(me + "/24", strict=False)
    except ValueError:
        near = False
    if not near:
        return False, 403, "공장 네트워크 밖에서는 접속할 수 없습니다."
    if method in ("GET", "HEAD", "OPTIONS"):
        return True, 200, ""
    if not saved:
        return False, 403, "조작 비밀번호가 아직 없습니다. 이 앱을 켠 PC 화면의 [접속] 메뉴에서 먼저 정해 주세요."
    n, last = FAILS.get(client, (0, 0))
    if n >= MAX_FAILS and now - last < WAIT_S:
        return False, 403, "비밀번호를 여러 번 틀렸습니다. 1분 뒤에 다시 해 주세요."
    if key_ok(saved, sent):
        FAILS.pop(client, None)
        return True, 200, ""
    if sent:
        FAILS[client] = ((n if now - last < WAIT_S else 0) + 1, now)
    return False, 403, "조작 비밀번호가 필요합니다." if not sent else "조작 비밀번호가 맞지 않습니다."
