# 개인 전용 원격 서버 배포 안내 (Google Cloud Run)

PC에서 쓰는 mcst-stat 도구를 Google Cloud Run에 올려서, **claude.ai 웹과 모바일 앱**에서도 커넥터로 쓰는 방법입니다.
운영자 **본인만** 쓰는 서버입니다(2026-12-17 결정).

처음이라면 인증키와 원천데이터를 넣는 법까지 순서대로 적은 [커스텀 커넥터로 연결하기](custom_connector.md)를 먼저 보세요. 이 문서는 옵션·비용·보안·문제 해결을 자세히 다룹니다.

| | PC(로컬, stdio) | Cloud Run(원격) |
|---|---|---|
| 쓸 수 있는 곳 | 이 PC의 Claude 데스크톱 | claude.ai 웹·모바일·데스크톱 어디서나 |
| 조건 | PC가 켜져 있고 Claude 데스크톱이 열려 있어야 함 | 없음(요청이 오면 서버가 켜짐) |
| 도구 | 전부 | 전부, 단 `load_local_files`(적재)만 없음 |
| 원천데이터 | PC의 DB를 바로 씀 | 배포할 때 PC의 DB를 함께 올림(배포 시점 기준) |

> ⚠️ 커넥터 주소에 든 비밀 값은 비밀번호와 같습니다. 다른 사람에게 알려 주면 내 인증키를 나눠 쓰는 것과 같아서
> KOBIS 이용약관(제3조 4항)에 어긋납니다. 다른 사람에게는 `--tools data`(원천데이터 집계 3개만)로 따로 엽니다.

---

## 1. 처음 한 번만 준비하기

1. **Google Cloud 프로젝트와 결제 계정**
   - https://console.cloud.google.com 에서 프로젝트를 하나 만듭니다(예: `mcst-stat`). 화면에 나오는 **프로젝트 ID**를 적어 둡니다.
   - 같은 화면의 '결제'에서 결제 계정을 연결합니다. 무료 한도 안에서 쓰면 청구액은 0원이지만, 연결은 꼭 해야 빌드·배포가 됩니다.
   - (권장) '결제 → 예산 및 알림'에서 작은 금액(예: 월 1,000원)으로 알림을 걸어 둡니다.
