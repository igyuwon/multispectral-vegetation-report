"""
TIF + 농장 API → 구역별 메타데이터 → Ollama 보고서 → DOCX
- 분석 날짜는 폴더명(YYMMDD 또는 YYYYMMDD)에서 자동 추출
- 농장 구역은 API에서 실시간 조회 (캐시 24시간)
- TIF 영역 내 농장만 자동 선별
"""
import json
import os
from datetime import datetime
from pathlib import Path

from utils.extract_metadata import (
    extract_all_indices,
    print_metadata_summary,
    judge,
    parse_date_from_dirname,
)
from utils.farm_api_client import (
    FarmAreaClient,
    filter_farms,
)
from utils.zone_analyzer import (
    parse_farm_areas,
    analyze_all_zones,
    print_zone_summary,
    filter_farms_within_tif_extent,
    find_tif_for_index,
)
from utils.generate_report import generate_report
from utils.build_docx import markdown_to_docx


# ============================================================
# 설정 (사용 환경에 맞춰 수정)
# ============================================================
TIF_DIR       = "/home/kevin/multispectral/datasets/250610nikiA"
FARM_NAME     = "NIKI Hills Winery"
CROP_TYPE     = "포도"
MODEL         = "gemma4:26b"            # Ollama 모델 이름
OLLAMA_HOST   = "http://localhost:11434"
AUTO_PROCEED  = False                    # True면 사용자 확인 없이 자동 진행

# 농장 API 설정
API_BASE_URL    = "http://192.168.50.116:8092"
API_KEY         = os.environ.get("FARM_API_KEY", "")
PUBLIC_ORG_CODE = "Z9FI40"
CACHE_DIR       = "./cache"
CACHE_TTL_HOURS = 24
USE_CACHE       = True

# 농장 필터링
EXCLUDE_TEST_FARMS = True
TARGET_FARM_IDS    = None    # 예: [26, 27, 28] (None이면 전체)
NAME_PATTERNS      = None    # 예: ["シャルドネ"] (None이면 전체)

# 분석 날짜는 폴더명에서 자동 추출
try:
    ANALYSIS_DATE = parse_date_from_dirname(TIF_DIR)
except ValueError as e:
    print(f"⚠️  {e}")
    user_input = input("분석 날짜를 입력하세요 (YYYY-MM-DD, 엔터=오늘): ").strip()
    ANALYSIS_DATE = user_input or datetime.now().strftime("%Y-%m-%d")
# ============================================================


def verify_report(report_md: str, metadata: dict) -> list:
    """
    LLM이 작성한 보고서가 기대 카테고리와 일치하는지 검증
    측정값을 앵커로 사용해 그 근처의 카테고리명을 추출
    
    metadata 구조 지원:
    - 평면 형식: {"NDVI": {...}, "GNDVI": {...}}
    - 복합 형식: {"overall": {...}, "zones": {...}} → overall만 검증
    """
    ALL_CATEGORIES = [
        "작물 절정기", "건강한 작물", "스트레스 작물", "토양·인공물", "물·눈",
        "개방 수역", "습윤·침수 가능", "토양·식생", "건물·아스팔트",
    ]
    
    # 복합 메타데이터면 overall만 검증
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


