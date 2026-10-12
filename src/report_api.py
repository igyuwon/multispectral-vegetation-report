"""보고서 PDF 생성 API 서버 (13번 서버용).

5번 서버 (spectrum_extraction_api) 의 호출을 받아 보고서 PDF 를 생성하고
NFS 공유 스토리지에 저장한 후, 상대 경로를 응답한다.

엔드포인트:
    POST /reports   →  200 OK + {"status": "SUCCEEDED"|"FAILED", ...}
    GET  /health    →  200 OK

요청 body:
    {
      "externalJobId": "ext-abc123",
      "canonical":     "250610_A",
      "site":          "A",            # null 가능
      "orgCode":       "Z9FI40",       # 선택
      "captureDate":   "2025-06-10"    # 선택
    }

응답:
    성공: {
      "status": "SUCCEEDED",
      "pdfRelativePaths": {
        "ko": "Z9FI40/2025/250610/20250610_REPORT_A_KO.pdf",
        "jp": "Z9FI40/2025/250610/20250610_REPORT_A_JP.pdf"
      },
      "pdfRelativePath": "Z9FI40/2025/250610/20250610_REPORT_A_KO.pdf"  # 하위호환(한국어)
    }
    실패: {"status": "FAILED", "errorMessage": "..."}

환경변수:
    REPORT_API_KEY        : 호출자(5번 서버)의 X-Api-Key 헤더 검증 (없으면 .api_keys 파일, 둘 다 없으면 시작 안 함)
    SPECTRUM_OUTPUT_ROOT  : NFS 공유 스토리지 루트 (5번과 동일해야 함)
    FARM_API_KEY          : 농장 API 키 (없으면 .api_keys 파일)
    REPORT_TIMEOUT_SEC    : 보고서 생성 자체의 내부 타임아웃 (기본 150)
"""

import logging
import os
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from utils.api_keys import get_key
from utils.callback import to_relative_path
from utils.report_pipeline import (
    generate_report_with_timeout,
    ReportResult,
)


# ──────────────────────────────────────────────
# 설정
# ──────────────────────────────────────────────
EXPECTED_API_KEY = get_key("REPORT_API_KEY")
if EXPECTED_API_KEY is None:
    raise RuntimeError(
        "API 키가 없습니다. REPORT_API_KEY 환경변수나 .api_keys 파일을 설정하세요 "
        '(검사를 생략하려면 REPORT_API_KEY="").'
    )
OUTPUT_ROOT = os.getenv(
    "SPECTRUM_OUTPUT_ROOT",
    "/mnt/nas3/Datasets_modified/vms/multispectral/spectral_result",
)
FARM_API_KEY = get_key("FARM_API_KEY") or ""
# 보고서 생성 자체 타임아웃 (5번의 HTTP 타임아웃보다 짧아야 함)
# 한·일 두 보고서를 순차 생성하므로 단일 언어 때보다 여유를 둘 것.
REPORT_TIMEOUT_SEC = int(os.getenv("REPORT_TIMEOUT_SEC", "10000"))


logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────
# Pydantic 모델
# ──────────────────────────────────────────────
class ReportRequest(BaseModel):
    externalJobId: str
    canonical:     str
    site:          Optional[str] = None
    orgCode:       Optional[str] = None
    captureDate:   Optional[str] = None    # "YYYY-MM-DD"


class ReportResponse(BaseModel):
    status: str                                      # "SUCCEEDED" or "FAILED"
    pdfRelativePaths: Optional[dict] = None          # {"ko": ..., "jp": ...}
    pdfRelativePath:  Optional[str] = None           # 하위호환: 한국어 경로
    errorMessage:     Optional[str] = None


# ──────────────────────────────────────────────
# FastAPI 앱
# ──────────────────────────────────────────────
api = FastAPI(title="Report Generation API", version="0.2")


@api.get("/health")
def health() -> dict:
    return {"status": "ok"}


def _verify_api_key(x_api_key: Optional[str]) -> None:
    """5번 서버에서 보낸 X-Api-Key 검증. 비어 있으면 검사 생략 (개발 편의)."""
    if not EXPECTED_API_KEY:
        return
    if x_api_key != EXPECTED_API_KEY:
        raise HTTPException(status_code=401, detail="Invalid API key")


@api.post("/reports", response_model=ReportResponse)
def create_report(
    req: ReportRequest,
    x_api_key: Optional[str] = Header(None, alias="X-Api-Key"),
) -> ReportResponse:
    """보고서 PDF 생성 (동기 응답)."""
    _verify_api_key(x_api_key)

    log_prefix = f"[{req.externalJobId}] "
    logger.info(
        f"{log_prefix}보고서 요청: canonical={req.canonical} "
        f"site={req.site} captureDate={req.captureDate} (ko+jp)"
    )

    # TIF 폴더 경로 (NFS 공유 스토리지)
    tif_dir = Path(OUTPUT_ROOT) / req.canonical
    if not tif_dir.exists():
        msg = f"TIF 폴더 없음: {tif_dir}"
        logger.warning(f"{log_prefix}{msg}")
        return ReportResponse(status="FAILED", errorMessage=msg)

    # 보고서 생성 (별도 스레드 + 타임아웃, 한·일 둘 다)
    try:
        result: ReportResult = generate_report_with_timeout(
            timeout_sec=REPORT_TIMEOUT_SEC,
            tif_dir=tif_dir,
            site=req.site,
            api_key=FARM_API_KEY,
            analysis_date=req.captureDate,
            log_prefix=log_prefix,
        )
    except Exception as e:
        logger.exception(f"{log_prefix}보고서 wrapper 예외")
        return ReportResponse(
            status="FAILED",
            errorMessage=f"{type(e).__name__}: {e}",
        )

    if result.success and result.pdf_paths:
        rel_paths = {
            lang: to_relative_path(path, storage_root=OUTPUT_ROOT)
            for lang, path in result.pdf_paths.items()
        }
        logger.info(f"{log_prefix}성공: {rel_paths}")
        return ReportResponse(
            status="SUCCEEDED",
            pdfRelativePaths=rel_paths,
            pdfRelativePath=rel_paths.get("ko"),
        )

    err = result.error_message or "Unknown error"
    logger.warning(f"{log_prefix}실패: {err}")
    return ReportResponse(status="FAILED", errorMessage=err)