"""
산출물 콜백 바디 빌더 (vms-back 명세 § Callback Body After 준수)

HTTP 전송은 5번 서버 spectrum_extraction_api 가 담당.
본 모듈은 시나리오별 dict 빌더와 경로 변환만 제공한다.

5번 서버에서는 빌더 함수를, 13번 서버에서는 to_relative_path() 만 사용.
"""
from pathlib import Path


# ============================================================
# 상수 (호출 측에서 덮어쓰기 가능)
# ============================================================
DEFAULT_STORAGE_ROOT = "/mnt/nas3/Datasets_modified/vms/multispectral/spectral_result"
REPORT_TYPE = "multispectral-report"

REPORT_ERROR_CODE   = "REPORT_GENERATION_FAILED"
SPECTRUM_ERROR_CODE = "SPECTRUM_EXTRACTION_FAILED"


def to_relative_path(absolute_path, storage_root=DEFAULT_STORAGE_ROOT) -> str:
    """저장 루트 기준 상대 경로로 변환. 루트 밖이면 절대 경로 그대로."""
    try:
        rel = Path(absolute_path).resolve().relative_to(Path(storage_root).resolve())
        return str(rel)
    except ValueError:
        return str(absolute_path)


def build_report_success_entry(pdf_path, storage_root=DEFAULT_STORAGE_ROOT) -> dict:
    """보고서 생성 성공 항목."""
    return {
        "type":     REPORT_TYPE,
        "filePath": to_relative_path(pdf_path, storage_root),
    }


def build_report_failed_entry(error_message="Failed to generate multispectral report") -> dict:
    """보고서 생성 실패 항목."""
    return {
        "type":         REPORT_TYPE,
        "status":       "FAILED",
        "errorCode":    REPORT_ERROR_CODE,
        "errorMessage": error_message,
    }


def build_success_body(job_id, external_job_id, outputs, report_entry) -> dict:
    """시나리오 1·2 공통 (report_entry 가 성공/실패 어느 쪽이든)."""
    return {
        "jobId":         job_id,
        "externalJobId": external_job_id,
        "status":        "SUCCEEDED",
        "outputs":       outputs,
        "reports":       [report_entry],
    }


def build_total_failed_body(
    job_id,
    external_job_id,
    error_code=SPECTRUM_ERROR_CODE,
    error_message="Failed to generate spectrum outputs",
) -> dict:
    """시나리오 3: TIF 자체 실패."""
    return {
        "jobId":         job_id,
        "externalJobId": external_job_id,
        "status":        "FAILED",
        "errorCode":     error_code,
        "errorMessage":  error_message,
    }