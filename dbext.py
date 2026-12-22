# -*- coding: utf-8 -*-
"""기록을 다른 곳의 PostgreSQL DB에서 읽기 (읽기 전용).

설정 settings.json "db": {"use": "local" | "external", "host", "port", "name", "user"}.
비밀번호는 설정 파일에 두지 않고 Windows 자격 증명 관리자에만 둔다.
"""
import re

SERVICE, KEY = "k2-line-rag", "db_password"
# 기록 화면과 질문 답이 읽는 표. 하나라도 없으면 그 DB로는 켜지 않는다.
NEED = ["public.sessions", "public.products", "public.process_master", "public.process_logs", "public.communication_logs",
        "public.error_logs", "public.recovery_logs", "public.product_history", "public.step_history",
        "public.inspection_logs", "public.inspection_images", "public.approved_solutions"]


def password():
    try:
        import keyring
        return keyring.get_password(SERVICE, KEY) or ""
    except Exception:  # noqa: BLE001
        return ""


def set_password(value):
    import keyring
    if value:
        keyring.set_password(SERVICE, KEY, value)
    else:
        try:
            keyring.delete_password(SERVICE, KEY)
        except Exception:  # noqa: BLE001
            pass


def wanted(cfg):
    d = cfg.get("db") or {}
    return d.get("use") == "external" and bool(d.get("host"))


def connect(cfg, **kw):
    import psycopg
    from psycopg.rows import dict_row
    d = cfg["db"]
    return psycopg.connect(host=d["host"], port=int(d.get("port") or 5432), dbname=d.get("name") or "postgres", user=d.get("user") or "postgres",
                           password=password(), connect_timeout=4,
                           options="-c default_transaction_read_only=on -c statement_timeout=15000 -c timezone=UTC -c search_path=pg_catalog,public",
                           row_factory=dict_row, **kw)


def test(cfg):
    """→ (됨, 설명)"""
    if not wanted(cfg):
        return True, "이 PC 안 DB를 씁니다."
    d = cfg["db"]
    where = "%s:%s / %s" % (d["host"], d.get("port") or 5432, d.get("name") or "postgres")
    try:
        with connect(cfg) as c:
            missing = [t for t in NEED if c.execute("select to_regclass(%s) as r", (t,)).fetchone()["r"] is None]
            ver = c.execute("show server_version").fetchone()["server_version"]
    except Exception as e:  # noqa: BLE001
        why = re.sub(r"\s+", " ", str(e))[:160] or type(e).__name__
        return False, "연결하지 못했습니다 (%s): %s" % (where, why)
    if missing:
        return False, "연결은 됐지만 필요한 표 %d개가 없습니다 (%s): %s" % (len(missing), where, ", ".join(t.split(".")[1] for t in missing))
    return True, "연결됨 (%s, PostgreSQL %s, 필요한 표 %d개 모두 있음, 읽기 전용)" % (where, ver, len(NEED))
