"""
보고서 PDF 생성 파이프라인 (13번 서버에서 사용)

핵심 함수:
    generate_report_for_site(tif_dir, site, ...) -> ReportResult
    generate_report_with_timeout(timeout_sec, **kwargs) -> ReportResult

이 함수들은:
  - 농장 API 조회 → TIF 영역 매칭 → 메타데이터 추출 → 보고서 → PDF
  - 모든 예외를 ReportResult 로 감싸 반환 (절대 raise 하지 않음)
  - 별도 스레드/타임아웃에서 호출되도록 설계 (input() 사용 안 함)
  - lang 파라미터로 한국어("ko") / 일본어("jp") 보고서 빌더를 선택
"""
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

from utils.extract_metadata import (
    extract_all_indices,
    parse_date_from_dirname,
)
from utils.farm_api_client import FarmAreaClient
from utils.zone_analyzer import (
    parse_farm_areas,
    analyze_all_zones,
    filter_farms_within_tif_extent,
    find_tif_for_index,
)
from utils.report_builder import generate_report as generate_report_ko
from utils.report_builder_jp import generate_report as generate_report_jp
from utils.build_pdf import markdown_to_pdf


# 언어별 보고서 빌더 / 기본 작물명
# 항상 모든 언어의 보고서를 함께 생성한다.
_REPORT_BUILDERS = {
    "ko": generate_report_ko,
    "jp": generate_report_jp,
}
_DEFAULT_CROP_BY_LANG = {
    "ko": "포도",
    "jp": "ブドウ",
}

# 언어별 사이트 표기 ("A" -> "A 사이트" / "Aエリア")
def _site_suffix(site: str, lang: str) -> str:
    if lang == "jp":
        return f"{site}エリア"
    return f"{site} 사이트"

# 언어별 PDF 제목 템플릿 ({farm} 자리에 농장명 삽입)
_TITLE_TEMPLATE_BY_LANG = {
    "ko": "{farm} 식생 지수 농업 관리 권고 보고서",
    "jp": "{farm} 植生指数 農業管理推奨レポート",
}

# 생성 순서 고정 (출력 순서 일관성)
ALL_LANGS = ["ko", "jp"]


@dataclass
class ReportResult:
    """언어별 PDF 생성 결과를 모두 담는다.
    pdf_paths: {"ko": Path, "jp": Path} 형태. 부분 실패도 표현 가능.
    success 는 '모든 언어가 성공'한 경우에만 True.
    """
    success: bool
    pdf_paths: dict = None          # {lang: Path}
    error_message: Optional[str] = None

    def __post_init__(self):
        if self.pdf_paths is None:
            self.pdf_paths = {}

    @property
    def pdf_path(self) -> Optional[Path]:
        """하위 호환용: 한국어 PDF 경로를 대표값으로 반환."""
        return self.pdf_paths.get("ko") or next(iter(self.pdf_paths.values()), None)


# 기본 설정
DEFAULT_FARM_NAME       = "NIKI Hills Winery"
DEFAULT_CROP_TYPE       = "포도"
DEFAULT_MODEL           = "gemma4:26b"
DEFAULT_OLLAMA_HOST     = "http://localhost:11434"
DEFAULT_API_BASE_URL    = "http://192.168.50.116:8092"
DEFAULT_PUBLIC_ORG_CODE = "Z9FI40"
DEFAULT_CACHE_DIR       = "./cache"
DEFAULT_CACHE_TTL_HOURS = 24


def build_pdf_filename(analysis_date: str, site: Optional[str], lang: str) -> str:
    """20250610_REPORT_A_KO.pdf / 20250610_REPORT_A_JP.pdf 형식.
    언어 접미사(_KO/_JP)는 항상 붙는다."""
    date_compact = analysis_date.replace("-", "")
    site_label = site if site else "ALL"
    return f"{date_compact}_REPORT_{site_label}_{lang.upper()}.pdf"


