"""문화셈터 통계표 Open API용 비공식 MCP 서버.

  mcst-stat-mcp               stdio 서버(각자 PC)
  mcst-stat-mcp load          운영자: 원천데이터를 로컬 DB에 적재
  mcst-stat-mcp new-secret    운영자: 원격 서버용 비밀 주소 값 만들기
  mcst-stat-mcp serve [...]   운영자: 원격(HTTP) MCP 서버
                              --tools data(기본): 다른 사람에게 원천데이터 집계 결과만 제공
                              --tools full: 운영자 본인 전용, 로컬 도구 전체(적재 제외) — Cloud Run용
"""

from __future__ import annotations

import os
import sys
import time

LOOPBACK = ("127.0.0.1", "localhost", "::1")


def use_korean_time() -> None:
    """조회 시각과 '오늘'을 한국 시각으로 맞춘다. Cloud Run 같은 서버는 세계 표준시(9시간 늦음)로 돈다.

    Windows는 이 방법을 쓸 수 없어 PC에 맞춰 둔 시각을 그대로 쓴다.
    """
    if hasattr(time, "tzset"):
        os.environ["TZ"] = "KST-9"  # 시간대 자료가 없는 가벼운 이미지에서도 듣는 표기(UTC+9)
        time.tzset()


def main() -> None:
    use_korean_time()
    args = sys.argv[1:]
    if not args:
        from .server import run

        run()
        return
    cmd, rest = args[0], args[1:]
    if cmd == "serve":
        _serve(rest)
    elif cmd == "load":
        _load()
    elif cmd == "new-secret":
        import secrets

        sys.stdout.write(secrets.token_urlsafe(24) + "\n")
    else:
        sys.stderr.write(f"알 수 없는 명령: {cmd}. 쓸 수 있는 명령: serve, load, new-secret\n")
        raise SystemExit(2)


def _load() -> None:
    import json

    from .config import load_local_settings
    from .local.store import LocalStore

    report = LocalStore(load_local_settings()).load()
    sys.stdout.write(json.dumps({"summary": report.get("summary"), "datasets": [
        {k: d.get(k) for k in ("dataset_id", "status", "rows", "warnings", "message")} for d in report["datasets"]
    ]}, ensure_ascii=False, indent=1) + "\n")


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _serve(argv: list[str]) -> None:
    import argparse
    import logging

    import anyio

    from .remote import (
        DEFAULT_MIN_CELL,
        TOOL_MODES,
        RemoteState,
        build_http_app,
        create_personal_server,
        create_remote_server,
    )

    p = argparse.ArgumentParser(prog="mcst-stat-mcp serve", description="원격(HTTP) MCP 서버")
    p.add_argument("--tools", choices=TOOL_MODES, default=os.environ.get("MCST_REMOTE_TOOLS", "").strip() or "data",
                   help="data: 다른 사람에게 원천데이터 집계 3개만(기본) / full: 운영자 본인 전용, 도구 전체(적재 제외)")
    p.add_argument("--host", default="127.0.0.1")
    # Cloud Run은 들을 포트를 PORT 환경변수로 알려 준다.
    p.add_argument("--port", type=int, default=int(os.environ.get("PORT", "").strip() or 8000))
    p.add_argument("--secret", default=os.environ.get("MCST_REMOTE_SECRET", ""), help="비밀 주소 값(16자 이상)")
    p.add_argument("--min-cell", type=int, default=int(os.environ.get("MCST_REMOTE_MIN_CELL", DEFAULT_MIN_CELL)))
    p.add_argument("--allowed-host", action="append",
                   default=[h.strip() for h in os.environ.get("MCST_ALLOWED_HOSTS", "").split(",") if h.strip()])
    p.add_argument("--stateless", action="store_true", default=_env_flag("MCST_REMOTE_STATELESS"),
                   help="세션을 서버 메모리에 두지 않음(Cloud Run처럼 인스턴스가 꺼졌다 켜지는 곳용)")
    a = p.parse_args(argv)

    if a.tools not in TOOL_MODES:  # 환경변수로 받은 값은 argparse가 검사하지 않는다
        p.error(f"--tools(MCST_REMOTE_TOOLS)는 {' 또는 '.join(TOOL_MODES)}여야 합니다.")
    secret = (a.secret or "").strip()
    if secret and len(secret) < 16:
        p.error("--secret은 16자 이상이어야 합니다. `mcst-stat-mcp new-secret`으로 만드세요.")
    if not secret and (a.host not in LOOPBACK or a.allowed_host):
        p.error("외부에 여는 서버에는 비밀 주소(--secret 또는 MCST_REMOTE_SECRET)가 필요합니다.")
    if a.min_cell < 1:
        p.error("--min-cell은 1 이상이어야 합니다.")

    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if a.tools == "full":
        server = create_personal_server()
        mode = "운영자 본인 전용, 도구 전체(적재 제외)"
    else:
        server = create_remote_server(RemoteState(min_cell=a.min_cell))
        mode = f"원천데이터 집계만, 작은 칸 기준 {a.min_cell}"
    logging.getLogger("mcst_stat_mcp.remote").info(
        "원격 MCP 서버 시작: http://%s:%d%s (%s%s)", a.host, a.port, "/mcp/<비밀값>" if secret else "/mcp", mode,
        ", stateless" if a.stateless else "",
    )
    # SDK의 run_streamable_http_async와 같지만 uvicorn 접속 기록(access log)은 끈다.
    # 접속 기록에는 요청 주소가 그대로 찍혀 비밀 주소 값이 로그에 남기 때문이다.
    import uvicorn

    app = build_http_app(server, secret=secret, allowed_hosts=a.allowed_host, host=a.host, stateless=a.stateless)
    config = uvicorn.Config(app, host=a.host, port=a.port, log_level="info", access_log=False)
    anyio.run(uvicorn.Server(config).serve)
