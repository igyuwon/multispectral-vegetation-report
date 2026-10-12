"""
규칙 기반 농업 관리 권고 보고서 생성기 (LLM 미사용)
- 임계치 판정 결과를 템플릿에 직접 채워 넣음
- 결과가 100% 일관적이고 빠름
- zones 키는 farm_id (정수). 농장명은 각 항목의 "farm_name"에서 읽음.
- 보고서 표시에는 ID를 노출하지 않고 농장명만 사용 (내부 키로만 farm_id 사용)
"""
from datetime import datetime, timedelta
from collections import defaultdict
import numpy as np

from utils.extract_metadata import judge, INDEX_VALID_RANGE


# ============================================================
# 지수별 설명 사전
# ============================================================
INDEX_DESCRIPTIONS = {
    "NDVI":  "정규화 식생 지수. 광합성 활성도와 엽면적을 추정",
    "GNDVI": "녹색 정규화 식생 지수. 엽록소 농도에 민감하게 반응",
    "NDRE":  "레드엣지 지수. 질소 스트레스를 조기에 감지",
    "LCI":   "엽록소 지수. 엽록소 a·b 총 함량 추정",
    "OSAVI": "토양 보정 식생 지수. 희박 식생 구역에서도 안정적",
    "NDWI":  "정규화 수분 지수. 식생 수분 함량과 수체 탐지에 사용",
}

CATEGORY_INTERPRETATION = {
    "작물 절정기":      "광합성 활성이 매우 높고 캐노피가 조밀합니다. 현재 관리 수준을 유지하십시오.",
    "건강한 작물":      "정상적인 식생 활력을 보입니다. 정기 관리로 충분합니다.",
    "스트레스 작물":    "식생 활력이 저하되어 있습니다. 영양·수분 상태 점검이 필요합니다.",
    "토양·인공물":      "식생이 거의 없는 영역입니다. 결주, 토양 노출, 또는 비식생 구조물 가능성이 있습니다.",
    "물·눈":            "식생이 없거나 수체·잔설로 추정됩니다. 현장 확인이 필요합니다.",
    "개방 수역":        "농지 내 수체가 존재합니다. 침수 또는 웅덩이 가능성이 있습니다.",
    "습윤·침수 가능":   "수분 과다 상태입니다. 배수 시설 점검이 필요합니다.",
    "토양·식생":        "정상 식생 수분 상태입니다.",
    "건물·아스팔트":    "비식생 인공 영역으로 추정됩니다.",
}

RECOMMENDATIONS = {
    "스트레스 작물": {
        "priority": [
            "토양 채취 및 정밀 분석 실시 (질소·인산·칼리·pH 확인)",
            "엽분석을 통한 영양 상태 정량 진단 (신초 4~5번째 잎)",
            "관개·드립 호스 막힘 여부 점검",
        ],
        "short": [
            "엽면 시비 실시 (요소 0.3~0.5% 수용액)",
            "토양 검사 결과 기반의 추비 계획 수립",
        ],
        "long": [
            "토양 유기물 함량 증대 (퇴비 투입)",
            "월 1회 정기 다중 분광 촬영으로 회복 추이 모니터링",
        ],
    },
    "토양·인공물": {
        "priority": [
            "현장 확인 후 결주 또는 토양 노출 영역 식별",
            "비식생 영역이 농지인지 인공 구조물인지 구분",
        ],
        "short": [
            "결주 영역에 보식 계획 수립",
            "토양 노출 영역에 멀칭 또는 피복 검토",
        ],
        "long": [
            "차기 시즌 식재 밀도 재설계",
            "비식생 영역의 면적 추세 추적 (시계열 분석)",
        ],
    },
    "습윤·침수 가능": {
        "priority": [
            "배수로 막힘 여부 긴급 점검",
            "침수 의심 구역의 토양 함수율 측정",
        ],
        "short": [
            "관개 균일도 점검 및 점적 호스 압력 조정",
            "지대가 낮은 구역의 배수 경로 재설계",
        ],
        "long": [
            "농지 전체 배수 구배 재설계",
            "차기 시즌 관개 일정 데이터 기반 최적화",
        ],
    },
    "개방 수역": {
        "priority": [
            "수체 영역 현장 확인 및 즉시 배수 작업 실시",
            "포도 뿌리 호흡 저해 방지를 위한 토양 통기 점검",
        ],
        "short": [
            "배수 시설 보강 및 추가 배수로 시공 검토",
            "수체 발생 원인 분석 (강우, 지하수, 관개 과다 등)",
        ],
        "long": [
            "농지 전체 배수 시스템 재설계",
            "수체 발생 빈발 구역에 영구 배수 시설 설치",
        ],
    },
    "작물 절정기": {
        "priority": [
            "현행 관개·시비 관리 수준 유지",
            "착색·당도 진행 상황 정기 점검",
        ],
        "short": [
            "수확기 진입 전 품질 균일도 모니터링",
            "병해충 발생 여부 정기 점검",
        ],
        "long": [
            "수확 후 토양 영양 회복 계획 수립",
            "차기 시즌 적정 부하 조절 계획",
        ],
    },
    "건강한 작물": {
        "priority": [
            "현재 식생 상태 양호, 정기 관리 지속",
            "이상 징후 조기 발견을 위한 주간 순회",
        ],
        "short": [
            "생육 단계에 맞춘 비배 관리 계획 수립",
            "병해충 예찰 활동 정기 실시",
        ],
        "long": [
            "수확기까지 정기 모니터링 체계 유지",
            "월 1회 다중 분광 촬영으로 추이 추적",
        ],
    },
}


