"""원격(HTTP) MCP 서버 두 가지.

1. `--tools data`(기본, create_remote_server): 운영자가 적재한 MDSS 원천데이터의 **집계 결과만** 다른 사람에게 제공한다.
2. `--tools full`(create_personal_server, 2026-12-17 사용자 결정): **운영자 본인 전용** 원격 서버(Cloud Run).
   stdio 서버의 도구를 적재 도구만 빼고 그대로 연다. 비밀 주소를 아는 운영자 한 사람만 쓰므로 키를 남에게 중계하지 않는다.
   비밀 주소를 다른 사람과 나누면 키 공유가 되므로(KOBIS 이용약관 제3조 4항) 다른 사람에게는 1번만 연다.

1번은 stdio 서버(server.py)와는 완전히 별개의 MCPServer 객체다. 일부러 아래만 노출한다.
- 공개: list_remote_datasets, describe_remote_dataset, query_remote_dataset (읽기 전용)
- 비공개: 통계표 도구(운영자 인증키 하나로 모두의 요청을 처리하지 않기 위해), 적재 도구(운영자만 `mcst-stat-mcp load`로)

원격 보호 규칙(규칙 4, 2026-12-09 사용자 결정):
- 개별 레코드는 돌려주지 않는다(로컬과 같음).
- 응답자 수(n)가 min_cell 미만인 칸은 비율·가중합·평균·합계를 숨기고 n도 '<min_cell'로만 표시한다.
- 최솟값·최댓값은 개별 응답 값 그대로이므로 돌려주지 않는다.
- 운영자 PC의 폴더 경로는 돌려주지 않는다.
"""

from __future__ import annotations

import asyncio
import copy
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any, TypeVar

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.applications import Starlette

from .citations import DISCLAIMER, CitedServer
from .config import ConfigError, load_local_settings
from .local.store import LocalDataError, LocalStore

logger = logging.getLogger("mcst_stat_mcp.remote")

DEFAULT_MIN_CELL = 5
REMOTE_NOTE = (
    "이 값은 운영자 서버에 적재된 문화셈터 MDSS 원자료를 집계한 결과입니다. 공표 통계표 값이 아니며, "
    "응답자 수가 적은 칸은 개인·기관 식별을 막기 위해 숨겼습니다. 원자료 파일은 제공하지 않습니다."
)
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False, idempotentHint=True)

T = TypeVar("T")


class RemoteState:
    def __init__(self, store: LocalStore | None = None, min_cell: int = DEFAULT_MIN_CELL) -> None:
        self.store = store
        self.min_cell = min_cell

    def get_store(self) -> LocalStore:
        if self.store is None:
            try:
                self.store = LocalStore(load_local_settings())
            except ConfigError as e:
                raise ToolError(str(e)) from None
        return self.store


# ---- 원격 안내 문구 ----
# 적재 엔진(store.py)의 안내·오류 문구는 로컬 도구 이름을 쓴다. 원격 사용자에게는 그 도구가 없으므로
# 원격 도구 이름(적재는 운영자 명령)으로 바꿔 보여 준다.
_REMOTE_NAMES = (
    ("list_local_datasets", "list_remote_datasets"),
    ("describe_local_dataset", "describe_remote_dataset"),
    ("query_local_dataset", "query_remote_dataset"),
    ("load_local_files", "운영자 명령 mcst-stat-mcp load"),
)
_GUIDANCE_KEYS = ("message", "next_step", "notes")


def remote_text(text: str) -> str:
    """안내 문구 속 로컬 도구 이름을 원격 도구 이름으로 바꾼다."""
    for local, remote in _REMOTE_NAMES:
        text = text.replace(local, remote)
    return text


def _remote_guidance(out: dict[str, Any]) -> None:
    """결과의 안내 칸(message·next_step·notes)만 바꾼다. 데이터 값·라벨은 건드리지 않는다."""
    for key in _GUIDANCE_KEYS:
        v = out.get(key)
        if isinstance(v, str):
            out[key] = remote_text(v)
        elif isinstance(v, list):
            out[key] = [remote_text(x) if isinstance(x, str) else x for x in v]


# ---- 원격 보호 처리 ----

def _hide(n: int, min_cell: int) -> bool:
    return 0 < n < min_cell


