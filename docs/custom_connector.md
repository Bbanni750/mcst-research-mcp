# 커스텀 커넥터로 연결하기 (웹·모바일에서 쓰기)

claude.ai 웹과 모바일 앱에서도 이 도구를 쓰는 방법입니다. **각자 자기 서버를 하나씩 만들어** 연결합니다.

> PC의 Claude Desktop에서만 쓸 거라면 이 문서는 필요 없습니다. [`.mcpb` 설치](../README.md#설치-windows-claude-desktop)가 훨씬 쉽습니다.

## 먼저 알아 둘 것: 키와 원천데이터는 어디에 넣나요?

커스텀 커넥터는 **인터넷에 있는 서버의 주소를 Claude에 등록하는 기능**입니다. Claude의 커넥터 화면에는 기관별 인증키나 원천데이터 파일을 넣는 칸이 없습니다. 둘 다 **내 서버에** 넣습니다.

| | `.mcpb` 설치 | 커스텀 커넥터 |
|---|---|---|
| 쓸 수 있는 곳 | 설치한 PC의 Claude Desktop | 웹·모바일·데스크톱 |
| 프로그램이 도는 곳 | 내 PC | 내 Google Cloud 서버 |
| 인증키를 넣는 곳 | 확장 설정 화면 | 내 PC의 `.env` 파일 → 배포할 때 내 서버로 들어감 |
| 원천데이터를 넣는 곳 | 내 PC의 데이터 폴더 | 내 PC에서 적재 → 배포할 때 내 서버로 함께 올라감 |
| 준비물 | 없음 | Google Cloud 계정과 결제 수단 |
| 난이도 | 쉬움 | PowerShell 명령을 몇 번 실행해야 함 |

```
내 PC                                   내 Google Cloud 서버          Claude
.env (내 인증키)            ─┐
                             ├─ 배포 →  프로그램 + 키 + 데이터  ←──  커스텀 커넥터(주소 등록)
원천데이터 → 적재 → DB 파일 ─┘
```

**다른 사람의 커넥터 주소를 받아 쓰거나 내 주소를 나눠 주지 마세요.** 주소를 나누면 인증키를 나눠 쓰는 것이 됩니다. 인증키는 각자 본인 이름으로 발급받아야 하고, KOBIS처럼 이용약관으로 막는 곳도 있습니다.

---

## 1단계. 준비 (처음 한 번)

1. **Google Cloud 프로젝트:** [콘솔](https://console.cloud.google.com)에서 프로젝트를 만들고 '결제'에서 결제 계정을 연결합니다. 혼자 쓰는 정도면 대부분 무료 한도 안이지만, 연결하지 않으면 배포되지 않습니다. '예산 및 알림'도 걸어 두세요. ([비용 설명](cloudrun_deploy.md#5-비용-2026-12-확인))
2. **프로그램 두 개 설치:** PowerShell에서 하나씩 실행합니다.
   ```powershell
   winget install --id astral-sh.uv -e
   ```
   ```powershell
   winget install --id Google.CloudSDK -e
   ```
3. **새 PowerShell 창**을 열고 로그인한 뒤, 위에서 만든 프로젝트를 고릅니다.
   ```powershell
   gcloud init
   ```
4. **코드 내려받기:** [저장소](https://github.com/Bbanni750/mcst-research-mcp)에서 초록색 **Code → Download ZIP**을 눌러 받고 압축을 풉니다. `README.md`가 바로 보이는 폴더를 `C:\mcst-research-mcp`로 옮깁니다. 인증키를 넣을 폴더이므로 OneDrive·Google Drive 같은 동기화 폴더에는 두지 마세요.

## 2단계. 내 인증키 넣기

1. PowerShell에서 설정 파일을 만들고 엽니다. 이미 `.env`가 있으면 첫 명령은 건너뜁니다(덮어쓰면 키가 지워집니다).
   ```powershell
   Copy-Item C:\mcst-research-mcp\.env.example C:\mcst-research-mcp\.env
   ```
   ```powershell
   notepad C:\mcst-research-mcp\.env
   ```
2. 쓸 기관의 키만 `=` 뒤에 붙여넣고 저장합니다. 따옴표와 빈칸은 넣지 않습니다. 비워 둔 기관의 도구만 "키 없음"으로 나오고 나머지는 정상 동작합니다.

   | 이름 | 쓸 수 있는 자료 |
   |---|---|
   | `MCST_API_KEY` | 문화셈터 공표 통계표 |
   | `KOPIS_API_KEY` | 공연 예매·공연장 |
   | `KOBIS_API_KEY` | 영화 박스오피스·영화 정보 |
   | `DATA_GO_KR_API_KEY` | 출입국관광통계, 관세청 수출입, 국고보조금, 인허가, 정책뉴스(활용신청은 각각 따로) |
   | `OPENFISCAL_API_KEY` | 예산·결산 등 재정 |
   | `ASSEMBLY_API_KEY` | 국회 의안·회의록 |
   | `LOFIN365_API_KEY` | 시도·시군구 재정(지방재정365) |

   발급하는 곳은 [README의 인증키 표](../README.md#인증키)에 있습니다.

> **`.mcpb`에 넣은 키는 자동으로 옮겨지지 않습니다.** 확장 설정의 키는 따로 보관되어 배포 스크립트가 읽을 수 없습니다. `.env`에 다시 넣어 주세요.

## 3단계. 내 원천데이터 준비하기 (선택)

공표 통계표와 다른 기관 자료만 쓸 거라면 건너뛰고, 4단계에서 `--no-data`를 붙입니다.

1. 문화셈터 **자료 공유 > MDSS**에서 조사별 **항목정의서**와 **데이터파일**을 내려받아 `문서\mcst-data` 폴더에 넣습니다. 다른 폴더를 쓰려면 `.env`의 `MCST_DATA_DIR=`에 경로를 적습니다. ([파일 넣는 규칙](../README.md#원천데이터mdss-로컬-집계))
2. Claude Desktop을 트레이 아이콘까지 완전히 끕니다(DB 파일이 잠기지 않게).
3. PowerShell에서 적재합니다. 파일들이 DB 파일 하나로 합쳐집니다.
   ```powershell
   cd C:\mcst-research-mcp
   ```
   ```powershell
   uv run mcst-stat-mcp load
   ```
   `datasets`에 조사 이름이 나오고 `status`가 `loaded`면 된 것입니다.

> **Claude Desktop에서 이미 적재했더라도 PowerShell에서 한 번 더 적재하세요.** Microsoft Store판 등 일부 설치에서는 Claude가 만든 파일을 Windows가 앱 전용 폴더에 따로 보관해서, PowerShell에서 실행한 배포 스크립트가 찾지 못합니다.

> **원천데이터가 PC 밖으로 나갑니다.** 이 방법을 쓰면 적재한 DB가 **본인의 Google Cloud 프로젝트**(비공개)에 올라갑니다. 도구는 PC에서와 같이 집계 결과만 돌려주지만, 외부에 올리면 안 되는 자료가 섞여 있지 않은지 먼저 확인하세요.

## 4단계. 내 서버 올리기

```powershell
cd C:\mcst-research-mcp
```

원천데이터를 함께 올릴 때:

```powershell
uv run --no-project --python 3.14 scripts\deploy_cloudrun.py
```

원천데이터 없이 올릴 때:

```powershell
uv run --no-project --python 3.14 scripts\deploy_cloudrun.py --no-data
```

- 처음에는 5~10분쯤 걸리고, 원천데이터가 크면 더 걸립니다.
- 첫 부분에서 키마다 `있음`/`없음`이 나옵니다. 키 값은 화면에 나오지 않습니다.
- 끝에 `정상: 서버 'mcst-stat', 도구 48개`처럼 나오면 성공이고, **커넥터 주소가 클립보드에 복사됩니다.** 바로 5단계로 가세요.

## 5단계. Claude에 등록하기

1. 웹 브라우저에서 [claude.ai 커넥터 설정](https://claude.ai/customize/connectors)을 엽니다.
2. **+ Add → Add custom connector**를 누릅니다.
3. **서버 URL** 칸에 `Ctrl+V`로 붙여넣습니다. 주소는 이런 모양이고, `/mcp/` 뒤의 비밀 값까지 모두 있어야 합니다.
   ```text
   https://mcst-stat-○○○○.run.app/mcp/●●●●●●●●(비밀 값 32자)
   ```
4. **Continue(계속)** 를 누르고, 로그인 방식(Sign-in method)은 **No sign-in**으로 둔 채 **Add**를 누릅니다.
5. 새 채팅의 **+ → 커넥터(Connectors)** 에서 켜고 "인증키 상태 확인해 줘"라고 물어봅니다.

- 무료 요금제는 커스텀 커넥터를 1개만 등록할 수 있습니다(2026-12 [Claude 도움말](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp) 기준).
- **Team·Enterprise 요금제에서는 조직 관리자만 커넥터를 추가할 수 있고, 추가하면 구성원들이 함께 쓰게 됩니다.** 내 키가 든 서버를 조직 커넥터로 등록하지 마세요. 개인 계정에 등록하세요.
- PC에 `.mcpb`도 설치했다면 같은 도구가 두 벌 보입니다. 한 채팅에서는 하나만 켜세요.

### 비밀 값이 뭔가요?

주소 끝의 32자는 **내 서버의 비밀번호**입니다. 처음 배포할 때 자동으로 만들어지고, 다시 배포해도 바뀌지 않습니다. 이것까지 맞아야 연결되므로 **전체 주소를 남에게 보내거나 주소가 보이는 화면을 공유하지 마세요.** 새어 나갔다면 배포 명령 끝에 `--rotate-secret`을 붙여 다시 실행하고, 커넥터를 지운 뒤 새 주소로 등록합니다.

주소를 다시 복사하려면 4단계 명령을 그대로 다시 실행하면 됩니다.

---

## 나중에 바꿀 때

커넥터는 배포한 시점의 키와 데이터를 씁니다. PC에서 바꾼 것은 **다시 배포해야** 반영되고, 주소는 그대로라 Claude에 다시 등록할 필요는 없습니다.

| 하고 싶은 일 | 방법 |
|---|---|
| 인증키 추가·변경 | `.env`를 고치고 4단계 다시 실행 |
| 원천데이터 추가 | 파일을 폴더에 넣고 3단계 적재 → 4단계 다시 실행 |
| 새 버전으로 바꾸기 | ZIP을 새로 받아 `C:\mcst-research-mcp`에 덮어쓰고(`.env`는 그대로 남음) 4단계 다시 실행 |
| 그만 쓰기 | Claude에서 커넥터를 지우고, 서버도 지움: `gcloud run services delete mcst-stat --region asia-northeast3` |

## 잘 안 될 때

| 증상 | 확인할 것 |
|---|---|
| "URL은 https://로 시작해야 합니다" | 주소가 아닌 다른 글자가 붙은 것입니다. 4단계를 다시 실행해 주소를 복사하세요 |
| 주소를 넣었는데 연결되지 않음 | `/mcp/` 뒤의 비밀 값이 빠지지 않았는지 확인하세요 |
| 도구가 "키 없음"이라고 함 | 배포 화면에서 그 키가 `없음`이었는지 보고, `.env`를 고쳐 다시 배포하세요 |
| "인증키가 유효하지 않습니다" | 키가 일부만 복사됐을 수 있습니다. 발급 화면에서 전체를 다시 복사하세요 |
| `로컬 DB가 없습니다` | 3단계 적재를 **PowerShell에서** 했는지 확인하세요. 원천데이터를 안 쓰면 `--no-data`를 붙입니다 |
| 새 도구나 데이터가 안 보임 | 새 채팅을 열거나 커넥터를 껐다 켜 보세요 |

배포 옵션, 비용, 보안, 그 밖의 오류는 [Cloud Run 배포 안내](cloudrun_deploy.md)에 있습니다.

## 여러 사람이 함께 쓰고 싶다면

- **각자 전체 도구를 쓰려면:** 각자 `.mcpb`를 설치하거나, 이 문서대로 각자 서버를 만듭니다.
- **원천데이터 집계만 나누려면:** 인증키가 필요 없는 집계 도구 3개만 여는 [원천데이터 집계 서버](../README.md#시범-원격-서버로-원천데이터-집계-제공하기--운영자용)를 따로 띄웁니다(시범 기능).
- 한 서버에 여러 사람이 로그인해 각자 키를 넣는 기능은 아직 없습니다.
