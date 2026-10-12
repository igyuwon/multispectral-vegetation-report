"""
TIF + 농장 API → 구역별 메타데이터 → Ollama 보고서 → PDF
- 분석 날짜는 폴더명(YYMMDD 또는 YYYYMMDD)에서 자동 추출
- 농장 구역은 API에서 실시간 조회 (캐시 24시간)
- TIF 영역 내 농장만 자동 선별 (좌표 매칭)
- A/B 사이트는 파일명의 _A / _B 접미사로 자동 감지
  → 존재하는 사이트만 각각 별도 보고서 생성
- 최종 산출물: PDF만 입력 폴더에 저장 (JSON/Markdown은 저장하지 않음)
  파일명: {YYYYMMDD}_REPORT_{사이트}.pdf  예) 20250610_REPORT_A.pdf
"""
import os
from datetime import datetime
from pathlib import Path

from utils.extract_metadata import (
    extract_all_indices,
    print_metadata_summary,
    judge,
    parse_date_from_dirname,
    detect_sites,
)
from utils.api_keys import get_key
from utils.farm_api_client import FarmAreaClient
from utils.zone_analyzer import (
    parse_farm_areas,
    analyze_all_zones,
    print_zone_summary,
    filter_farms_within_tif_extent,
    find_tif_for_index,
)
from utils.report_builder import generate_report
from utils.build_pdf import markdown_to_pdf


# ============================================================
# 설정 (사용 환경에 맞춰 수정)
# ============================================================
TIF_DIR       = "/mnt/nas3/Datasets_modified/vms/multispectral/spectral_result/Z9FI40/2025/250610"
FARM_NAME     = "NIKI Hills Winery"
CROP_TYPE     = "포도"
MODEL         = "gemma4:26b"            # Ollama 모델 이름
OLLAMA_HOST   = "http://localhost:11434"
AUTO_PROCEED  = True                    # True면 사용자 확인 없이 자동 진행

# 농장 API 설정
API_BASE_URL    = "http://192.168.50.116:8092"
API_KEY         = get_key("FARM_API_KEY") or ""
PUBLIC_ORG_CODE = "Z9FI40"
CACHE_DIR       = "./cache"
CACHE_TTL_HOURS = 24
USE_CACHE       = True

# 분석 날짜는 폴더명에서 자동 추출
try:
    ANALYSIS_DATE = parse_date_from_dirname(TIF_DIR)     # "2025-06-10"
except ValueError as e:
    print(f"⚠️  {e}")
    user_input = input("분석 날짜를 입력하세요 (YYYY-MM-DD, 엔터=오늘): ").strip()
    ANALYSIS_DATE = user_input or datetime.now().strftime("%Y-%m-%d")

# 파일명용 압축 날짜 ("2025-06-10" → "20250610")
DATE_COMPACT = ANALYSIS_DATE.replace("-", "")
# ============================================================


def verify_report(report_md: str, metadata: dict) -> list:
    """
    LLM이 작성한 보고서가 기대 카테고리와 일치하는지 검증
    측정값을 앵커로 사용해 그 근처의 카테고리명을 추출
    """
    ALL_CATEGORIES = [
        "작물 절정기", "건강한 작물", "스트레스 작물", "토양·인공물", "물·눈",
        "개방 수역", "습윤·침수 가능", "토양·식생", "건물·아스팔트",
    ]
    
    check_target = metadata.get("overall", metadata) if "overall" in metadata else metadata
    
    print(f"\n{'지수':<8}{'측정값':>10}{'기대 판정':>20}    {'보고서 내 언급':<20}")
    print("─" * 80)
    
    issues = []
    for idx, stats in check_target.items():
        if not isinstance(stats, dict) or "mean" not in stats:
            continue
        
        expected = judge(idx, stats["mean"])
        value = stats["mean"]
        
        value_strs = [f"{value:.3f}", f"{value:.2f}"]
        if value < 0:
            value_strs += [f"{abs(value):.3f}", f"{abs(value):.2f}"]
        
        mentioned = "확인 필요"
        best_distance = float('inf')
        
        for vstr in value_strs:
            start = 0
            while True:
                pos = report_md.find(vstr, start)
                if pos < 0:
                    break
                
                window_start = max(0, pos - 50)
                window_end   = min(len(report_md), pos + 300)
                snippet = report_md[window_start:window_end]
                
                for cat in ALL_CATEGORIES:
                    p = snippet.find(cat)
                    if p >= 0:
                        distance = abs(p - (pos - window_start))
                        if distance < best_distance:
                            best_distance = distance
                            mentioned = cat
                
                start = pos + 1
        
        match_marker = "✅" if mentioned == expected else "⚠️"
        print(f"{idx:<8}{value:>10.3f}{expected:>20}    {match_marker} {mentioned}")
        
        if mentioned != expected and mentioned != "확인 필요":
            issues.append(f"{idx}: 기대 '{expected}' / 보고서 '{mentioned}'")
    
    print("─" * 80)
    return issues