def main():
    output_dir = Path(TIF_DIR) / "reports"
    output_dir.mkdir(exist_ok=True)
    
    print(f"📅 분석 날짜: {ANALYSIS_DATE}")
    print(f"📂 분석 폴더: {TIF_DIR}")
    print(f"🌱 작물: {CROP_TYPE} / 농장: {FARM_NAME}")
    
    # ─────────────────────────────────────────────
    # [1/6] 농장 구역 정보 API 조회
    # ─────────────────────────────────────────────
    print("\n" + "=" * 70)
    print("[1/6] 농장 구역 정보 API 조회")
    print("=" * 70)
    
    if not API_KEY:
        print("⚠️  FARM_API_KEY 환경변수가 설정되어 있지 않습니다.")
        print("    export FARM_API_KEY='...' 로 설정하세요.")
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
    
    # ─────────────────────────────────────────────
    # [2/6] 농장 필터링
    # ─────────────────────────────────────────────
    print("\n" + "=" * 70)
    print("[2/6] 농장 필터링")
    print("=" * 70)
    
    filtered_farms = filter_farms(
        raw_farms,
        exclude_test=EXCLUDE_TEST_FARMS,
        farm_ids=TARGET_FARM_IDS,
        name_patterns=NAME_PATTERNS,
    )
    print(f"  - 테스트 농장 제외: {EXCLUDE_TEST_FARMS}")
    print(f"  - 농장 ID 필터:    {TARGET_FARM_IDS or '전체'}")
    print(f"  - 이름 패턴 필터:   {NAME_PATTERNS or '전체'}")
    print(f"\n필터링 후: {len(filtered_farms)}개")
    
    farms = parse_farm_areas({"farmAreas": filtered_farms})
    
    # ─────────────────────────────────────────────
    # [3/6] TIF 영역 내 농장 선별
    # ─────────────────────────────────────────────
    print("\n" + "=" * 70)
    print("[3/6] TIF 영역 내 농장 선별")
    print("=" * 70)
    
    reference_tif = None
    for idx in ["NDVI", "GNDVI", "NDRE", "LCI", "OSAVI", "NDWI"]:
        reference_tif = find_tif_for_index(Path(TIF_DIR), idx)
        if reference_tif:
            break
    
    if reference_tif is None:
        print("❌ TIF 파일이 없습니다.")
        return
    
    print(f"  기준 TIF: {reference_tif.name}")
    farms_in_extent = filter_farms_within_tif_extent(farms, reference_tif)
    print(f"\nTIF 영역 내 농장: {len(farms_in_extent)}개")
    
    if not farms_in_extent:
        print("❌ TIF 영역과 겹치는 농장이 없습니다.")
        return
    
    for f in farms_in_extent:
        print(f"  - [{f['farm_id']:>3}] {f['farm_name']}")
    
    # ─────────────────────────────────────────────
    # [4/6] 메타데이터 추출 (전체 + 구역별)
    # ─────────────────────────────────────────────
    print("\n" + "=" * 70)
    print("[4/6] 메타데이터 추출")
    print("=" * 70)
    
    print("\n[전체 농장 통계]")
    overall = extract_all_indices(TIF_DIR)
    
    if not overall:
        print("\n⚠️  추출된 지수가 없습니다. TIF 파일명을 확인하세요.")
        return
    
    print_metadata_summary(overall)
    
    print("\n[구역별 통계]")
    zone_results = analyze_all_zones(TIF_DIR, farms_in_extent)
    print_zone_summary(zone_results)
    
    combined_metadata = {
        "overall": overall,
        "zones":   zone_results,
    }
    
    meta_path = output_dir / f"metadata_{ANALYSIS_DATE}.json"
    meta_path.write_text(
        json.dumps(combined_metadata, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )
    print(f"메타데이터 저장: {meta_path}")
    
    # ─────────────────────────────────────────────
    # 사용자 확인
    # ─────────────────────────────────────────────
    if not AUTO_PROCEED:
        answer = input("\n위 데이터로 보고서를 생성할까요? [Y/n]: ").strip().lower()
        if answer in ("n", "no"):
            print("중단했습니다. 메타데이터만 저장되었습니다.")
            return
    
    # ─────────────────────────────────────────────
    # [5/6] Ollama로 보고서 생성
    # ─────────────────────────────────────────────
    print("\n" + "=" * 70)
    print("[5/6] 보고서 생성")
    print("=" * 70)
    try:
        report_md = generate_report(
            metadata=combined_metadata,
            farm_name=FARM_NAME,
            analysis_date=ANALYSIS_DATE,
            crop_type=CROP_TYPE,
            model=MODEL,
            host=OLLAMA_HOST,
        )
    except Exception as e:
        print(f"\n❌ 보고서 생성 실패: {e}")
        print(f"   → Ollama 서비스가 실행 중인지 확인: ollama serve")
        print(f"   → 모델이 설치되어 있는지 확인: ollama list")
        return
    
    md_path = output_dir / f"report_{ANALYSIS_DATE}.md"
    md_path.write_text(report_md, encoding="utf-8")
    print(f"\nMarkdown 저장: {md_path}")
    
    # ─────────────────────────────────────────────
    # [6/6] 검증 및 DOCX 변환
    # ─────────────────────────────────────────────
    print("\n" + "=" * 70)
    print("[6/6] 보고서 판정 검증 및 DOCX 변환")
    print("=" * 70)
    issues = verify_report(report_md, combined_metadata)
    
    if issues:
        print("\n⚠️  판정 불일치 감지:")
        for issue in issues:
            print(f"  - {issue}")
        print("\n→ Markdown 파일을 직접 검토하시고 필요시 수동 수정하세요.")
    else:
        print("\n✅ 모든 지수 판정이 기대치와 일치합니다.")
    
    # DOCX 변환
    docx_path = output_dir / f"report_{ANALYSIS_DATE}.docx"
    try:
        markdown_to_docx(
            md_text=report_md,
            output_path=str(docx_path),
            title=f"{FARM_NAME} 식생 지수 농업 관리 권고 보고서",
        )
        print(f"DOCX 저장: {docx_path}")
    except Exception as e:
        print(f"⚠️  DOCX 변환 실패: {e}")
    
    # ─────────────────────────────────────────────
    # 완료
    # ─────────────────────────────────────────────
    print("\n" + "=" * 70)
    print("✅ 파이프라인 완료")
    print("=" * 70)
    print(f"  📊 메타데이터:  {meta_path}")
    print(f"  📝 Markdown:    {md_path}")
    print(f"  📄 DOCX:        {docx_path}")


if __name__ == "__main__":
    main()