# ============================================================
# 헬퍼 함수
# ============================================================
def _format_number(value: float, decimals: int = 3) -> str:
    return f"**{value:.{decimals}f}**"


def _next_capture_date(analysis_date: str, days: int = 14) -> str:
    try:
        dt = datetime.strptime(analysis_date, "%Y-%m-%d")
        return (dt + timedelta(days=days)).strftime("%Y-%m-%d")
    except ValueError:
        return f"분석 기준일 + {days}일"


def _aggregate_recommendations(verdicts: list) -> dict:
    combined = {"priority": [], "short": [], "long": []}
    seen = {"priority": set(), "short": set(), "long": set()}
    
    for v in verdicts:
        if v in RECOMMENDATIONS:
            for level in ["priority", "short", "long"]:
                for rec in RECOMMENDATIONS[v][level]:
                    if rec not in seen[level]:
                        combined[level].append(rec)
                        seen[level].add(rec)
    
    return combined


def _group_zones_by_variety(zones: dict) -> dict:
    """
    구역명에서 품종을 추출해 그룹화
    zones 키는 farm_id, 농장명은 data["farm_name"]에서 읽음
    """
    groups = defaultdict(list)
    for farm_id, data in zones.items():
        farm_name = data.get("farm_name", str(farm_id))
        variety = farm_name.split("-")[0]
        groups[variety].append((farm_id, farm_name, data))
    
    grouped = {}
    for variety, farm_list in groups.items():
        index_means = defaultdict(list)
        for farm_id, farm_name, data in farm_list:
            for idx, stats in data.get("indices", {}).items():
                index_means[idx].append(stats["mean"])
        
        grouped[variety] = {
            "farm_count": len(farm_list),
            "farm_labels": [fn for fid, fn, _ in farm_list],   # ID 제거, 농장명만
            "indices": {
                idx: round(float(np.mean(vals)), 3)
                for idx, vals in index_means.items()
            }
        }
    return grouped


# ============================================================
# 각 섹션 생성 함수
# ============================================================
def _build_summary(overall: dict, zone_count: int = 0) -> str:
    verdicts = {idx: judge(idx, stats["mean"]) for idx, stats in overall.items()
                if isinstance(stats, dict) and "mean" in stats}
    
    priority_categories = ["개방 수역", "토양·인공물", "스트레스 작물", "습윤·침수 가능"]
    concerns = [v for v in verdicts.values() if v in priority_categories]
    
    ndvi_value = overall.get("NDVI", {}).get("mean", 0)
    ndvi_verdict = verdicts.get("NDVI", "")
    
    lines = ["> **[핵심 요약]**"]
    lines.append(f"> 전체 농장의 평균 NDVI는 {_format_number(ndvi_value)}로 **{ndvi_verdict}** 상태입니다.")
    
    if concerns:
        unique_concerns = list(dict.fromkeys(concerns))
        lines.append(f"> 다만 {', '.join(unique_concerns)} 등 일부 지수에서 주의가 필요한 신호가 감지되었습니다.")
    else:
        lines.append("> 전체 지수가 정상 범위에 있어 현재 관리 수준을 유지하시면 됩니다.")
    
    if zone_count > 0:
        lines.append(f"> 총 **{zone_count}개 농장** 구역을 개별 분석하여 권고 조치를 도출했습니다.")
    
    return "\n".join(lines)


def _build_index_table(overall: dict) -> str:
    lines = ["| 지수명 | 측정값 | 판정 | 해석 |"]
    lines.append("| --- | --- | --- | --- |")
    
    for idx in ["NDVI", "GNDVI", "NDRE", "LCI", "OSAVI", "NDWI"]:
        if idx not in overall:
            continue
        stats = overall[idx]
        if not isinstance(stats, dict) or "mean" not in stats:
            continue
        
        value = stats["mean"]
        verdict = judge(idx, value)
        desc = INDEX_DESCRIPTIONS.get(idx, "")
        
        lines.append(
            f"| **{idx}** | {_format_number(value)} | **{verdict}** | {desc} |"
        )
    
    return "\n".join(lines)


