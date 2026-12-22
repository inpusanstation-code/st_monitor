# -*- coding: utf-8 -*-
"""PLC 전용 포트로 주소 하나에 값 쓰기 (MC 프로토콜 3E 바이너리, TCP). 쓸 때만 붙고 바로 끊는다.

D(워드)와 M(비트)만 받는다. 쓴 뒤 같은 주소를 다시 읽어 값이 들어갔는지 본다.
"""
import re
import socket
import struct

DEV = {"D": 0xA8, "M": 0x90}


def parse(addr):
    m = re.fullmatch(r"([DM])(\d{1,5})", str(addr).strip().upper())
    return (m.group(1), int(m.group(2))) if m else None


def check(addr, value):
    """쓸 수 있는 주소·값인가 → 안 되면 이유, 되면 빈 글"""
    p = parse(addr)
    if not p:
        return "D 또는 M 주소만 직접 쓸 수 있습니다 (예: D1049, M3150)"
    if p[0] == "M" and value not in (0, 1):
        return "M 주소는 0 또는 1만 쓸 수 있습니다"
    if not -32768 <= value <= 65535:
        return "값은 -32768 ~ 65535 사이여야 합니다"
    return ""


def _req(sock, cmd, sub, body):
    data = struct.pack("<HHH", 0x0010, cmd, sub) + body
    sock.sendall(struct.pack("<HBBHBH", 0x0050, 0x00, 0xFF, 0x03FF, 0x00, len(data)) + data)
    head = _recv(sock, 9)
    rest = _recv(sock, struct.unpack("<H", head[7:9])[0])
    end = struct.unpack("<H", rest[:2])[0]
    if end:
        raise IOError("PLC가 거절했습니다 (응답 0x%04X)" % end)
    return rest[2:]


def _recv(sock, n):
    b = b""
    while len(b) < n:
        c = sock.recv(n - len(b))
        if not c:
            raise IOError("PLC 연결이 끊겼습니다")
        b += c
    return b


def write(host, port, addr, value, timeout=3.0):
    """→ (이전 값, 쓴 뒤 읽은 값). 실패하면 예외"""
    why = check(addr, value)
    if why:
        raise ValueError(why)
    dev, num = parse(addr)
    head = struct.pack("<I", num)[:3] + bytes([DEV[dev]]) + struct.pack("<H", 1)
    with socket.create_connection((host, int(port)), timeout) as s:
        s.settimeout(timeout)
        if dev == "D":
            old = struct.unpack("<H", _req(s, 0x0401, 0, head)[:2])[0]
            _req(s, 0x1401, 0, head + struct.pack("<H", value & 0xFFFF))
            new = struct.unpack("<H", _req(s, 0x0401, 0, head)[:2])[0]
        else:
            old = (_req(s, 0x0401, 1, head)[0] >> 4) & 1
            _req(s, 0x1401, 1, head + bytes([0x10 if value else 0x00]))
            new = (_req(s, 0x0401, 1, head)[0] >> 4) & 1
    return old, new


def read(host, port, addr, timeout=2.0):
    """전용 포트로 값 하나를 읽기만 한다 (0401). → 값. 실패하면 예외"""
    p = parse(addr)
    if not p:
        raise ValueError("D·M 주소만 읽을 수 있습니다")
    dev, num = p
    head = struct.pack("<I", num)[:3] + bytes([DEV[dev]]) + struct.pack("<H", 1)
    with socket.create_connection((host, int(port)), timeout) as s:
        s.settimeout(timeout)
        if dev == "D":
            return struct.unpack("<H", _req(s, 0x0401, 0, head)[:2])[0]
        return (_req(s, 0x0401, 1, head)[0] >> 4) & 1