def generate_report_for_site(
    tif_dir,
    site: Optional[str],
    *,
    farm_name: str = DEFAULT_FARM_NAME,
    crop_type: Optional[dict] = None,
    model: str = DEFAULT_MODEL,
    ollama_host: str = DEFAULT_OLLAMA_HOST,
    api_base_url: str = DEFAULT_API_BASE_URL,
    api_key: str = "",
    public_org_code: str = DEFAULT_PUBLIC_ORG_CODE,
    cache_dir: str = DEFAULT_CACHE_DIR,
    cache_ttl_hours: int = DEFAULT_CACHE_TTL_HOURS,
    use_cache: bool = True,
    analysis_date: Optional[str] = None,
    log_prefix: str = "",
) -> ReportResult:
    """단일 사이트 보고서 PDF 생성 (한국어+일본어 항상 둘 다).
    예외는 모두 ReportResult로 감쌈.
    crop_type: 언어별 작물명 dict (예: {"ko": "포도", "jp": "ブドウ"}).
               None이면 언어별 기본값 사용.
    """
    def log(msg: str):
        print(f"{log_prefix}{msg}" if log_prefix else msg)

    try:
        tif_dir = Path(tif_dir)
        if not tif_dir.exists():
            return ReportResult(False, error_message=f"TIF 폴더 없음: {tif_dir}")

        if analysis_date is None:
            try:
                analysis_date = parse_date_from_dirname(tif_dir)
            except ValueError:
                analysis_date = datetime.now().strftime("%Y-%m-%d")

        site_tag = f"[사이트 {site}]" if site else ""
        log(f"📅 분석 날짜: {analysis_date}")
        log(f"📂 TIF 폴더: {tif_dir}")
        log(f"🌱 작물 {site_tag}  (언어: {', '.join(ALL_LANGS)})")

        # 농장 API
        if not api_key:
            return ReportResult(False, error_message="FARM_API_KEY 미설정")

        client = FarmAreaClient(
            base_url=api_base_url,
            api_key=api_key,
            cache_dir=cache_dir,
            cache_ttl_hours=cache_ttl_hours,
        )

        try:
            api_data = client.fetch_farm_areas(
                public_org_code=public_org_code,
                use_cache=use_cache,
            )
        except RuntimeError as e:
            return ReportResult(False, error_message=f"농장 API 호출 실패: {e}")

        farms = parse_farm_areas(api_data)
        log(f"전체 농장: {len(farms)}개")

        # TIF 영역 매칭
        reference_tif = None
        for idx in ["NDVI", "GNDVI", "NDRE", "LCI", "OSAVI", "NDWI"]:
            reference_tif = find_tif_for_index(tif_dir, idx, site=site)
            if reference_tif:
                break

        if reference_tif is None:
            return ReportResult(False, error_message=f"{site_tag} TIF 파일 없음")

        log(f"  기준 TIF: {reference_tif.name}")
        farms_in_extent = filter_farms_within_tif_extent(farms, reference_tif)
        log(f"TIF 영역 내 농장: {len(farms_in_extent)}개")

        if not farms_in_extent:
            return ReportResult(False, error_message=f"{site_tag} TIF 영역과 겹치는 농장 없음")

        # 메타데이터
        log(f"\n[전체 농장 통계]")
        overall = extract_all_indices(tif_dir, site=site)
        if not overall:
            return ReportResult(False, error_message=f"{site_tag} 추출된 지수 없음")

        log(f"\n[구역별 통계]")
        zone_results = analyze_all_zones(tif_dir, farms_in_extent, site=site)

        combined_metadata = {
            "site":    site,
            "overall": overall,
            "zones":   zone_results,
        }

        # 보고서 생성 (한국어 + 일본어 모두)
        log(f"\n[보고서 생성]")
        crop_map = crop_type or {}

        pdf_paths: dict = {}
        for lang in ALL_LANGS:
            generate_report = _REPORT_BUILDERS[lang]
            lang_crop = crop_map.get(lang) or _DEFAULT_CROP_BY_LANG.get(lang, DEFAULT_CROP_TYPE)

            # 언어별 농장명 (사이트 표기 포함)
            if site:
                farm_name_for_report = f"{farm_name} ({_site_suffix(site, lang)})"
            else:
                farm_name_for_report = farm_name

            log(f"  - [{lang}] 보고서 작성")
            try:
                report_md = generate_report(
                    metadata=combined_metadata,
                    farm_name=farm_name_for_report,
                    analysis_date=analysis_date,
                    crop_type=lang_crop,
                    model=model,
                    host=ollama_host,
                )
            except Exception as e:
                return ReportResult(
                    False,
                    pdf_paths=pdf_paths,
                    error_message=f"[{lang}] 보고서 생성 실패: {type(e).__name__}: {e}",
                )

            pdf_filename = build_pdf_filename(analysis_date, site, lang=lang)
            pdf_path = tif_dir / pdf_filename

            # 언어별 PDF 제목
            title = _TITLE_TEMPLATE_BY_LANG.get(
                lang, _TITLE_TEMPLATE_BY_LANG["ko"]
            ).format(farm=farm_name_for_report)

            try:
                markdown_to_pdf(
                    md_text=report_md,
                    output_path=str(pdf_path),
                    title=title,
                    keep_docx=False,
                )
            except Exception as e:
                return ReportResult(
                    False,
                    pdf_paths=pdf_paths,
                    error_message=f"[{lang}] PDF 변환 실패: {type(e).__name__}: {e}",
                )

            if not pdf_path.exists():
                return ReportResult(
                    False,
                    pdf_paths=pdf_paths,
                    error_message=f"[{lang}] PDF 파일이 생성되지 않음: {pdf_path}",
                )

            log(f"  ✅ [{lang}] PDF 저장: {pdf_path}")
            pdf_paths[lang] = pdf_path

        return ReportResult(True, pdf_paths=pdf_paths)

    except Exception as e:
        return ReportResult(
            False,
            error_message=f"예기치 못한 오류: {type(e).__name__}: {e}",
        )


def generate_report_with_timeout(timeout_sec: int, **kwargs) -> ReportResult:
    """별도 스레드에서 실행, timeout_sec 초과 시 타임아웃 메시지로 실패."""
    result_holder: dict = {"result": None}

    def runner():
        result_holder["result"] = generate_report_for_site(**kwargs)

    th = threading.Thread(target=runner, daemon=True)
    th.start()
    th.join(timeout=timeout_sec)

    if th.is_alive():
        return ReportResult(
            False,
            error_message=f"보고서 생성 타임아웃 ({timeout_sec}초 초과)",
        )

    return result_holder["result"] or ReportResult(
        False,
        error_message="보고서 생성기가 결과를 반환하지 않음",
    )