def _build_index_detail(overall: dict) -> str:
    lines = []
    
    for idx in ["NDVI", "GNDVI", "NDRE", "LCI", "OSAVI", "NDWI"]:
        if idx not in overall:
            continue
        stats = overall[idx]
        if not isinstance(stats, dict) or "mean" not in stats:
            continue
        
        value = stats["mean"]
        verdict = judge(idx, value)
        interpretation = CATEGORY_INTERPRETATION.get(verdict, "")
        
        lines.append(f"### {idx}")
        lines.append("")
        lines.append(f"측정 평균값은 {_format_number(value)}로 **{verdict}** 카테고리에 해당합니다.")
        if "median" in stats:
            lines.append(f"중앙값 {_format_number(stats['median'])}, 표준편차 {_format_number(stats.get('std', 0))}로 분포가 측정되었습니다.")
        lines.append("")
        lines.append(interpretation)
        lines.append("")
    
    return "\n".join(lines)


def _build_zone_section(zones: dict) -> str:
    """
    구역별 분석 섹션
    - zones 키는 farm_id (정수, 내부 식별용)
    - 농장명은 data["farm_name"]에서 읽음
    - 보고서 표시에는 농장명만 사용 (ID 노출 안 함)
    """
    if not zones:
        return ""
    
    lines = []
    indices_order = ["NDVI", "GNDVI", "NDRE", "LCI", "OSAVI", "NDWI"]
    
    lines.append(f"## 2-1. 구역별 상세 분석 ({len(zones)}개 농장)")
    lines.append("")
    
    # NDVI 낮은 순 정렬 (주의 농장이 먼저 나오도록)
    sorted_zones = sorted(
        zones.items(),
        key=lambda x: x[1].get("indices", {}).get("NDVI", {}).get("mean", 1.0)
    )
    
    for i, (farm_id, data) in enumerate(sorted_zones, 1):
        farm_name = data.get("farm_name", f"구역 {farm_id}")
        indices = data.get("indices", {})
        
        # ─────────────────────────────────────
        # 하위 섹션 제목 — 농장명만 (ID 제거)
        # ─────────────────────────────────────
        lines.append(f"### 2-1-{i}. {farm_name}")
        lines.append("")
        
        # ─────────────────────────────────────
        # 지수 표
        # ─────────────────────────────────────
        lines.append("| 지수 | 측정값 | 판정 |")
        lines.append("| --- | --- | --- |")
        
        zone_verdicts = []
        for idx in indices_order:
            if idx not in indices:
                continue
            value = indices[idx]["mean"]
            verdict = judge(idx, value)
            zone_verdicts.append(verdict)
            lines.append(
                f"| **{idx}** | {_format_number(value)} | **{verdict}** |"
            )
        lines.append("")
        
        # ─────────────────────────────────────
        # 종합 판정 한 줄 요약
        # ─────────────────────────────────────
        ndvi_val = indices.get("NDVI", {}).get("mean", 0)
        ndvi_verdict = judge("NDVI", ndvi_val)
        
        summary = _build_zone_summary(indices, ndvi_verdict)
        if summary:
            lines.append(f"**종합 판정:** {summary}")
            lines.append("")
        
        # ─────────────────────────────────────
        # 필요 조치
        # ─────────────────────────────────────
        zone_recs = _aggregate_recommendations(list(set(zone_verdicts)))
        
        lines.append("**필요 조치:**")
        lines.append("")
        
        if zone_recs["priority"]:
            lines.append("*우선 조치 (1주 이내)*")
            for r in zone_recs["priority"][:3]:
                lines.append(f"- {r}")
            lines.append("")
        
        if zone_recs["short"]:
            lines.append("*단기 조치 (2~3주)*")
            for r in zone_recs["short"][:2]:
                lines.append(f"- {r}")
            lines.append("")
        
        if not zone_recs["priority"] and not zone_recs["short"]:
            lines.append("- 별도 조치 없음, 현행 관리 수준 유지")
            lines.append("")
        
        lines.append("---")
        lines.append("")
    
    return "\n".join(lines)