def process_site(site: str, farms, output_dir: Path) -> Path | None:
    """
    단일 사이트(A 또는 B)에 대한 분석 파이프라인 실행
    
    Returns:
        생성된 PDF 경로 (성공 시), 실패/건너뜀 시 None
    """
    site_tag = f"[사이트 {site}]" if site else "[사이트 구분 없음]"
    site_label = site if site else "ALL"
    
    print("\n" + "█" * 70)
    print(f"█  {site_tag} 분석 시작")
    print("█" * 70)
    
    # ─────────────────────────────────────────────
    # TIF 영역 내 농장 선별
    # ─────────────────────────────────────────────
    print("\n" + "=" * 70)
    print(f"[1/4] {site_tag} TIF 영역 내 농장 선별")
    print("=" * 70)
    
    reference_tif = None
    for idx in ["NDVI", "GNDVI", "NDRE", "LCI", "OSAVI", "NDWI"]:
        reference_tif = find_tif_for_index(Path(TIF_DIR), idx, site=site)
        if reference_tif:
            break
    
    if reference_tif is None:
        print(f"❌ {site_tag} 해당 TIF 파일이 없습니다. 건너뜁니다.")
        return None
    
    print(f"  기준 TIF: {reference_tif.name}")
    farms_in_extent = filter_farms_within_tif_extent(farms, reference_tif)
    print(f"\nTIF 영역 내 농장: {len(farms_in_extent)}개")
    
    if not farms_in_extent:
        print(f"❌ {site_tag} TIF 영역과 겹치는 농장이 없습니다. 건너뜁니다.")
        return None
    
    for f in farms_in_extent:
        print(f"  - [{f['farm_id']:>3}] {f['farm_name']}")
    
    # ─────────────────────────────────────────────
    # 메타데이터 추출 (메모리에만 유지, 파일로 저장 안 함)
    # ─────────────────────────────────────────────
    print("\n" + "=" * 70)
    print(f"[2/4] {site_tag} 메타데이터 추출")
    print("=" * 70)
    
    print("\n[전체 농장 통계]")
    overall = extract_all_indices(TIF_DIR, site=site)
    
    if not overall:
        print(f"\n⚠️  {site_tag} 추출된 지수가 없습니다. 건너뜁니다.")
        return None
    
    print_metadata_summary(overall)
    
    print("\n[구역별 통계]")
    zone_results = analyze_all_zones(TIF_DIR, farms_in_extent, site=site)
    print_zone_summary(zone_results)
    
    combined_metadata = {
        "site":    site,
        "overall": overall,
        "zones":   zone_results,
    }
    
    # ─────────────────────────────────────────────
    # 사용자 확인
    # ─────────────────────────────────────────────
    if not AUTO_PROCEED:
        answer = input(f"\n{site_tag} 보고서를 생성할까요? [Y/n]: ").strip().lower()
        if answer in ("n", "no"):
            print(f"{site_tag} 보고서 생성을 건너뜁니다.")
            return None
    
    # ─────────────────────────────────────────────
    # 보고서 생성 (메모리에만 유지)
    # ─────────────────────────────────────────────
    print("\n" + "=" * 70)
    print(f"[3/4] {site_tag} 보고서 생성")
    print("=" * 70)
    
    farm_name_for_report = f"{FARM_NAME} ({site} 사이트)" if site else FARM_NAME
    
    try:
        report_md = generate_report(
            metadata=combined_metadata,
            farm_name=farm_name_for_report,
            analysis_date=ANALYSIS_DATE,
            crop_type=CROP_TYPE,
            model=MODEL,
            host=OLLAMA_HOST,
        )
    except Exception as e:
        print(f"\n❌ {site_tag} 보고서 생성 실패: {e}")
        print(f"   → Ollama 서비스가 실행 중인지 확인: ollama serve")
        print(f"   → 모델이 설치되어 있는지 확인: ollama list")
        return None
    
    # ─────────────────────────────────────────────
    # 검증 및 PDF 변환 (PDF만 저장)
    # ─────────────────────────────────────────────
    print("\n" + "=" * 70)
    print(f"[4/4] {site_tag} 보고서 판정 검증 및 PDF 변환")
    print("=" * 70)
    issues = verify_report(report_md, combined_metadata)
    
    if issues:
        print("\n⚠️  판정 불일치 감지:")
        for issue in issues:
            print(f"  - {issue}")
        print("\n→ PDF로 그대로 생성됩니다. 내용을 직접 검토하세요.")
    else:
        print("\n✅ 모든 지수 판정이 기대치와 일치합니다.")
    
    # 파일명: 20250610_REPORT_A.pdf
    pdf_filename = f"{DATE_COMPACT}_REPORT_{site_label}.pdf"
    pdf_path = output_dir / pdf_filename
    
    try:
        markdown_to_pdf(
            md_text=report_md,
            output_path=str(pdf_path),
            title=f"{farm_name_for_report} 식생 지수 농업 관리 권고 보고서",
            keep_docx=False,
        )
        print(f"\n✅ PDF 저장: {pdf_path}")
        return pdf_path
    except Exception as e:
        print(f"⚠️  PDF 변환 실패: {e}")
        return None


