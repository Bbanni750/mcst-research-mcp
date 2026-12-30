# 문화체육관광 연구자용 MCP (mcst-stat-mcp)

> **문화체육관광부와 무관한 비공식 도구입니다.** 문화체육관광부나 문화셈터가 만들거나 관리하는 프로그램이 아닙니다.

문화체육관광부 통계 포털 <b>[문화셈터](https://stat.mcst.go.kr)</b>의 통계를 Claude 같은 AI가 쓸 수 있게 해 주는 [MCP](https://modelcontextprotocol.io) 서버입니다.

- **공표 통계표 조회:** "2025년 20대 영화 관람률 알려줘"처럼 말로 물으면, 문화셈터가 공개한 통계표 Open API에서 알맞은 표를 찾아 **수치와 출처를 함께** 답합니다.
- **원천데이터 집계:** 문화셈터 MDSS에서 직접 내려받은 원천데이터를 PC에서 가중 집계해, 공표 통계표에 없는 교차분석을 할 수 있습니다. PC에 설치해 쓰면 원천데이터는 PC 밖으로 나가지 않습니다.

<details>
<summary>English summary</summary>

An **unofficial** MCP server for MCST Culture Statistics (stat.mcst.go.kr), the statistics portal of Korea's Ministry of Culture, Sports and Tourism. Not affiliated with or endorsed by the Ministry.
- Browse and search published statistics tables through the portal's Open API and return figures together with their source (survey name, table ID, reference year, link, attribution). KOGL license types vary by dataset, so the server does not assert one — check the table page before commercial use or redistribution.
- Optionally, load MDSS microdata files that you downloaded yourself (codebook xlsx + data txt) into a local DuckDB and compute weighted distributions/means on your own PC. Only aggregates are returned; individual records never leave the machine.

Requires your own API key from the portal (not needed for the microdata tools). See the Korean sections below for setup; the Claude Desktop config example works the same in any language.
</details>

---

## 할 수 있는 일

| 도구 | 하는 일 |
|---|---|
| `list_stat_categories` | 분야(문화·예술·콘텐츠·관광·체육·종합 등)와 분야별 통계 목록 보기 |
| `browse_stat_tree` | 통계 → 분류 → 통계표로 한 단계씩 내려가며 보기 |
| `search_stat_tables` | 통계표를 이름으로 찾기 (예: "평일 여가시간") |
| `get_table_structure` | 통계표에 있는 연도·구분(예: 연령별)·항목(예: 영화관람) 목록 보기 |
| `get_table_data` | 원하는 연도·구분·항목만 골라 수치 받기 + **출처 블록** |
| `get_api_key_guide` | 인증키 상태 확인(시험 호출 포함), 키를 어디서 읽었는지와 발급·입력 방법 안내 |
| `load_local_files` | 데이터 폴더의 MDSS 원천데이터(항목정의서 + 데이터파일)를 로컬 DB에 적재 |
| `list_local_datasets` | 적재된 원천데이터 목록(조사·구분·연도·행 수·가중치 변수) |
| `describe_local_dataset` | 원천데이터의 변수와 코드표(항목정의서 내용) 보기 |
| `query_local_dataset` | 원천데이터 가중 집계: 분포(비율)·평균·합계, 최대 2개 변수로 나눠 보기, 코드명으로 거르기 |
| `kopis_*` (7개) | 공연과 공연 축제 찾기, 예매 순위, 공연·예매 통계, 공연장 정보 (KOPIS) |
| `kobis_*` (6개) | 영화 박스오피스, 영화·영화인·영화사 찾기 (KOBIS) |
| `tour_*` (4개) | 방한 외래관광객, 국민 해외관광객, 평균 체재일, 관광수지 (출입국관광통계) |
| `fiscal_*` (3개) | 예산·결산·세입·세출 등 재정 데이터셋 찾기와 조회 (열린재정) |
| `emp_*` (3개) | 시·군·구의 구인·구직, 고용보험, 실업급여 합계 (EIS 고용행정통계) |
| `tour_region_*`, `tour_spot_crowding`, `tour_related_spots` | 시도·시군구 방문자 수와 관광 수요 지표, 관광지 붐빔 예측, 연관 관광지 (한국관광공사) |
| `culture_facilities` | 박물관·미술관·도서관·문예회관 등 문화시설 (전국문화기반시설총람) |
| `library_*` (2개) | 작은도서관·학교·대학까지 전국 도서관 찾기, 서지 정보의 종류별 건수 (국립중앙도서관). 책 찾기는 기관이 제공하지 않음. 활용신청 필요 |
| `sports_fund` | 국민체육진흥기금 지원실적과 예산 |
| `airport_passengers` | 공항 시간대별 탑승객 (한국공항공사) |
| `holidays` | 공휴일, 달마다 쉬는 날 수, 연휴 (한국천문연구원, 2004~2028년). 활용신청 필요 |
| `weather_history` | 지난 날씨를 날·달·해마다 (기상청 관측소 97곳). 활용신청 필요 |
| `population_by_age` | 시도·시군구·읍면동의 성별·나이별 주민등록 인구 (행정안전부, 2022년 10월부터). 활용신청 필요 |
| `pension_workplaces` | 회사의 국민연금 가입자 수와 최근 12개월 흐름 (국민연금공단). 업종 전체는 볼 수 없음. 활용신청 필요 |
| `game_ratings` | 게임 등급분류 (게임물관리위원회, 인증키 없음) |
| `find_datasets` | **통합 찾기:** 어느 기관에 자료가 있는지 모를 때 한 번에 찾기 |
| `econ_*` (3개) | 한국은행 통계표 636개 찾기와 조회 (소비자물가, 소비자동향, 서비스업 생산 등) |
| `assembly_*` (3개) | 열린국회정보 자료 281개 찾기와 조회 (의원, 표결, 제안이유, 국회 보고서 등) |
| `bill_*` (2개) | 국회 의안 찾기와 심사 경과 (열린국회정보) |
| `minutes_*` (2개) | 국회 위원회·공청회·국정감사 회의록 찾기, PDF 링크 (열린국회정보). 발언 내용은 없음 |
| `council_*` (3개) | 지방의회(시·도, 시·군·구) 회의록 찾기와 발언 읽기, 조례안 등 의안과 처리 결과 (국회도서관 지방의정포털). 의원이 아닌 사람은 직책만 보여 줌 |
| `trade_by_country` | 품목(HS코드)별·국가별 월별 수출입 금액과 중량 (관세청). 물품만 집계 |
| `permit_*` (3개) | 공연장·박물관·관광숙박·여행업·게임·영화·출판·체육시설 등 195개 업종의 인허가 건수와 시설 찾기 (행정안전부). 업종마다 활용신청 필요 |
| `local_finance_*` (3개) | 시도·시군구의 예산·결산·축제경비·재정지표 등 146개 데이터셋 (지방재정365) |
| `subsidy_*` (3개) | 국고보조금 예산(부처·분야·사업별), 수행기관, 공모사업 (기획예산처, 공공데이터포털에서 활용신청) |
| `bid_*` (2개), `contract_search` | 나라장터 입찰공고 찾기, 한 공고의 낙찰 결과, 맺은 계약 찾기 (조달청). 문화·체육·관광 기관만 골라 볼 수 있음. 활용신청 필요 |
| `yearbook_scan_search` | 스캔본으로만 있는 옛 문예연감(지금은 2005년도판)을 글자 인식으로 옮긴 자료에서 기록 찾기. 틀린 글자가 있을 수 있고, 옮긴 엑셀을 직접 적재해야 함 |
| `yearbook_*` (3개) | 문예연감 편람으로 공연·전시·문학 단행본 건수와 개별 기록 찾기 (한국문화예술위원회, 2007~2024년). 편람을 직접 내려받아 적재해야 함 |
| `policy_news` | 정책브리핑 정책뉴스를 기간·부처·낱말로 찾기 (문화체육관광부) |
| `policy_docs` | 국내외 정책보고서를 낱말·분야·발행처·나라·연도로 찾기, 원문 주소 (국립세종도서관). 본문은 없음. 활용신청 필요 |
| `company_*` (2개) | 회사 찾기, 여러 기업의 연도별 매출·이익·부채 비교 (금융위원회). 기업기본정보와 기업 재무정보 활용신청 필요 |
| `transit_*` (2개) | 교통카드로 본 시군구 사이의 이동, 읍면동별 이용 인원 (국토교통부, 2024년부터). 최빈교통이용경로데이터와 대중교통 이용인원수 활용신청 필요. 관광객 수가 아님 |
| `list_sources_used` | 조회한 자료의 출처 목록 보기 |

모든 조회 도구는 읽기 전용이며 각 기관이 공개한 Open API만 호출합니다. 원천데이터 도구는 인터넷을 쓰지 않고 PC 안에서만 동작하며, **집계 결과만** 돌려줍니다(개별 응답은 돌려주지 않음).

### 이렇게 물어볼 수 있어요
- "문화셈터에 관광 쪽 통계는 뭐가 있어?"
- "2025년 20대 영화 관람률 알려줘"
- "평일 여가시간이 몇 년 동안 어떻게 바뀌었어?"
- "국내여행 경험률을 연령별로 비교해 줘"
- "2026년 부산 구·군별 축제 경비 비율 알려줘" (지방재정365)
- "2025년 문체부 국고보조사업을 큰 순서로 보여줘"
- "2015년부터 연극 공연 건수가 어떻게 변했어?" (문예연감)
- "관광 분야 일본 정책보고서 찾아줘" (국립세종도서관)
- "하이브, JYP, SM의 최근 5년 매출과 영업이익 비교해 줘" (금융위원회)
- "콘텐츠 분야 품목 코드북 보여줘", "2026년 상반기 음반물 수출을 나라별로 알려줘" (관세청)
- "강릉에 외지인이 가장 많이 온 요일은?" (한국관광공사)
- "시도별 공공도서관 수와 이용자를 견줘 줘" (문화기반시설총람)
- "반려동물 여행에 관한 자료가 어디어디 있어?" (통합 찾기)
- "소비자물가에서 오락·문화 물가만 최근 5년 보여 줘" (한국은행)
- "게임산업과 음악산업의 서비스 수출이 어떻게 변했어?" (한국은행)
- "서울에서 춘천으로 대중교통 이동이 얼마나 돼?" (국토교통부 교통카드)
- (원천데이터) "원천데이터 적재해 줘" → "공연시설 2024 데이터에서 시설유형별 운영주체 비율 보여줘"

---

## 어떤 방법으로 연결할까요?

| | PC에 설치 (`.mcpb`) | 커스텀 커넥터 |
|---|---|---|
| 쓸 수 있는 곳 | 그 PC의 Claude Desktop | claude.ai 웹·모바일·데스크톱 |
| 인증키 | 확장 설정 화면에 입력 | 내 PC의 `.env`에 넣고 내 서버에 배포 |
| 원천데이터 | 내 PC의 폴더에서 적재 | 내 PC에서 적재한 뒤 내 서버에 함께 배포 |
| 준비물 | 없음 | 본인 Google Cloud 계정 |
| 안내 | 바로 아래 [설치](#설치-windows-claude-desktop) | **[커스텀 커넥터로 연결하기](docs/custom_connector.md)** |

처음이라면 PC 설치를 권합니다. 커스텀 커넥터는 함께 쓰는 공용 주소가 없고, **각자 자기 서버를 만들어** 자기 키와 데이터를 넣는 방식입니다.

---

## 설치 (Windows, Claude Desktop)

1. [Releases](https://github.com/Bbanni750/mcst-research-mcp/releases/latest)에서 `.mcpb` 파일을 내려받습니다.
2. 파일을 두 번 눌러 <b>설치(Install)</b>를 누릅니다. 필요한 부품을 받느라 몇 분 걸릴 수 있습니다. 열리지 않으면 Claude Desktop의 설정 → 확장(Extensions) 화면에 끌어다 놓습니다.
3. 설정 칸에 쓸 기관의 인증키를 넣습니다. **필요한 것만** 넣으면 됩니다.
4. Claude Desktop을 완전히 종료했다가 다시 켭니다. "인증키 상태 확인해 줘"라고 물으면 잘 됐는지 알려 줍니다.

확인되지 않은 개발자라는 경고가 나올 수 있습니다. 개발자 서명이 없는 파일이라는 뜻입니다. 이 저장소의 Releases에서 받은 파일만 설치하세요.

### 인증키

키는 **각자 본인 이름으로** 무료 발급받습니다. 다른 사람과 나누지 마세요.

| 쓸 수 있는 자료 | 발급하는 곳 |
|---|---|
| 문화셈터 공표 통계표 | [문화셈터](https://stat.mcst.go.kr) 통계표 화면의 [Open API] 버튼 → 나온 주소 전체를 복사 |
| 공연 예매·공연장 | [KOPIS](https://www.kopis.or.kr) → 고객센터 → OPEN API |
| 영화 박스오피스·영화 정보 | [KOBIS Open API](https://www.kobis.or.kr/kobisopenapi/homepg/main/main.do) → 키 발급/관리 |
| 외래관광객·국민 해외관광객·관광수지 | [공공데이터포털](https://www.data.go.kr)에서 '한국문화관광연구원_출입국관광통계서비스_GW' 활용신청 |
| 품목별·국가별 수출입 | 공공데이터포털에서 [관세청_품목별 국가별 수출입실적(GW)](https://www.data.go.kr/data/15100475/openapi.do) 활용신청(키는 위와 같음, 신청은 따로. 이름이 비슷한 '국가별 수출입실적'이 아님) |
| 콘텐츠 분야 상품 수출입 | 위와 같은 신청 하나로 됨. 품목 코드북은 키 없이 봄 |
| 한국은행 통계, 콘텐츠 분야 서비스 무역 | [한국은행 Open API](https://ecos.bok.or.kr/api/) → 인증키 신청 |
| 예산·결산 등 재정 | [열린재정](https://www.openfiscaldata.go.kr) → OPEN API → 인증키 발급 |
| 시도·시군구 재정 | [지방재정365](https://www.lofin365.go.kr) 로그인 → 재정 데이터셋 → OpenApi의 인증키 신청 |
| 국고보조금 | 공공데이터포털에서 [기획예산처_국고보조금 정보](https://www.data.go.kr/data/15097584/openapi.do) 활용신청(키는 출입국관광통계와 같음) |
| 인허가 시설·업체 | 공공데이터포털에서 업종마다 활용신청. 필요한 업종의 신청 주소는 "인허가 업종 목록 보여줘"라고 물으면 나옴(키는 위와 같음) |
| 정책뉴스 | 공공데이터포털에서 [문화체육관광부_정책브리핑_정책뉴스_API](https://www.data.go.kr/data/15095335/openapi.do) 활용신청(키는 위와 같음) |
| 국회 의안·회의록과 그 밖의 국회 자료 | [열린국회정보](https://open.assembly.go.kr) → Open API → 인증키 발급 |
| 지방의회 회의록·의안 | [지방의정포털](https://clik.nanet.go.kr) 로그인 → Open API 이용신청(하루 1,000번) |
| 시·군·구 고용, 원천데이터 집계, 문예연감 | 필요 없음 |

---

## 다른 방법으로 설치 (설정 파일, Claude Code)

### 1. 준비물
1. **uv** — Python 프로그램을 설치·실행해 주는 도구입니다. ([설치 안내](https://docs.astral.sh/uv/getting-started/installation/))
   ```powershell
   winget install --id astral-sh.uv -e
   ```
2. **문화셈터 Open API 인증키** — 문화셈터에서 통계표 하나를 열고 **[Open API]** 버튼을 눌러 소속과 사용 목적을 입력하면 발급됩니다.
   - 화면에 만들어진 **URL을 통째로 붙여넣어도** 됩니다. 서버가 `ctfcnVl=` 뒤의 키 값만 골라 씁니다.
   - 원천데이터 집계만 쓸 거라면 키 없이도 됩니다.

### 2. Claude Desktop에 연결
1. Claude Desktop 설정 파일을 엽니다. (Claude Desktop → 설정 → 개발자 → 구성 편집)
   - Windows 일반 설치: `%APPDATA%\Claude\claude_desktop_config.json`
   - Windows Microsoft Store 설치: `%LOCALAPPDATA%\Claude-Data\claude_<패키지ID>\claude_desktop_config.json`
   - macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
2. `mcpServers`에 아래 항목을 추가합니다. 이미 다른 설정이 있으면 지우지 말고 이 항목만 더합니다.
   ```json
   {
     "mcpServers": {
       "mcst-stat": {
         "command": "uvx",
         "args": ["--from", "git+https://github.com/Bbanni750/mcst-research-mcp", "mcst-stat-mcp"],
         "env": {
           "MCST_API_KEY": "여기에_발급받은_키_또는_URL",
           "MCST_DATA_DIR": "C:\\Users\\내이름\\Documents\\mcst-data"
         }
       }
     }
   }
   ```
   - `MCST_DATA_DIR`은 원천데이터를 쓸 때만 필요합니다(비우면 `문서\mcst-data`).
   - 특정 버전에 고정하려면 주소 끝에 `@v0.14.0`처럼 버전을 붙입니다.
   - Windows에서 Claude Desktop이 `uvx`를 찾지 못하면 `command`에 전체 경로를 넣으세요. 경로는 PowerShell에서 `(Get-Command uvx).Source`로 확인할 수 있습니다(JSON 안에서는 `\`를 `\\`로 씁니다).
3. Claude Desktop을 **완전히 종료**(트레이 아이콘까지)했다가 다시 켭니다. 새 대화의 도구 목록에 `mcst-stat`이 보이면 연결된 것입니다.
4. "문화셈터 키 상태 확인해 줘"라고 물어 키가 정상인지 확인할 수 있습니다.

### Claude Code에서 쓰기
```powershell
claude mcp add mcst-stat -e MCST_API_KEY=여기에_발급받은_키 -- uvx --from git+https://github.com/Bbanni750/mcst-research-mcp mcst-stat-mcp
```

### 설정 값

| 환경변수 | 기본값 | 설명 |
|---|---|---|
| `MCST_API_KEY` | (통계표 도구에 필수) | 문화셈터 Open API 인증키 또는 발급 URL 전체 |
| `MCST_DATA_DIR` | `문서\mcst-data` | MDSS 원천데이터 폴더(Google Drive 같은 동기화 폴더도 가능) |
| `MCST_DB_PATH` | Windows `%LOCALAPPDATA%\mcst-stat-mcp\local.duckdb` | 원천데이터 로컬 DB. 동기화 폴더에 두지 마세요 |
| `MCST_CACHE_DIR` | Windows `%LOCALAPPDATA%\mcst-stat-mcp\cache`, 그 밖 `~/.cache/mcst-stat-mcp` | 통계표 응답 캐시 폴더 |
| `MCST_CACHE_TTL_DAYS` | `7` | 캐시 유지 기간(일) |

인증키는 로그, 오류 메시지, 캐시 파일에 남기지 않습니다.

---

## 원천데이터(MDSS) 로컬 집계

공표 통계표에 없는 교차분석(예: 시설유형 × 운영주체)은 MDSS 원천데이터로 할 수 있습니다.

원천데이터 파일은 이 저장소에 들어 있지 않습니다. 아래처럼 직접 내려받아 쓰세요.

1. 문화셈터 **자료 공유 > MDSS**에서 조사·연도를 고르고 **항목정의서**와 **데이터파일**을 내려받습니다(데이터파일은 간단한 요청서 작성 후 다운로드).
2. 두 파일을 데이터 폴더(기본 `문서\mcst-data`, `MCST_DATA_DIR`로 바꿀 수 있음)에 그대로 넣습니다. 조사마다 하위 폴더를 만들어도 됩니다. 파일 이름은 바꾸지 않는 것이 좋습니다.
   - `…_항목정의서.xlsx`와 `…_데이터.txt`처럼 이름 앞부분이 같으면 한 쌍으로 묶습니다.
   - 이름이 다르더라도(예: `…_공연장.txt`) 한 폴더에 항목정의서 1개와 데이터파일 1개만 있으면 묶고 알려 줍니다.
   - 옛 파일(`….xlsx_1622096664871.upload`)도 그대로 넣으면 됩니다.
3. Claude에게 "원천데이터 적재해 줘"라고 하면 `load_local_files`가 DB에 올립니다. 이미 올린 파일은 바뀌지 않았으면 건너뜁니다.
4. "○○ 데이터에서 성별·연령대별 △△ 비율 보여줘"처럼 물으면 `describe_local_dataset`으로 변수를 확인하고 `query_local_dataset`으로 집계합니다.

- **가중치:** 항목명이 '가중치'인 변수를 자동으로 찾아 가중 비율·평균을 냅니다. `n`은 비가중 응답자 수이고, n이 30 미만인 집단은 `small_sample`로 표시합니다.
- **코드표:** 항목정의서의 코드 시트('코드'·'코드정의서')를 읽어 숫자 코드를 "연극·뮤지컬…" 같은 이름으로 바꿔 보여 줍니다.
- **특수 코드:** 평균·합계에서는 항목정의서에 적힌 특수값(예: 999=무응답)을 자동으로 뺍니다. 분포에서 빼려면 `exclude_codes`(예: '모름')를 씁니다.
- **데이터별 주의사항:** 데이터 폴더의 `주의사항.xlsx`(열: `데이터셋 | 변수 | 주의 문구 | 근거`)에 적은 내용을 적재할 때 DB에 담아, 목록·변수 설명·집계 결과의 `cautions`로 함께 보여 줍니다. 엑셀에서 고친 뒤 다시 적재하면 바뀝니다.
- **공표값과의 관계:** 공연예술조사 공연단체(2024) 장르별 분포는 로컬 가중 집계가 공표 통계표와 일치함을 확인했습니다. 다만 조사마다 무응답·반올림 처리가 달라 값이 조금 다를 수 있으니, 보고서에는 공표값(`get_table_data`)을 우선 쓰세요.
- **데이터 보호:** 원천데이터는 PC(또는 본인 동기화 폴더) 밖으로 보내지 않고, 도구는 집계 결과만 돌려줍니다. 단, [커스텀 커넥터](docs/custom_connector.md)를 만들면 적재한 DB가 본인 Google Cloud 서버에 올라갑니다. 이용 조건은 아래 [라이선스](#라이선스)를 보세요.

---

## 문예연감 편람 적재

`yearbook_*` 도구는 한국문화예술위원회 『문예연감』의 연도별 편람(엑셀)을 내 PC에서 읽어 씁니다. **편람 파일과 만들어진 DB는 이 저장소에 들어 있지 않습니다.**

1. [문예연감 누리집](https://www.arko.or.kr/yearbook/)에서 연도별 편람(엑셀)을 내려받아 한 폴더에 둡니다. 압축을 푼 폴더 이름의 `(2024년도판)` 같은 대상 연도 표시를 그대로 둡니다.
2. 소스로 설치한 폴더에서 `uv run python scripts/load_yearbook.py "편람 폴더 경로"`를 실행합니다.
3. 원천데이터 DB와 같은 폴더에 `yearbook.duckdb`가 생깁니다. `MCST_DB_PATH`를 정해 두었다면 그 폴더에 만들어집니다.

`yearbook_scan_search`는 스캔본으로만 있는 옛 문예연감을 글자 인식으로 옮긴 엑셀을 씁니다. `uv run python scripts/load_yearbook_scan.py "엑셀 파일"`을 실행하면 `yearbook_scan.duckdb`가 따로 생깁니다. 파일 이름에 `2005년도판`처럼 해가 있어야 하고, 엑셀을 고친 뒤 다시 실행하면 그 해만 새로 바뀝니다. 이 자료도 저장소에 들어 있지 않습니다.

2010~2024년의 분야별·공연 장르별 건수가 보고서의 공식 건수와 일치함을 확인했습니다. 2014년까지와 2015년부터는 조사 방식이 달라 이어서 비교하면 안 됩니다.

---

## 출처 표시

자료를 돌려주는 도구는 항상 출처를 함께 돌려주며, AI가 글 끝에 '활용 데이터' 목록을 쓰도록 지시합니다.

- **자료 번호:** 결과마다 `[자료 1]`처럼 번호와 붙여 넣을 출처 문구(기관·자료명·조회 조건·조회 시각·링크)가 붙습니다.
- **빠진 출처 대조:** "사용한 자료 목록 보여줘"라고 하면 프로그램을 켠 뒤 조회한 자료를 모두 보여 줍니다. 기록은 PC의 메모리에만 있고 프로그램을 끄면 지워집니다.
- **한계:** AI가 쓰는 최종 문장까지 강제할 수는 없습니다. 글을 쓰기 전에 위 목록과 한 번 대조하세요.

- **공표 통계표(`get_table_data`):** 통계명(예: 국민여가활동조사), 통계표 이름과 ID(`STBL-…`), 기준연도, 문화셈터 통계표 화면 링크, `출처: 문화체육관광부 문화셈터(https://stat.mcst.go.kr)`, 이용 조건 안내
- **원천데이터(`query_local_dataset`):** 조사·구분·연도·파일 이름, "공표값이 아니라 PC에서 집계한 값"이라는 안내, MDSS 출처

수치를 보고서 등에 쓸 때는 반드시 문화셈터 원 화면에서 한 번 더 확인하고, 문화셈터가 정한 이용 조건에 따라 출처를 밝혀 주세요.

> **공공누리 유형에 대해:** 문화셈터는 통계표마다 공공누리 유형을 밝히지 않으며, 공공데이터포털에 등록된 같은 조사의 자료도 제1유형(출처표시)인 것과 제4유형(출처표시·상업적 이용금지·변경금지)인 것이 섞여 있습니다. 그래서 이 도구는 유형을 단정하지 않습니다. 상업적으로 쓰거나 가공해서 다시 배포하려면 해당 자료의 이용 조건을 먼저 확인하세요.

## 알려진 한계

- **단위가 없습니다.** Open API 응답에는 단위(%, 명, 시간, 천회 등)가 들어 있지 않아 AI가 통계표 이름으로 판단합니다. 단위가 중요하면 통계표 화면 링크에서 확인하세요.
- **같은 지표가 여러 조사에 있을 수 있습니다.** 예를 들어 '영화 관람률'은 국민여가활동조사와 국민문화예술활동조사에 모두 있고, 조사 방식이 달라 값도 다릅니다. 답변의 출처에서 어느 조사의 값인지 확인하세요.
- **표마다 구분이 다릅니다.** 어떤 표에는 '17개 시도별'이 있고 어떤 표에는 없습니다. 없는 구분을 요청하면 쓸 수 있는 구분 목록을 안내합니다.
- 주제별통계(`statsType=01`)만 다룹니다. 지표통계는 다루지 않습니다.
- MDSS 원천데이터는 사용자가 직접 내려받은 파일만 다룹니다. MDSS Open API는 쓰지 않습니다(이용 조건 확인 전).
- 항목정의서 서식이 조사·연도마다 달라 자동 해석이 실패할 수 있습니다. 실제 파일 195개 데이터셋을 읽어 보았지만, 공표값과 대조한 것은 일부 조사뿐입니다. 실패하면 `load_local_files` 결과의 message에 이유가 나옵니다.
- 항목정의서의 참고표 시트(예: '규모1 = 5명 미만' 같은 기준표)는 아직 보여 주지 않습니다.
- 통계표 응답은 최대 7일 캐시되므로, 문화셈터에 막 갱신된 자료는 늦게 반영될 수 있습니다.
- **지방재정365:** 분야코드처럼 기관 서버가 오류 없이 무시하는 조건이 있어, 도구가 받은 뒤 다시 거릅니다. 이름이 비슷해도 시도 본청만 담긴 데이터셋이 있으니 지방 전체 합계를 낼 때는 자치단체 목록을 확인하세요.
- **국고보조금:** 원자료의 예산에는 달마다 같은 줄이 겹쳐 있어(2017~2025년은 12번) 겹친 횟수로 나눕니다. 진행 중인 해는 어림값이며, 기관의 발표 값과 대조한 것은 아닙니다.
- 한 번에 돌려주는 수치는 최대 500칸(원천데이터 결과는 500행)입니다. 넘으면 범위를 좁히도록 안내합니다.

## 호출 예절

- 같은 요청은 캐시(파일 + 메모리)로 다시 쓰고, 실제 호출 사이에 0.5초 이상 간격을 둡니다.
- 통계표 검색은 사용자가 정한 범위 안에서만 하며, 한 번 검색에 목록 호출을 최대 40번으로 제한합니다.
- 전체 데이터를 한 번에 내려받는 기능은 만들지 않습니다.

## (시범) 원격 서버로 원천데이터 집계 제공하기 — 운영자용

운영자가 자기 PC나 서버에 적재한 원천데이터를, 다른 연구자가 **설치 없이** Claude 커넥터로 집계해 볼 수 있게 하는 기능입니다. 원천데이터 파일은 넘어가지 않고 **집계 결과만** 나갑니다.

```powershell
mcst-stat-mcp load                       # 데이터 폴더(MCST_DATA_DIR)의 파일을 DB에 적재
mcst-stat-mcp new-secret                 # 비밀 주소 값 만들기(다른 사람에게 알려 줄 주소의 일부)
$env:MCST_REMOTE_SECRET = "<위에서 만든 값>"
mcst-stat-mcp serve --port 8000          # http://127.0.0.1:8000/mcp/<비밀 값> 으로 열림
```

- **노출 도구:** `list_remote_datasets`, `describe_remote_dataset`, `query_remote_dataset`뿐입니다. 통계표 조회(운영자의 인증키를 모두가 쓰게 되므로)와 적재 도구는 원격에 넣지 않았습니다.
- **보호:** 응답자 수가 5 미만인 칸은 값과 응답자 수를 숨기고(`--min-cell`로 조정), 최솟값·최댓값(개별 응답 값)과 운영자 PC 경로는 돌려주지 않습니다.
- **외부 공개:** 터널이나 도메인으로 밖에 열 때는 `--allowed-host <주소>`를 함께 주고, **비밀 주소 없이는 시작하지 않습니다.** 비밀 주소는 아는 사람 누구나 쓸 수 있는 시범용 방식이니 소수의 연구자에게만 알려 주세요. 접속 기록에는 비밀 주소가 남지 않게 했습니다.
- 서버가 켜져 있어야 연구자가 쓸 수 있습니다. 원천데이터의 이용 조건(작성기관·다운로드 화면)은 운영자가 확인해야 합니다.

## (시범) 내 모바일·웹에서 쓰기 — 개인 전용 원격 서버(Google Cloud Run)

PC에 설치한 로컬 서버는 Claude 데스크톱에서만 보입니다. 같은 도구를 claude.ai 웹·모바일 앱에서도 쓰려면, **본인 전용** 원격 서버를 Cloud Run에 올리고 claude.ai에 사용자 지정 커넥터로 등록합니다.

```powershell
gcloud init                                                    # 처음 한 번(Google Cloud CLI 설치 후)
uv run --no-project --python 3.14 scripts\deploy_cloudrun.py   # 빌드·배포·연결 시험, 커넥터 주소를 클립보드에 복사
```

- 도구는 로컬과 같고 적재(`load_local_files`)만 없습니다. 원천데이터는 배포할 때 PC의 DB를 함께 올립니다.
- 인증키는 PC에서 찾아 Cloud Run 환경변수로만 넣고, 화면·이미지에 남기지 않습니다.
- **커넥터 주소(비밀 값 포함)는 다른 사람과 나누지 마세요.** 인증키를 나눠 쓰는 것과 같습니다. 다른 사람에게는 위의 원천데이터 집계 서버(`--tools data`)를 엽니다.
- 처음부터 따라 하기(인증키·원천데이터 넣는 법 포함): [docs/custom_connector.md](docs/custom_connector.md)
- 배포 옵션·비용·보안·문제 해결: [docs/cloudrun_deploy.md](docs/cloudrun_deploy.md)

## 이용 전 확인 (면책)

> 이 도구는 비공식 도구이며, 결과의 정확성·완전성을 보증하지 않습니다. 수치와 내용은 이용자가 원자료에서 직접 확인해야 하며, 이용 결과에 대한 책임은 이용자에게 있습니다. 제작자는 관련 법령이 허용하는 범위에서 책임을 지지 않습니다.

- 이 프로그램은 문화체육관광부를 비롯한 자료 제공 기관과 무관한 개인 프로젝트이며, 어떠한 보증도 하지 않습니다([LICENSE](LICENSE)).
- 공표 통계표 수치의 정확성과 최신성은 원 자료인 문화셈터를 따릅니다. 이 프로그램은 Open API 응답을 그대로 옮기되, 표시 형식(소수점 등)만 정리합니다. 원천데이터 집계값은 이 프로그램이 PC에서 계산한 값이며 공표값이 아닙니다.
- 문화셈터에는 Open API 전용 이용약관이 게시되어 있지 않습니다. 이용 조건에 맞지 않는 사항이 확인되면 수정하거나 공개를 중단합니다. 이용조건·업데이트 문의는 **강용수 (kys@kcti.re.kr)**, 오류 제보는 [Issues](https://github.com/Bbanni750/mcst-research-mcp/issues)로 알려 주세요.

## 라이선스

- **코드**: [MIT](LICENSE)
- **MDSS 원천데이터**: 문화셈터 다운로드 화면의 이용안내(2026-12-22 확인)는 "무료이용 가능 / 상업적·비상업적 이용 가능 / 출처표시"입니다. 쓰거나 나눌 때 `출처: 문화체육관광부 문화셈터 MDSS, 조사명, 연도`를 밝히고, 응답자를 알아내려는 시도는 하지 마세요. 파일은 이 저장소에 넣지 않습니다.
- **문예연감 편람**: 공공누리 제2유형(출처표시, **상업적 이용금지**)입니다. 편람으로 만든 결과도 비상업적으로만 쓰고 출처를 밝히세요. 이 저장소에는 확인용으로 보고서의 공식 건수표(2010~2024년)만 들어 있습니다.
- **공표 통계표 데이터**: 이 저장소에는 포함되어 있지 않습니다. 이 프로그램으로 받은 통계 데이터의 권리는 각 작성기관에 있으며, 문화셈터 저작권정책과 각 자료의 공공누리 표시를 따릅니다(자료마다 유형이 다를 수 있음).

이용조건·업데이트 문의: **강용수 (kys@kcti.re.kr)**

변경 기록은 [CHANGELOG.md](CHANGELOG.md)에 있습니다.

---

## 개발자용

### 소스로 실행·테스트
```powershell
git clone https://github.com/Bbanni750/mcst-research-mcp
cd mcst-research-mcp
Copy-Item .env.example .env   # 키를 채워 넣기 (.env는 git에 올라가지 않음)
uv sync
uv run pytest                 # 인터넷 없이 도는 테스트
uv run pytest -m live         # 실제 문화셈터 API를 호출하는 테스트 (키 필요)
```

```
src/mcst_stat_mcp/
├─ server.py   MCP 서버와 문화셈터·원천데이터 도구
├─ remote.py   (시범) 원격 HTTP 서버 — 원천데이터 집계만(data) / 운영자 본인 전용 전체 도구(full)
├─ client.py   Open API 호출 (오류 판정, 호출 간격, 재시도, 키 보호)
├─ cache.py    응답 캐시
├─ config.py   설정 읽기 (키 URL 붙여넣기, 키 출처)
├─ tree.py     분류 트리·경로 기억
├─ search.py   통계표 이름 검색
├─ table.py    수치 응답 해석·필터
├─ source.py   출처 블록·화면 링크
└─ local/      MDSS 원천데이터: files(찾기·짝짓기) · codebook(항목정의서) · datafile(txt 해석) · store(DuckDB 적재·집계)
docs/          API 탐색 노트, 커스텀 커넥터 안내, Cloud Run 안내, 사용안내 틀
scripts/       setup-dev.ps1 (동기화 폴더의 코드 + 로컬 가상환경 설치), deploy_cloudrun.py (개인 전용 원격 배포)
deploy/        cloudrun/Dockerfile (개인 전용 원격 서버 이미지)
manifest.json  .mcpb 확장 설치 정보
```

테스트에 쓰는 통계표와 MDSS 파일은 구조만 흉내 낸 가짜 데이터입니다(`tests/local_fixtures.py`, `tests/test_local_realformat.py`). 저장소에는 실제 통계 데이터를 넣지 않습니다.

### 개발 중인 체크아웃을 Claude Desktop에 연결할 때 (Windows)
`uv run`은 실행할 때마다 가상환경을 동기화합니다. 그런데 Windows에서는 직전 서버 프로세스가 `.venv\Scripts\mcst-stat-mcp.exe`를 아직 쓰고 있으면 이 파일을 지우지 못해 `os error 32`로 연결이 끊길 수 있습니다. 개발용 연결에는 `--no-sync`를 쓰세요.

```json
"mcst-stat": {
  "command": "C:\\...\\uv.exe",
  "args": ["run", "--no-sync", "--quiet", "--directory", "C:\\path\\to\\mcst-stat-mcp", "mcst-stat-mcp"],
  "env": { "PYTHONUTF8": "1" }
}
```

- `pyproject.toml`이나 의존성을 바꾼 뒤에는 **Claude에서 이 커넥터를 끈 상태로** 터미널에서 `uv sync`를 실행하세요.
- 서버가 멈춘 채 남아 있으면 아래 명령으로 정리한 뒤 커넥터를 다시 켜세요.
  ```powershell
  Get-Process | Where-Object { $_.Path -like 'C:\path\to\mcst-stat-mcp\.venv\*' } | Stop-Process -Force
  ```
- `uvx --from git+…`로 설치해 쓰는 일반 사용자에게는 해당하지 않습니다(별도 환경에 설치됨).

### 코드를 동기화 폴더(Google Drive 등)에 둘 때
코드는 동기화 폴더에 두고 여러 PC에서 같이 쓰되, **가상환경(.venv)과 DB는 PC마다 로컬에** 만듭니다. 동기화 폴더에 `.venv`(파일 수천 개)나 DB를 두면 동기화가 계속 돌고, 실행 중 파일이 잠겨 오류가 날 수 있습니다.

1. 이 PC에 **uv**를 설치합니다: `winget install --id astral-sh.uv -e`
2. PowerShell에서 프로젝트 폴더로 가서 설치 스크립트를 실행합니다.
   ```powershell
   cd "<동기화 폴더>\mcst-stat-mcp-v2"
   powershell -ExecutionPolicy Bypass -File scripts\setup-dev.ps1 -Test
   ```
   - 가상환경: `%LOCALAPPDATA%\mcst-stat-mcp-v2\.venv`
   - 원천데이터 폴더: 기본은 코드 폴더 옆 `mcst-data` (`-DataDir "경로"`로 바꿀 수 있음)
3. 스크립트가 마지막에 보여 주는 설정을 `claude_desktop_config.json`의 `mcpServers`에 더하고, `MCST_API_KEY`에 키나 발급 URL을 넣습니다.
4. Claude Desktop을 완전히 종료했다가 다시 켭니다.

다른 PC에서는 2~4단계만 다시 하면 됩니다(동기화 프로그램이 같은 계정으로 로그인되어 있어야 함).
터미널에서 직접 `uv run`할 때는 먼저 `$env:UV_PROJECT_ENVIRONMENT="$env:LOCALAPPDATA\mcst-stat-mcp-v2\.venv"`를 설정하세요. 안 하면 동기화 폴더에 .venv가 생깁니다.

### 배포 폴더 만들기(운영자)
`python scripts/build_dist.py`를 실행하면 옆 폴더 `mcst-stat-배포`에 설치 파일(`.mcpb`), 데이터 파일(`.duckdb`), `사용안내.html`이 만들어집니다. 프로그램만 고쳤으면 `--only app`, 데이터만 늘었으면 `--only data`를 붙입니다. 이 폴더는 저장소에 커밋하지 않습니다.