def _build_zone_summary(indices: dict, ndvi_verdict: str) -> str:
    """구역 지수 조합으로 한 줄 종합 판정 생성"""
    if not indices:
        return ""
    
    issues = []
    
    ndre_val = indices.get("NDRE", {}).get("mean", 1.0)
    lci_val  = indices.get("LCI", {}).get("mean", 1.0)
    if ndre_val < 0.3 and lci_val < 0.3:
        issues.append("질소 결핍 의심")
    
    osavi_val = indices.get("OSAVI", {}).get("mean", 1.0)
    ndvi_val  = indices.get("NDVI", {}).get("mean", 0)
    if osavi_val < 0.3 and ndvi_val >= 0.4:
        issues.append("결주·식재 밀도 문제 가능")
    
    ndwi_val = indices.get("NDWI", {}).get("mean", -1.0)
    if ndwi_val >= 0.3:
        issues.append("수체 또는 침수 영역 존재")
    elif ndwi_val >= 0:
        issues.append("습윤·배수 점검 필요")
    
    base = f"전반적으로 **{ndvi_verdict}** 상태"
    
    if issues:
        return base + " — " + ", ".join(issues)
    else:
        return base + " — 추가 우려 사항 없음"


def _build_conclusion(overall: dict, analysis_date: str, zones: dict = None) -> str:
    next_date = _next_capture_date(analysis_date, days=14)
    
    ndvi = overall.get("NDVI", {}).get("mean", 0)
    ndvi_verdict = judge("NDVI", ndvi)
    
    lines = ["> **[종합 의견]**"]
    lines.append(f"> 본 분석은 {analysis_date} 기준 다중 분광 드론 촬영 데이터를 바탕으로 작성되었습니다.")
    lines.append(f"> 전체 평균 NDVI {_format_number(ndvi)}({ndvi_verdict})로 측정되었으며, 위 권고 조치에 따라 단계별로 대응하시기 바랍니다.")
    
    if zones:
        lines.append(f"> 총 **{len(zones)}개 구역**에 대한 개별 분석 결과를 참고하여 구역별 차별 관리를 권장합니다.")
    
    lines.append(f">")
    lines.append(f"> **후속 촬영 권장일: {next_date}** (분석 기준일 +14일)")
    
    return "\n".join(lines)


# ============================================================
# 메인 함수
# ============================================================
def generate_report(
    metadata: dict,
    farm_name: str,
    analysis_date: str,
    crop_type: str = "포도",
    **kwargs,
) -> str:
    """규칙 기반 농업 관리 권고 보고서 생성"""
    if "overall" in metadata:
        overall = metadata["overall"]
        zones = metadata.get("zones", {})
    else:
        overall = metadata
        zones = {}
    
    print(f"  보고서 작성 중 (구역 수: {len(zones)})...", end="", flush=True)
    
    sections = []
    
    # 표지
    sections.append(f"# {farm_name} - 식생 지수 농업 관리 권고 보고서")
    sections.append("")
    sections.append(
        f"**분석 기준일:** {analysis_date}  |  "
        f"**작물:** {crop_type}  |  "
        f"**촬영 방법:** 다중 분광 드론 (RGB·NIR·RedEdge)"
    )
    sections.append("")
    
    # 핵심 요약
    sections.append(_build_summary(overall, zone_count=len(zones)))
    sections.append("")
    
    # §1 식생 지수 현황
    sections.append("## 1. 식생 지수 현황")
    sections.append("")
    sections.append(_build_index_table(overall))
    sections.append("")
    
    # §2 상세 해석
    sections.append("## 2. 식생 지수 상세 해석")
    sections.append("")
    sections.append(_build_index_detail(overall))
    
    # 구역별 분석 (있을 때만)
    if zones:
        sections.append(_build_zone_section(zones))
    
    # §3 결론 및 종합 의견
    sections.append("## 3. 결론 및 종합 의견")
    sections.append("")
    sections.append(_build_conclusion(overall, analysis_date, zones))
    sections.append("")
    
    print(" 완료")
    return "\n".join(sections)


# ============================================================
# 단독 실행 테스트
# ============================================================
if __name__ == "__main__":
    import sys
    from datetime import datetime
    from utils.extract_metadata import extract_all_indices, parse_date_from_dirname
    
    if len(sys.argv) < 2:
        print("사용법: python -m utils.report_builder <TIF_디렉토리>")
        sys.exit(1)
    
    tif_dir = sys.argv[1]
    print(f"분석 폴더: {tif_dir}\n")
    
    overall = extract_all_indices(tif_dir)
    if not overall:
        print("⚠️  추출된 지수가 없습니다.")
        sys.exit(1)
    
    try:
        analysis_date = parse_date_from_dirname(tif_dir)
    except ValueError:
        analysis_date = datetime.now().strftime("%Y-%m-%d")
    
    report = generate_report(
        metadata={"overall": overall},
        farm_name="NIKI Hills Winery",
        analysis_date=analysis_date,
    )
    print("\n" + "=" * 70)
    print(report)