def main():
    # 출력 폴더 = 입력 폴더 그대로
    output_dir = Path(TIF_DIR)
    
    if not output_dir.exists():
        print(f"❌ 입력 폴더가 존재하지 않습니다: {output_dir}")
        return
    
    print(f"📅 분석 날짜: {ANALYSIS_DATE}  (파일명용: {DATE_COMPACT})")
    print(f"📂 입력/출력 폴더: {TIF_DIR}")
    print(f"🌱 작물: {CROP_TYPE} / 농장: {FARM_NAME}")
    
    # ─────────────────────────────────────────────
    # 사이트 자동 감지
    # ─────────────────────────────────────────────
    print("\n" + "=" * 70)
    print("[준비] 사이트 감지")
    print("=" * 70)
    
    sites = detect_sites(TIF_DIR)
    if sites:
        print(f"감지된 사이트: {sites}")
        print(f"→ 각 사이트별로 별도 PDF를 생성합니다.")
    else:
        print("사이트 접미사(_A/_B 등)가 감지되지 않았습니다.")
        print("→ 단일 PDF로 처리합니다.")
        sites = [None]
    
    # ─────────────────────────────────────────────
    # 농장 구역 정보 API 조회 (사이트별 공통)
    # ─────────────────────────────────────────────
    print("\n" + "=" * 70)
    print("[공통] 농장 구역 정보 API 조회")
    print("=" * 70)
    
    if not API_KEY:
        print("⚠️  FARM_API_KEY 환경변수가 설정되어 있지 않습니다.")
        print("    export FARM_API_KEY='...' 또는 .api_keys 파일에 설정하세요.")
        return
    
    client = FarmAreaClient(
        base_url=API_BASE_URL,
        api_key=API_KEY,
        cache_dir=CACHE_DIR,
        cache_ttl_hours=CACHE_TTL_HOURS,
    )
    
    try:
        api_data = client.fetch_farm_areas(
            public_org_code=PUBLIC_ORG_CODE,
            use_cache=USE_CACHE,
        )
    except RuntimeError as e:
        print(f"❌ API 호출 실패: {e}")
        return
    
    raw_farms = api_data["farmAreas"]
    print(f"\n전체 농장: {len(raw_farms)}개")
    
    farms = parse_farm_areas(api_data)
    
    # ─────────────────────────────────────────────
    # 사이트별 파이프라인 실행
    # ─────────────────────────────────────────────
    results = {}
    for site in sites:
        pdf_path = process_site(site, farms, output_dir)
        results[site or "single"] = pdf_path
    
    # ─────────────────────────────────────────────
    # 최종 요약
    # ─────────────────────────────────────────────
    print("\n" + "=" * 70)
    print("✅ 전체 파이프라인 완료")
    print("=" * 70)
    for key, pdf_path in results.items():
        label = f"사이트 {key}" if key != "single" else "단일 사이트"
        if pdf_path:
            print(f"  ✅ {label}: {pdf_path}")
        else:
            print(f"  ⚠️  {label}: 건너뜀 또는 실패")


if __name__ == "__main__":
    main()