def protect_query(result: dict[str, Any], min_cell: int) -> dict[str, Any]:
    """query 결과에서 작은 칸 값을 숨기고, 최솟값·최댓값을 지운다(원본은 바꾸지 않음)."""
    out = copy.deepcopy(result)
    hidden = 0
    for item in out.get("results") or []:
        item.pop("min", None)
        item.pop("max", None)
        n = int(item.get("n") or 0)
        if "categories" in item:
            if _hide(n, min_cell):
                item["n"] = f"<{min_cell}"
                item["suppressed"] = True
                hidden += len(item["categories"])
                item["categories"] = [
                    {"code": c.get("code"), "label": c.get("label"), "suppressed": True} for c in item["categories"]
                ]
                continue
            for c in item["categories"]:
                cn = int(c.get("n") or 0)
                if _hide(cn, min_cell):
                    hidden += 1
                    c.update(n=f"<{min_cell}", percent=None, weighted_sum=None, suppressed=True)
        elif _hide(n, min_cell):
            hidden += 1
            item["n"] = f"<{min_cell}"
            for k in ("mean", "sum"):
                if k in item:
                    item[k] = None
            item["suppressed"] = True
    notes = list(out.get("notes") or [])
    notes.append("원격 서버라서 최솟값·최댓값은 돌려주지 않습니다(개별 응답 값이기 때문).")
    if hidden:
        notes.append(f"응답자 수가 {min_cell} 미만인 칸 {hidden}개는 값을 숨겼습니다(suppressed=true). 범위를 넓혀 다시 물어보세요.")
    out["notes"] = notes
    _remote_guidance(out)
    out["remote"] = {"min_cell": min_cell, "suppressed_cells": hidden}
    src = dict(out.get("source") or {})
    src["computed"] = "운영자 서버에서 집계(원격 MCP)"
    src["note"] = REMOTE_NOTE
    out["source"] = src
    return out


def protect_listing(result: dict[str, Any]) -> dict[str, Any]:
    """운영자 PC의 폴더 경로를 지우고, 안내 문구를 원격 도구 이름으로 바꾼다."""
    out = copy.deepcopy(result)
    out.pop("data_dir", None)
    _remote_guidance(out)
    return out


# ---- 서버 ----

def create_remote_server(state: RemoteState | None = None) -> MCPServer:
    st = state or RemoteState()

    @asynccontextmanager
    async def lifespan(_server: MCPServer) -> AsyncIterator[dict[str, Any]]:
        try:
            yield {}
        finally:
            logger.info("원격 MCP 서버 종료")

    server = CitedServer(  # 여러 사람이 쓰므로 조회 기록(source_log)은 두지 않는다
        "mcst-stat-remote",
        description="문화셈터 MDSS 원천데이터 집계 결과를 제공하는 원격 MCP 서버(비공식)",
        instructions=(
            "운영자가 적재한 문화셈터 MDSS 원천데이터를 가중 집계해 결과만 돌려준다. "
            "list_remote_datasets → describe_remote_dataset(변수 확인) → query_remote_dataset(집계) 순서로 쓴다. "
            "결과는 공표 통계표 값이 아니라 원자료 집계값임을 밝히고, source를 출처로 함께 적는다. "
            "결과에 cautions(이 데이터의 주의사항)가 있으면 수치와 함께 반드시 알린다. "
            f"응답자 수가 {st.min_cell} 미만인 칸은 숨겨져 있으니(suppressed) 값을 추측하지 않는다. "
            "공표 통계표 조회는 이 서버에 없으므로, 필요하면 사용자가 각자 설치한 mcst-stat 도구를 쓰라고 안내한다. "
            "답이나 글 끝에는 '활용 데이터' 목록을 두고 결과의 attribution.reference와 check_notice를 반드시 적는다. "
            f"문화체육관광부와 무관한 비공식 도구이다. {DISCLAIMER}"
        ),
        lifespan=lifespan,
    )

    async def guard(fn: Callable[[], Awaitable[T]]) -> T:
        try:
            return await fn()
        except ToolError as e:
            raise ToolError(remote_text(str(e))) from None
        except (LocalDataError, ConfigError) as e:
            raise ToolError(remote_text(str(e))) from None

    @server.tool(annotations=READ_ONLY)
    async def list_remote_datasets(survey: str | None = None) -> dict[str, Any]:
        """이 서버에서 집계할 수 있는 MDSS 원천데이터 목록(조사·구분·연도·응답 수·가중치 변수)을 보여 준다.

        - survey: 조사 이름 일부로 거르기(예: '공연예술조사'). 비우면 전부
        결과의 dataset_id를 describe_remote_dataset, query_remote_dataset에 넣는다.
        """

        async def run() -> dict[str, Any]:
            res = await asyncio.to_thread(st.get_store().list_datasets, survey)
            return protect_listing(res)

        return await guard(run)

    @server.tool(annotations=READ_ONLY)
    async def describe_remote_dataset(dataset_id: str, keyword: str | None = None, limit: int = 60) -> dict[str, Any]:
        """데이터셋의 변수 목록(변수명·항목명·형태)과 코드표(코드 → 코드명)를 보여 준다. 항목정의서 내용이다.

        - dataset_id: list_remote_datasets의 dataset_id
        - keyword: 변수명·항목명에 들어간 단어로 거르기(예: '지역', '장르')
        - limit: 최대 변수 수(기본 60, 최대 300)
        """

        async def run() -> dict[str, Any]:
            res = await asyncio.to_thread(st.get_store().describe, dataset_id, keyword, limit)
            return protect_listing(res)

        return await guard(run)

    @server.tool(annotations=READ_ONLY)
    async def query_remote_dataset(
        dataset_id: str,
        target: str,
        stat: str = "auto",
        group_by: list[str] | None = None,
        filters: dict[str, list[str] | str] | None = None,
        exclude_codes: list[str] | None = None,
        weighted: bool = True,
    ) -> dict[str, Any]:
        """원천데이터를 가중 집계해 분포(비율)나 평균·합계를 돌려준다. 개별 응답·최솟값·최댓값은 돌려주지 않는다.

        - dataset_id: list_remote_datasets의 dataset_id
        - target: 집계할 변수(변수명 또는 항목명)
        - stat: auto | distribution(코드별 비율) | mean(평균) | sum(합계)
        - group_by: 나눠 볼 변수 최대 2개
        - filters: {변수: [코드 또는 코드명]}
        - exclude_codes: target에서 뺄 코드나 코드명
        - weighted: 가중치 적용 여부(기본 true)
        응답자 수가 적은 칸은 suppressed=true로 값이 숨겨진다. 답할 때 source를 출처로 함께 밝힌다.
        """

        async def run() -> dict[str, Any]:
            res = await asyncio.to_thread(
                st.get_store().query, dataset_id, target, stat, group_by, filters, exclude_codes, weighted
            )
            return protect_query(res, st.min_cell)

        return await guard(run)

    return server


