# mcst-stat 운영자 본인 전용 원격 MCP 서버(Google Cloud Run) 이미지.
#
# 이 파일로 직접 빌드하지 말고 scripts/deploy_cloudrun.py를 실행한다. 스크립트가
# %LOCALAPPDATA%\mcst-stat-mcp-v2\cloudrun-build 에 코드·로컬 DB를 모아 그 폴더를 빌드한다.
# (Google Drive 프로젝트 폴더를 통째로 올리면 .env가 함께 올라가고, DB가 드라이브에 동기화된다.)
#
# 인증키는 이미지에 넣지 않는다. 배포 때 Cloud Run 환경변수로 넣는다(규칙 1).
FROM python:3.14-slim

RUN pip install --no-cache-dir uv==0.13.17

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

# 의존성 먼저 설치(코드만 바뀐 재배포에서는 이 층을 다시 쓴다)
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

# 운영자 PC에서 적재한 로컬 DB(local.duckdb). -NoData로 배포하면 빈 폴더다. 읽기 전용으로만 연다.
COPY data/ /app/data/

ENV MCST_INSTALL=cloudrun \
    MCST_REMOTE_TOOLS=full \
    MCST_REMOTE_STATELESS=1 \
    MCST_DB_PATH=/app/data/local.duckdb \
    MCST_DATA_DIR=/app/data/mdss-files-not-here \
    MCST_CACHE_DIR=/tmp/mcst-stat-mcp/cache \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1

RUN useradd --system --uid 10001 --no-create-home mcst
USER mcst

# 포트는 Cloud Run이 PORT 환경변수로 알려 준다. 비밀 주소·허용 Host·인증키는 배포 스크립트가 환경변수로 넣는다.
CMD ["/app/.venv/bin/mcst-stat-mcp", "serve", "--host", "0.0.0.0"]