2. **Google Cloud CLI(gcloud) 설치** — PowerShell에서:
   ```powershell
   winget install --id Google.CloudSDK -e
   ```
   설치가 끝나면 **새 PowerShell 창**을 열고:
   ```powershell
   gcloud init          # 브라우저로 Google 로그인 → 위에서 만든 프로젝트 고르기
   ```
   (winget이 없으면 https://cloud.google.com/sdk/docs/install 의 Windows 설치 프로그램을 씁니다.)
3. **PC에서 원천데이터 적재가 끝나 있어야** 합니다(PowerShell에서 `uv run mcst-stat-mcp load`. 원천데이터를 안 쓰면 배포할 때 `--no-data`). 배포 스크립트가 PC의 로컬 DB(`%LOCALAPPDATA%\mcst-stat-mcp\local.duckdb`)를 그대로 복사해 올립니다.

## 2. 배포하기

PowerShell에서 프로젝트 폴더로 가서 실행합니다.

```powershell
cd "<프로젝트 폴더>"
uv run --no-project --python 3.14 scripts\deploy_cloudrun.py
```

- 처음에는 API 켜기와 빌드 때문에 5~10분쯤 걸립니다. 다음부터는 더 빠릅니다.
- `--no-project`라서 G: 드라이브에 `.venv`를 만들지 않습니다(스크립트는 표준 라이브러리만 씀).
- 스크립트가 하는 일
  1. 인증키를 이 PC에서 찾습니다: 환경변수 → Claude 설정 파일(`claude_desktop_config.json`의 mcst-stat `env`) → 프로젝트 `.env`. `.mcpb` 확장 설정에 넣은 키는 읽지 못하므로 `.env`에 넣습니다. **키 값은 화면에 찍지 않고** 어디서 찾았는지만 보여 줍니다.
  2. `%LOCALAPPDATA%\mcst-stat-mcp-v2\cloudrun-build`에 코드·`uv.lock`·Dockerfile·로컬 DB만 모읍니다. Google Drive 폴더를 통째로 올리지 않으므로 `.env`는 올라가지 않고, DB가 드라이브에 동기화되지도 않습니다.
  3. 비밀 주소 값을 처음에 한 번 만들어 `%LOCALAPPDATA%\mcst-stat-mcp\cloudrun-secret.txt`에 두고, 다음 배포 때 다시 씁니다(커넥터 주소가 바뀌지 않음).
  4. Cloud Run에 빌드·배포하고(서울 `asia-northeast3`), 허용 Host를 서비스 주소에 맞추고, 오래된 이미지는 최근 2개만 남기는 정리 규칙을 겁니다.
  5. 실제로 연결해 도구 목록을 받아 보고, **Claude 커넥터 주소를 클립보드에 복사**합니다.

| 옵션 | 뜻 |
|---|---|
| `--project <ID>` | gcloud 기본 프로젝트 대신 이 프로젝트에 배포 |
| `--region <지역>` | 기본 `asia-northeast3`(서울). 국내 공공 API가 해외 IP를 막는 경우가 있어 서울을 권장 |
| `--service <이름>` | Cloud Run 서비스 이름(기본 `mcst-stat`) |
| `--no-data` | 원천데이터 DB 없이 배포(API 도구만) |
| `--rotate-secret` | 비밀 주소 값을 새로 만듦. 이전 커넥터 주소는 더는 동작하지 않음 |
| `--show-url` | 커넥터 주소를 화면에도 그대로 보여 줌(기본은 클립보드에만, 화면에는 가려서) |
| `--dry-run` | 빌드 폴더만 만들고 실행할 명령을 보여 줌(배포 안 함) |

DB를 복사하지 못했다거나 `.wal` 파일이 있다고 멈추면, Claude 데스크톱을 트레이 아이콘까지 완전히 끈 뒤 다시 실행합니다.

## 3. Claude에 커넥터 등록하기

웹 브라우저의 claude.ai에서 한 번만 하면 모바일 앱에도 나타납니다.

1. https://claude.ai/customize/connectors 를 엽니다.
2. **+ Add** → **Add custom connector**
3. 클립보드의 주소(`https://…run.app/mcp/<비밀값>`)를 붙여넣고 **Continue**
4. 이름을 확인합니다. PC의 로컬 mcst-stat과 헷갈리지 않게 `mcst-stat 원격`처럼 바꾸는 것을 권장합니다.
5. **Sign-in method(로그인 방식)는 `No sign-in`** 으로 두고 **Add**
6. 모바일 앱의 채팅 화면 도구 메뉴에서 이 커넥터를 켜고, 예: "2024년 공연예술조사 공연시설 수를 알려 줘"로 확인합니다.

PC의 Claude 데스크톱에서는 로컬 mcst-stat과 원격 커넥터가 같은 도구를 내므로, 한 채팅에서는 둘 중 하나만 켜 두세요.

## 4. 바꾸고 다시 올리기

| 하고 싶은 일 | 방법 |
|---|---|
| 코드를 고쳤거나 원천데이터를 새로 적재함 | 2절 명령을 다시 실행(주소 그대로) |
| 인증키를 바꿈 | PC의 Claude 설정 파일이나 `.env`에서 키를 고친 뒤 2절 명령을 다시 실행 |
| 비밀 주소가 새었을 수 있음 | `--rotate-secret`을 붙여 다시 실행 → claude.ai 커넥터를 지우고 새 주소로 다시 등록 |
| 잠깐 끄기 | `gcloud run services delete mcst-stat --region asia-northeast3` (다시 쓰려면 2절 명령) |

원격 서버의 `get_api_key_guide`는 키 출처를 `cloudrun`으로 보여 주고, 바꾸는 곳으로 이 스크립트를 안내합니다.

## 5. 비용 (2026-12 확인)

- **Cloud Run**: 요청 기반 과금이고 매달 무료 한도(vCPU 180,000초, 메모리 360,000GiB초, 요청 200만 건)가 있습니다. 서울은 Tier 2 지역이라 무료 한도는 us-central1 가격 기준 금액만큼 빠집니다. 혼자 하루 수십 번 묻는 정도면 한도에 한참 못 미칩니다. 요청이 없으면 인스턴스가 0개로 줄고, 최대 1개로 묶어 두어 폭주하지 않습니다.
- **Cloud Build(빌드)**: 매달 2,500 빌드분 무료.
- **Artifact Registry(이미지 저장)**: 매달 0.5GB 무료, 넘으면 GiB당 월 $0.10. 이미지에 DB가 들어가 배포할 때마다 쌓이므로, 스크립트가 최근 2개만 남기는 정리 규칙을 겁니다(적용까지 하루쯤).
- **Cloud Storage(소스 묶음)**: `gcloud run deploy --source`가 배포마다 코드+DB 묶음을 `run-sources-<프로젝트>-asia-northeast3` 버킷에 올립니다. 가끔 콘솔에서 오래된 파일을 지우면 됩니다.
- 출처: https://cloud.google.com/run/pricing · https://cloud.google.com/build/pricing · https://cloud.google.com/artifact-registry/pricing

## 6. 보안·데이터 관리

- **인증키**는 이미지에 넣지 않고 Cloud Run 환경변수로만 넣습니다. 프로젝트 소유자만 콘솔에서 볼 수 있습니다. 배포 중 잠깐 만든 키 파일(`cloudrun-env.yaml`)은 끝나면 지웁니다.
- **비밀 주소**: 틀린 주소는 404, 허용하지 않은 Host는 421, 다른 Origin은 403으로 막습니다. 서버의 접속 기록(uvicorn)은 꺼서 비밀 값이 남지 않지만, **Cloud Run 요청 로그에는 요청 주소가 남습니다**(프로젝트 소유자만 볼 수 있음). 프로젝트에 다른 사람을 초대하지 마세요.
- **원천데이터 DB**는 내 프로젝트의 비공개 저장소(Artifact Registry 이미지, 소스 버킷)에만 있습니다. 공개 저장소나 다른 사람에게 넘기지 않는다는 규칙 3·4는 그대로입니다.
- **세션 없음(stateless)**: 요청마다 독립적으로 처리해서, 인스턴스가 꺼졌다 켜져도 커넥터 연결이 끊기지 않습니다.
- (후속 과제) claude.ai 커넥터는 API 키(`Authorization: Bearer`) 방식도 지원합니다. 서버를 헤더 인증으로 바꾸면 요청 로그에도 비밀 값이 남지 않습니다.

## 7. 문제 해결

| 증상 | 확인할 것 |
|---|---|
| `gcloud를 찾지 못했습니다` | 설치 후 **새** PowerShell 창에서 다시 실행 |
| `API 켜기` 실패 | 프로젝트에 결제 계정이 연결되었는지 |
| 빌드 중 권한 오류(`PERMISSION_DENIED`) | 기본 컴퓨트 서비스 계정에 빌드 권한 주기: `gcloud projects add-iam-policy-binding <프로젝트ID> --member=serviceAccount:<프로젝트번호>-compute@developer.gserviceaccount.com --role=roles/run.builder` |
| 연결 시험 `HTTP 421` | 허용 Host가 서비스 주소와 다름 → 스크립트를 다시 실행 |
| 연결 시험 `HTTP 404` | 주소의 비밀 값이 다름 → 클립보드 주소를 다시 붙여넣기 |
| 도구가 '키 없음'이라고 함 | 1단계 출력에서 그 키가 '없음'이었는지 확인 → PC에 키를 넣고 다시 배포 |
| 첫 질문이 느림 | 한동안 안 쓰면 인스턴스가 꺼졌다가 켜지는 시간(수 초)이 듭니다 |

## 8. 구성 (개발자용)

- 서버: `mcst-stat-mcp serve --tools full --stateless --host 0.0.0.0` (`remote.create_personal_server`, `remote.build_http_app`)
  - stdio 서버의 도구를 적재 도구만 빼고 그대로 씀. 출처 블록의 집계 장소는 `MCST_INSTALL=cloudrun`이면 '운영자 서버'로 적음
  - 환경변수: `MCST_REMOTE_TOOLS`·`MCST_REMOTE_STATELESS`·`MCST_REMOTE_SECRET`·`MCST_ALLOWED_HOSTS`·`PORT`(Cloud Run이 줌)
- 이미지: `deploy/cloudrun/Dockerfile` (python:3.14-slim, uv 0.13.17, `uv sync --frozen --no-dev`, 비루트 사용자)
- 배포: `scripts/deploy_cloudrun.py` (메모리 1GiB, CPU 1, 최소 0·최대 1 인스턴스, 동시 요청 10, 요청 시간 제한 600초)
- 시험: `tests/test_remote.py`(본인 전용 서버 도구 목록·HTTP stateless·404/421/403), `tests/test_deploy_script.py`(스크립트 순수 함수)