# ---- 운영자 본인 전용 원격 서버(--tools full) ----

TOOL_MODES = ("data", "full")
# 원격에서는 운영자 PC의 데이터 폴더가 없고, 컨테이너 안 DB를 고쳐도 다시 시작하면 사라진다.
# 새 원천데이터는 운영자 PC에서 적재한 뒤 배포 스크립트로 다시 올린다.
PERSONAL_EXCLUDED_TOOLS = frozenset({"load_local_files"})
PERSONAL_NOTE = (
    "이 연결은 운영자 본인 전용 원격 서버(Cloud Run)이다. 원천데이터 적재(load_local_files)는 여기에 없으므로, "
    "새 원천데이터는 운영자 PC에서 적재한 뒤 배포 스크립트(scripts/deploy_cloudrun.py)로 다시 올리라고 안내한다. "
    "인증키를 바꾸는 방법을 물으면 get_api_key_guide의 key_source.change_here를 안내한다."
)


def create_personal_server() -> MCPServer:
    """stdio 서버(server.py)의 도구를 적재 도구만 빼고 그대로 담은 새 MCPServer를 만든다.

    stdio 서버 객체(server.mcp)는 건드리지 않는다. 도구 함수와 공유 상태(API 클라이언트, 경로 기억, 로컬 DB)는
    server.py 모듈의 것을 그대로 쓰므로 결과·출처 규칙이 로컬과 같다.
    """
    from . import server as stdio

    # SDK 2.3.0에는 등록된 Tool 목록을 꺼내는 공개 함수가 없어 _tool_manager를 쓴다(tests/test_remote.py가 확인).
    tools = [t for t in stdio.mcp._tool_manager.list_tools() if t.name not in PERSONAL_EXCLUDED_TOOLS]
    return MCPServer(
        stdio.mcp.name,
        description=stdio.mcp.description,
        instructions=f"{stdio.mcp.instructions} {PERSONAL_NOTE}",
        lifespan=stdio._lifespan,
        tools=tools,
    )


def build_http_app(
    server: MCPServer,
    *,
    secret: str,
    allowed_hosts: list[str],
    host: str = "127.0.0.1",
    stateless: bool = False,
) -> Starlette:
    """원격 MCP 서버를 Streamable HTTP 앱으로 만든다.

    - 비밀 값이 있으면 `/mcp/<비밀값>`에서만 받는다(틀린 주소는 404).
    - Host 머리글은 127.0.0.1·localhost·[::1]와 allowed_hosts만 받는다(다른 Host는 421).
    - stateless=True면 세션을 서버 메모리에 두지 않고 응답을 JSON 한 번으로 보낸다. Cloud Run처럼 요청이 없으면
      인스턴스가 꺼졌다 켜지는 곳에서도 연결이 끊기지 않는다.
    """
    path = f"/mcp/{secret}" if secret else "/mcp"
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*", *allowed_hosts],
        allowed_origins=["http://127.0.0.1:*", "http://localhost:*", *[f"https://{h}" for h in allowed_hosts]],
    )
    return server.streamable_http_app(
        streamable_http_path=path,
        transport_security=security,
        host=host,
        stateless_http=stateless,
        json_response=stateless,
    )
