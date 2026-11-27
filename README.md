# 다분광 드론 식생 지수 보고서 (Multispectral)

다분광 드론(RGB·NIR·RedEdge)으로 촬영한 포도밭 정사영상(TIF)에서 농장 구역별 식생 지수를 계산하고,
농업 관리 권고 보고서(PDF, 한국어·일본어)를 자동으로 만드는 프로젝트. 포도 병해충 탐지 API
([vietnam-grape-pest-detection](https://github.com/igyuwon/vietnam-grape-pest-detection))와 같은 VMS 시스템에서 함께 쓰인다.

운영 현황, 5번 서버와의 통신 규격, 점검·장애 대응, 알려진 문제는 [HANDOVER.md](HANDOVER.md)에 있다.

## 처리 흐름

1. **농장 구역 조회** (`farm_api_client.py`): 농장 API에서 기관 코드별 구역 폴리곤을 받아 온다. 응답은 24시간 캐시한다.
2. **구역 매칭** (`zone_analyzer.py`): 좌표를 WGS84에서 TIF 좌표계로 바꾸고, TIF 영역 안의 농장만 골라
   `rasterio.mask`로 구역별 픽셀을 추출한다. A/B 사이트는 파일명 접미사(`_A`, `_B`)로 구분한다.
3. **지수 통계·판정** (`extract_metadata.py`)
   - 식생 지수 NDVI, GNDVI, NDRE, LCI, OSAVI: 작물 절정기 / 건강한 작물 / 스트레스 / 토양·인공물 / 물·눈 5단계
   - 수분 지수 NDWI: 개방 수역 / 습윤·침수 / 토양·식생 / 건물·아스팔트 4단계
4. **보고서 작성** (`report_builder.py`, `report_builder_jp.py`): 판정 결과를 템플릿에 채우는 규칙 기반 방식.
   LLM을 쓰지 않아 결과가 일관되고 빠르다.
5. **PDF 변환** (`build_docx.py`, `build_pdf.py`): Markdown → DOCX → LibreOffice로 PDF.

## 디렉터리 구성

```
src/
  main.py                  단독 실행: 한 날짜 폴더의 TIF → 사이트별 PDF
  report_api.py            보고서 생성 API 서버 (13번 서버). POST /reports, GET /health
  report.py                농장 전체 날짜 폴더를 돌며 보고서 API를 호출하는 일괄 클라이언트
  dummy_callback_server.py 통합 테스트용 콜백 수신 서버
  utils/                   위 처리 흐름의 모듈, api_keys.py(키 로더)
etc/                       이전 버전: Ollama LLM으로 보고서를 쓰고 DOCX로 저장
datasets/250610nikiA/      2025-06-10 촬영분 보고서 예시
  reports/                 규칙 기반 보고서 (md, pdf, 메타데이터 json)
  reports_use_ai/          LLM 기반 보고서 (md, docx, 메타데이터 json)
start_report_api.sh        13번 서버 보고서 API 기동 스크립트 (crontab @reboot)
requirements.txt           운영 환경의 패키지 버전
HANDOVER.md                인수인계 문서
```

## 시스템 연동

```
5번 서버 (watch_uploads.py) ──POST /reports──▶ 13번 서버 (report_api.py, 포트 18081)
                                                 │ 농장 API 조회, 보고서 생성
                                                 ▼
                                   NFS 공유 스토리지 (SPECTRUM_OUTPUT_ROOT)
                                   <기관코드>/<연도>/<YYMMDD>/<날짜>_REPORT_<사이트>_{KO,JP}.pdf
```

5번 서버는 드론 원본 업로드를 감시하다가 지수 TIF를 만든 뒤 보고서를 요청한다. 응답에는 PDF의 상대 경로가 담긴다.
파일명의 `<날짜>`는 요청의 `captureDate`에서 `-`만 뺀 값이다(`2025-06-10` → `20250610`, `260918` → `260918`).
vms-back이 5번 서버 API로 직접 요청한 건은 5번 서버가 결과를 vms-back에 콜백한다.

## 실행 환경

- Python 3.12 (conda 환경 `multispec`): `rasterio`, `shapely`, `pyproj`, `numpy`, `python-docx`, `requests`,
  `fastapi`, `uvicorn`, `pydantic` (`etc/`는 `ollama`도 사용). 버전은 [requirements.txt](requirements.txt) 참고.
- PDF 변환에 LibreOffice(`soffice`)가 필요하다.
- TIF 원본과 생성된 PDF는 NAS(`/mnt/nas3/Datasets_modified/vms/multispectral/spectral_result`)에 있으며 저장소에는 포함하지 않는다.

### API 키

| 이름 | 용도 |
|---|---|
| `REPORT_API_KEY` | `report_api.py`가 호출자의 `X-Api-Key`를 검증하는 값, `report.py`가 보내는 값 |
| `FARM_API_KEY` | 농장 API 호출용 키 |

환경변수를 먼저 읽고, 없으면 프로젝트 루트의 `.api_keys` 파일(git 제외)에서 읽는다.

```
REPORT_API_KEY=...
FARM_API_KEY=...
```

`report_api.py`는 `REPORT_API_KEY`를 찾지 못하면 시작하지 않는다. 검사를 생략하려면 `REPORT_API_KEY=""`로 지정한다.

### 실행

```bash
cd src
python main.py                                            # 단독 실행 (설정은 main.py 상단)
uvicorn report_api:api --host 0.0.0.0 --port 18081        # 보고서 API 서버
```

13번 서버에서는 `start_report_api.sh`로 띄운다(NAS 마운트 대기, 중복 실행 방지, `report_api.log`에 기록).
