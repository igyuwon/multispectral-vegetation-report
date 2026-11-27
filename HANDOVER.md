# 인수인계 문서

다분광 보고서 시스템을 넘겨받는 사람을 위한 운영 문서다. 프로젝트가 무엇을 하는지는 [README.md](README.md)에 있고,
여기에는 **어디서 무엇이 돌고 있는지, 5번 서버와 어떻게 통신하는지, 무엇이 아직 안 끝났는지**를 적는다.

이 문서의 사실은 모두 2026-11-19에 두 서버에서 직접 확인한 것이다. 확인하지 못한 것은 그렇다고 적었다.

## 0. 먼저 알아야 할 것

지금 조치가 필요한 것이 세 가지 있다. 자세한 내용은 [7절](#7-알려진-문제와-남은-일)에 있다.

1. **5번 서버가 13번 서버를 옛 IP로 부르고 있다.** 5번의 설정은 `http://192.168.50.245:18081`인데 13번 서버는 현재
   `192.168.50.244`다(DHCP로 바뀜). 다음 업로드가 들어오면 지수 TIF는 만들어지지만 보고서는 만들어지지 않는다.
2. **자동 감시 경로로 만든 보고서는 날짜가 `260918`처럼 찍힌다.** 5번 watcher가 날짜를 YYMMDD로 보내고 13번이 그대로 쓴다.
3. **운영 중인 코드 일부가 커밋되지 않았다.** `src/utils/build_pdf.py` 수정분과 `start_report_api.sh`.

## 1. 전체 흐름

드론 원본이 NAS에 올라오면 5번 서버가 지수 TIF를 만들고, 13번 서버(이 저장소)에 보고서를 요청한다.

```
드론 원본 업로드
  nas4 …/spectral_original/<기관코드>/<연도>/DJI_<날짜시각>_<순번>_NIKI-<사이트>/
        │
        │ 5번 서버 watch_uploads.py 가 새 폴더를 감지, 업로드가 멈출 때까지 대기
        ▼
5번 서버: ODM(docker)으로 정사영상 → 지수 TIF 6종
  nas3 …/spectral_result/<기관코드>/<연도>/<YYMMDD>/{NDVI,GNDVI,NDRE,LCI,OSAVI,NDWI}_<사이트>.tif
        │
        │ POST http://<13번>:18081/reports   (헤더 X-Api-Key)
        ▼
13번 서버 report_api.py: 농장 API에서 구역 폴리곤 조회 → 구역별 지수 통계 → 한·일 PDF
  같은 날짜 폴더에 <날짜>_REPORT_<사이트>_KO.pdf, …_JP.pdf 저장
        │
        │ 응답 {status, pdfRelativePaths, pdfRelativePath}
        ▼
5번 서버: 결과를 로그에 남김 (vms-back이 API로 요청한 건이면 vms-back에 콜백)
```

두 서버는 파일을 주고받지 않는다. 같은 NAS(nas3)를 마운트해 두고 **경로만** 주고받는다. 그래서 두 서버의
`spectral_result` 경로가 같아야 한다.

## 2. 서버, 계정, 경로

| | 13번 서버 (보고서) | 5번 서버 (지수 추출) |
|---|---|---|
| 호스트명 | `deepvisions-System-Product-Name` | `server05-x570-aorus-pro` |
| 내부 IP | `192.168.50.244` (DHCP, 2026-10-26에는 `.245`) | `192.168.50.14` |
| 접속 | 사내망에서 직접 | `ssh -p 2051 <계정>@deepvisions.co.kr` |
| 실행 계정 | `kevin` | `deepvisions` |
| 코드 위치 | `/home/kevin/multispectral` (이 저장소) | `/home/deepvisions/open_drone_map_api` (git 저장소 아님) |
| 상주 프로세스 | `uvicorn report_api:api`, 포트 18081 | `python watch_uploads.py` (포트 없음) |
| 재부팅 시 자동 기동 | `kevin` crontab `@reboot` → `start_report_api.sh` | `deepvisions` crontab `@reboot` → `start_watcher.sh` |
| 설정·키 파일 | `.api_keys` (권한 600, git 제외) | `.env.watcher` (권한 600) |
| 로그 | `report_api.log` | `logs/watcher.log`, `logs/watcher.nohup.out`, `logs/api_server.log` |
| Python | conda 환경 `multispec` (3.12, [requirements.txt](requirements.txt)) | `/home/deepvisions/anaconda3/bin/python` |

공용 자원:

| 자원 | 위치 | 비고 |
|---|---|---|
| 결과 저장소 (nas3) | `192.168.50.120:/volume1/deep_nas_3` → `/mnt/nas3` | 두 서버 모두 마운트. TIF와 PDF가 여기 쌓인다 |
| 원본 저장소 (nas4) | `192.168.50.64:/volume1/deep_nas_4` → `/mnt/nas4` | 5번만 사용. 드론 원본이 올라오는 곳 |
| 결과 루트 | `/mnt/nas3/Datasets_modified/vms/multispectral/spectral_result` | 하위에 `Z9FI40`, `NQ0NFE`, `TEST` |
| 원본 루트 | `/mnt/nas4/Datasets_modified/vms/multispectral/spectral_original` | |
| 농장 API | `http://192.168.50.116:8092/internal/test/farm-areas?publicOrgCode=…` | 헤더 `X-Api-Key: <FARM_API_KEY>` |

5번 서버에서 `kevin` 계정은 사실상 읽기 전용이다. docker 권한이 없고 `logs/`에 쓸 수 없으며 `.env.watcher`도 읽지 못한다.
watcher를 띄우거나 설정을 바꾸려면 `deepvisions` 계정이 필요하다.

## 3. 5번 → 13번 통신 규격

### 요청

```
POST http://<13번 IP>:18081/reports
Content-Type: application/json
X-Api-Key: <REPORT_API_KEY>
```

| 필드 | 필수 | 내용 | 5번이 실제로 보내는 값 |
|---|---|---|---|
| `externalJobId` | O | 로그 추적용 ID | watcher는 `watch-<16자리>`, API 경로는 `ext-<16자리>` |
| `canonical` | O | 결과 루트 기준 날짜 폴더 | `NQ0NFE/2026/260918` (사이트 없음) |
| `site` | | 사이트 문자. TIF 파일명 접미사와 맞춘다 | `A`, `B` |
| `orgCode` | | 기관 코드. **13번은 받기만 하고 쓰지 않는다** | `NQ0NFE` |
| `captureDate` | | 보고서에 찍히는 분석 기준일, PDF 파일명 앞부분 | watcher는 `260918`, API 경로는 vms-back이 준 값 그대로 |

`captureDate`를 생략하면 13번이 폴더명에서 날짜를 뽑아 `YYYY-MM-DD`로 만든다.

### 응답

HTTP 상태는 키가 틀렸을 때만 401이고, 나머지는 보고서 생성에 실패해도 **200**이다. 성패는 `status`로 본다.

```json
{
  "status": "SUCCEEDED",
  "pdfRelativePaths": {
    "ko": "NQ0NFE/2026/260918/260918_REPORT_A_KO.pdf",
    "jp": "NQ0NFE/2026/260918/260918_REPORT_A_JP.pdf"
  },
  "pdfRelativePath": "NQ0NFE/2026/260918/260918_REPORT_A_KO.pdf"
}
```

```json
{"status": "FAILED", "errorMessage": "TIF 폴더 없음: /mnt/nas3/…"}
```

경로는 결과 루트 기준 상대 경로다. 5번은 `pdfRelativePath`(한국어) 하나만 읽고 `pdfRelativePaths`는 쓰지 않는다.
그래서 vms-back 콜백에도 한국어 PDF만 실린다.

### 동작 특성

- **동기 처리**다. 요청을 받은 연결을 잡은 채 보고서를 만들고 끝나면 응답한다. 2026-10-26 기록으로 한 건에
  1분 30초에서 8분쯤 걸렸고, 여러 건이 겹치면 더 길어진다.
- 동시 요청을 받을 수 있다. 같은 PDF를 다시 요청하면 덮어쓴다.
- 타임아웃은 5번의 HTTP 대기가 6000초(`REPORT_TIMEOUT_SEC`, 5번 환경변수), 13번 내부 제한이 10000초다.
- 키는 양쪽이 같은 값을 가져야 한다. 13번은 `.api_keys`의 `REPORT_API_KEY`, 5번은 `.env.watcher`의
  `REPORT_API_KEY`다. 현재 두 값이 일치한다.

### 5번의 진입 경로 두 가지

| | 자동 감시 (현재 운영) | API (현재 꺼져 있음) |
|---|---|---|
| 파일 | `watch_uploads.py` | `spectrum_extraction_api_report.py` |
| 시작 조건 | 원본 루트에 `DJI_…_NIKI-<사이트>` 폴더가 생김 | vms-back이 `POST :18080/spectrum/extractions` |
| 13번 호출 | 같은 `_request_report()` 함수를 쓴다 | 〃 |
| vms-back 콜백 | 보내지 않는다 (jobId·callbackUrl이 없음) | 요청의 `callbackUrl`로 보낸다 |

콜백 본문은 `utils/callback.py`가 만든다. 이 파일은 이 저장소의 [src/utils/callback.py](src/utils/callback.py)와 5번의
`utils/callback.py`가 같은 내용이다. 13번은 그중 `to_relative_path()`만 쓴다. 고칠 때는 양쪽을 함께 고친다.

5번 폴더에는 이름이 비슷한 파일이 많다. 실제로 쓰이는 것은 `watch_uploads.py`, `spectrum_extraction_api_report.py`,
`odm_processor_test.py`(이름과 달리 운영용), `utils/callback.py`, `start_watcher.sh`다. 5번의 `README.md`는 옛 내용이다.

## 4. 운영

### 13번 서버 (보고서 API)

```bash
ss -ltnp | grep ':18081 '                      # 떠 있는지
curl http://127.0.0.1:18081/health             # {"status":"ok"}
tail -f /home/kevin/multispectral/report_api.log

/home/kevin/multispectral/start_report_api.sh  # 기동. 이미 떠 있으면 아무것도 하지 않는다
pgrep -af 'uvicorn report_api'                 # 중지할 때: PID를 확인한 뒤 kill <PID>
```

- `--reload` 없이 띄우므로 코드를 고치면 중지 후 다시 기동해야 반영된다.
- `start_report_api.sh`는 nas3이 마운트될 때까지 최대 5분 기다린 뒤 띄운다.
- 스크립트 안에 `/home/kevin/multispectral`, `/home/kevin/anaconda3/envs/multispec` 경로가 박혀 있다. 다른 계정이나
  위치로 옮기면 스크립트와 crontab을 함께 고친다.
- `report_api.log`는 로테이션이 없다. 계속 커진다.
- 농장 API 응답은 `src/cache/`에 24시간 캐시된다. 구역이 바뀌었는데 반영이 안 되면 캐시 파일을 지운다.

### 5번 서버 (watcher)

```bash
ssh -p 2051 deepvisions@deepvisions.co.kr
pgrep -af watch_uploads.py                               # 떠 있는지
tail -f /home/deepvisions/open_drone_map_api/logs/watcher.log

/home/deepvisions/open_drone_map_api/start_watcher.sh    # 기동. 이미 떠 있으면 아무것도 하지 않는다
```

- `start_watcher.sh`는 nas4·nas3 마운트와 docker가 올라올 때까지 기다린 뒤 `.env.watcher`를 읽어 띄운다.
- `.env.watcher`에는 `REPORT_API_KEY`, `SPECTRUM_ORIGINAL_ROOT`(nas4 원본 루트), `REPORT_API_URL`(13번 주소)이 있다.
  **값을 바꾸면 watcher를 다시 띄워야 한다.** 환경변수는 기동할 때만 읽는다.
- `SPECTRUM_ORIGINAL_ROOT`를 빼면 코드 기본값인 nas3을 감시하게 되어 업로드를 못 잡는다. 실제 업로드는 nas4로 들어온다.
- 처리 상태는 업로드 폴더 안의 마커 파일로 기억한다. `.odm_processed`가 있으면 건너뛴다. 다시 처리하려면 마커를 지우고
  watcher를 재기동한다(기동할 때 마커 없는 폴더를 모두 훑는다).
- 13번이 먼저 떠 있어야 한다. 순서가 바뀌면 그 사이 들어온 건은 보고서 없이 처리 완료로 표시된다([7절 4번](#7-알려진-문제와-남은-일)).

## 5. 통신 점검

아래 세 단계로 위에서부터 확인한다. 1·2번은 파일을 만들지 않으므로 언제든 돌려도 된다.

```bash
# 1) 5번에서 13번이 보이는가 → {"status":"ok"}
curl -m 5 http://<13번 IP>:18081/health

# 2) 키와 NAS 경로가 맞는가 → 200 과 "TIF 폴더 없음" 이 오면 정상. 401 이면 키 불일치
curl -m 10 -X POST http://<13번 IP>:18081/reports \
  -H 'Content-Type: application/json' -H "X-Api-Key: $REPORT_API_KEY" \
  -d '{"externalJobId":"check","canonical":"__check__"}'

# 3) 실제 보고서 생성. 그 날짜 폴더의 PDF를 덮어쓴다
curl -m 900 -X POST http://<13번 IP>:18081/reports \
  -H 'Content-Type: application/json' -H "X-Api-Key: $REPORT_API_KEY" \
  -d '{"externalJobId":"manual-260918_A","canonical":"NQ0NFE/2026/260918","site":"A","captureDate":"2026-09-18"}'
```

2026-11-19 확인 결과: 5번에서 `.244`로 1번 정상, `.245`로는 응답 없음. 13번에서 2번 정상(키 없이 401, 키 넣고 200 +
"TIF 폴더 없음"). 3번은 기존 PDF를 덮어쓰므로 돌리지 않았다. 마지막 실제 성공은 2026-10-26의 12건이다.

3번은 **빠진 보고서를 수동으로 다시 만드는 방법**이기도 하다. `captureDate`를 `YYYY-MM-DD`로 주면 날짜가 제대로 찍힌다.

vms-back 콜백 본문을 눈으로 보려면 13번에서 `python src/dummy_callback_server.py`(포트 19999)를 띄우고, 5번 API에 요청할 때
`callbackUrl`을 이 서버로 준다.

## 6. 장애 대응

5번 `logs/watcher.log`의 "보고서 결과" 줄과 13번 `report_api.log`의 `[<externalJobId>]` 줄을 같은 ID로 맞춰 본다.

| 증상 | 원인 | 조치 |
|---|---|---|
| 5번 로그 `Report service unreachable` | 13번이 꺼졌거나 `REPORT_API_URL`이 틀림 | 5절 1번으로 확인. 13번 기동 또는 주소 수정 |
| 5번 로그 `Report service returned HTTP 401` | 양쪽 `REPORT_API_KEY` 불일치 | 두 파일의 값을 맞춘다 |
| `TIF 폴더 없음` | 13번에 nas3이 마운트 안 됐거나 결과 루트가 다름 | `ls /mnt/nas3/…/spectral_result` 확인 |
| `TIF 파일 없음` | 그 사이트의 `<지수>_<사이트>.tif`가 없음 | 5번 ODM 결과 확인 |
| `TIF 영역과 겹치는 농장 없음` | 농장 API 구역 좌표와 TIF 범위가 안 겹침 | 농장 API 응답과 기관 코드 확인 |
| `농장 API 호출 실패` | `192.168.50.116:8092` 불통 | 농장 API 쪽 확인. 캐시가 살아 있는 24시간은 영향 없음 |
| `FARM_API_KEY 미설정` | `.api_keys`에 키 없음 | 키 추가 후 13번 재기동 |
| `PDF 변환 실패` | LibreOffice 문제 | `soffice --version` 확인. 동시 실행 충돌은 2026-10-26에 고침 |
| 재부팅 뒤 아무것도 안 뜸 | crontab `@reboot`이 계정에 묶여 있음 | 해당 계정에서 `crontab -l` 확인 후 기동 스크립트 수동 실행 |

## 7. 알려진 문제와 남은 일

위에서부터 급한 순서다.

1. **13번 서버 IP가 고정돼 있지 않다.** DHCP(임대 24시간)로 받고 있고, 2026-10-26 이후 `.245`에서 `.244`로 바뀌었다.
   5번 `.env.watcher`의 `REPORT_API_URL`은 여전히 `.245`다. 그 사이 새 업로드가 없어서 아직 빠진 보고서는 없다.
   - 근본 조치: 공유기에서 이 서버 MAC에 IP를 예약하거나 고정 IP를 설정한다.
   - 당장 조치: 5번 `.env.watcher`의 주소를 현재 IP로 고치고 watcher를 재기동한다. IP가 또 바뀌면 다시 끊긴다.
   - 옛 IP가 남아 있는 곳: 5번 `.env.watcher`, 5번 `spectrum_extraction_api_report.py` 기본값, 이 저장소의
     [src/report.py](src/report.py)와 [src/dummy_callback_server.py](src/dummy_callback_server.py) 주석.
2. **watcher 경로 보고서의 날짜 표기.** watcher가 `captureDate`를 `260918`로 보내고 13번은 받은 문자열을 그대로 쓴다.
   그 결과 PDF 본문의 분석 기준일이 `260918`로, 다음 촬영 권장일이 "분석 기준일 + 14일"이라는 글자로 나오고,
   파일명도 `260918_REPORT_A_KO.pdf`가 된다. `YYYY-MM-DD`로 받으면 `20260918_REPORT_A_KO.pdf`가 된다.
   2026-10-26에 watcher로 만든 PDF가 모두 이 상태다. 13번 `report_api.py`에서 날짜를 정규화하면 고칠 수 있는데,
   파일명이 바뀌므로 vms-back이 파일명에 기대는지 먼저 확인해야 한다.
3. **5번 소스에 키가 평문으로 들어 있다.** `spectrum_extraction_api_report.py`에 `REPORT_API_KEY`와 콜백 키의 기본값이
   적혀 있고, 파일은 5번 서버의 모든 계정이 읽을 수 있다. `REPORT_API_KEY` 기본값은 현재 운영 키와 같다.
   기본값을 지우고 키를 바꾸는 것이 맞다. 바꿀 때는 13번 `.api_keys`와 5번 `.env.watcher`를 함께 바꾼다.
4. **보고서가 실패해도 watcher는 처리 완료로 표시한다.** TIF만 만들어지면 `.odm_processed`를 남기므로 보고서는 자동으로
   다시 시도되지 않는다. 5번 로그에서 실패를 찾아 5절 3번으로 수동 요청해야 한다.
5. **13번은 `orgCode`를 쓰지 않는다.** 농장 구역은 항상 `Z9FI40`으로 조회하고, 농장명은 항상 "NIKI Hills Winery"다
   ([report_pipeline.py](src/utils/report_pipeline.py)의 기본값). 지금은 `NQ0NFE` 요청의 TIF도 `Z9FI40` 구역과 겹쳐서
   결과가 나오지만, 다른 농장이 추가되면 고쳐야 한다.
6. **보고서에 테스트 구역이 섞인다.** 농장 API가 주는 `test3-2` 같은 구역이 그대로 본문에 들어간다. 걸러내는 함수
   (`farm_api_client.filter_farms`)는 있지만 파이프라인에서 부르지 않는다.
7. **타임아웃 값이 주석과 다르다.** `report_api.py` 주석은 13번 내부 제한이 5번의 HTTP 대기보다 짧아야 한다고 하는데
   실제 기본값은 13번 10000초, 5번 6000초로 반대다. 파일 머리말에는 기본 150초라고 적혀 있다. 실제 소요가 몇 분이라 지금
   문제를 일으키지는 않는다.
8. **[src/report.py](src/report.py)는 지금 상태로는 쓸 수 없다.** 주소가 옛 IP이고, 이미 만든 보고서를 건너뛰는 검사가
   옛 파일명(`…_REPORT_A.pdf`)을 찾아서 항상 다시 만든다.
9. **5번에 처리되지 않은 원본 폴더가 2개 있다.**
   - `NQ0NFE/2026/DJI_202606021340_007_NIKI-B-オーナーハウス下測量`: 폴더명이 규칙과 달라 watcher가 무시한다.
   - `Z9FI40/2026/DJI_202506291351_001_NIKI-A`: watcher가 `Z9FI40/2026/250629`에서 출력을 찾다가 "출력 파일 없음"으로
     끝난다. 2025년 촬영분이 2026 폴더에 들어 있는 것이 원인으로 보이나 ODM 쪽 코드까지 확인하지는 않았다.
     watcher를 재기동할 때마다 다시 시도한다.
10. **5번 API 서버(18080)는 꺼져 있고 자동 기동도 없다.** vms-back이 API로 직접 요청하는 연동을 쓰려면 따로 띄워야 한다.
    이 경로가 실제 운영에 필요한지는 확인하지 못했다.
11. **옛 주석.** [src/main.py](src/main.py) 머리말은 Ollama와 옛 파일명을 말하지만 현재 `src/`는 LLM을 쓰지 않는다.
    `model`, `ollama_host` 인자는 받기만 하고 버린다.

## 8. 저장소

- 원격은 둘이다. `origin`은 `igyuwon/multispectral-vegetation-report`에서 받고, push는 `igyuwon`과
  `deepvisions-tech` 양쪽으로 나간다. `deepvisions`는 `deepvisions-tech/multispectral-vegetation-report`만 가리킨다.
- 커밋은 하나뿐이다. 2026-11-19 기준 커밋되지 않은 것:
  - `src/utils/build_pdf.py`: LibreOffice를 호출마다 별도 프로필로 실행(동시 변환 충돌 수정), 타임아웃 180초.
    2026-10-26부터 운영 중인 서버가 이 코드로 돌고 있다.
  - `start_report_api.sh`: 운영 기동 스크립트.
  - `HANDOVER.md`, `requirements.txt`, `README.md` 수정분: 이번 정리로 추가.
- git에서 빠져 있는 것: `.api_keys`, `src/cache/`, `*.log`, `*.tif`. 새 서버에 옮길 때 `.api_keys`는 따로 만들어야 한다.
- `etc/`는 Ollama LLM으로 보고서를 쓰던 이전 버전이다. 운영에 쓰이지 않는다.
- `datasets/250610nikiA/`는 2025-06-10 촬영분의 보고서 예시다. 원본 TIF는 NAS에만 있다.

## 9. 넘겨줄 것

문서로 넘길 수 없어 직접 전달해야 하는 것들이다.

- [ ] `.api_keys`의 두 키 값 (`REPORT_API_KEY`, `FARM_API_KEY`)
- [ ] 5번 서버 `deepvisions` 계정 접속 권한 (후임자 공개키를 `authorized_keys`에 등록)
- [ ] 13번 서버 접속 권한. 보고서 API와 crontab이 `kevin` 계정에 묶여 있으므로, 이 계정을 없앨 거라면 먼저 다른 계정으로 옮긴다
- [ ] GitHub 저장소 두 곳의 권한
- [ ] 농장 API, vms-back, 5번 ODM 처리 담당자 연락처
