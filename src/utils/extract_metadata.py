"""
TIF 파일에서 식생 지수 통계를 추출하고 카테고리 판정을 산출
- 식생 지수 (NDVI/GNDVI/NDRE/LCI/OSAVI): 5단계 분류
  작물 절정기 / 건강한 작물 / 스트레스 / 토양·인공물 / 물·눈
- 수분 지수 (NDWI): 4단계 분류
  개방 수역 / 습윤·침수 / 토양·식생 / 건물·아스팔트
- 사이트(A/B) 단위 분리 지원: TIF 파일명의 _A / _B 접미사로 구분
"""
import re
import rasterio
import numpy as np
from datetime import datetime
from pathlib import Path


# ============================================================
# 지수별 유효 범위 (-1 ~ 1)
# ============================================================
INDEX_VALID_RANGE = {
    "NDVI":  (-1, 1),
    "GNDVI": (-1, 1),
    "NDRE":  (-1, 1),
    "LCI":   (-1, 1),
    "OSAVI": (-1, 1),
    "NDWI":  (-1, 1),
}

# ============================================================
# 식생 지수 카테고리 (높을수록 식생 활력 강함)
# 임계치는 각 카테고리의 하한값. 표시는 상한 미만까지 포함.
# ============================================================
VEGETATION_CATEGORIES = [
    # (하한, 라벨)
    (0.7,  "작물 절정기"),
    (0.4,  "건강한 작물"),
    (0.2,  "스트레스 작물"),
    (-0.1, "토양·인공물"),
    (-1.0, "물·눈"),
]

# ============================================================
# NDWI 카테고리 (높을수록 수체)
# ============================================================
NDWI_CATEGORIES = [
    (0.3,  "개방 수역"),
    (0.0,  "습윤·침수 가능"),
    (-0.2, "토양·식생"),
    (-1.0, "건물·아스팔트"),
]

VEGETATION_INDICES = {"NDVI", "GNDVI", "NDRE", "LCI", "OSAVI", "NDWI"}

# ============================================================
# 폴더명에서 날짜 추출
# ============================================================
def parse_date_from_dirname(tif_dir: str) -> str:
    """
    폴더명에서 날짜를 추출해 'YYYY-MM-DD' 반환.
    YYYYMMDD 우선, 실패 시 YYMMDD 시도.
    
    예시:
        250610nikiA       → 2025-06-10
        20250610nikiA     → 2025-06-10
        niki_250610       → 2025-06-10
        250610            → 2025-06-10
    """
    dirname = Path(tif_dir).name
    
    # YYYYMMDD 우선
    m = re.search(r'(?<!\d)(\d{8})(?!\d)', dirname)
    if m:
        try:
            return datetime.strptime(m.group(1), "%Y%m%d").strftime("%Y-%m-%d")
        except ValueError:
            pass
    
    # YYMMDD
    m = re.search(r'(?<!\d)(\d{6})(?!\d)', dirname)
    if m:
        try:
            return datetime.strptime(m.group(1), "%y%m%d").strftime("%Y-%m-%d")
        except ValueError:
            pass
    
    raise ValueError(f"폴더명에서 날짜를 추출할 수 없음: {dirname}")


# ============================================================
# 사이트 자동 감지
# ============================================================
def detect_sites(tif_dir) -> list:
    """
    폴더 내 TIF 파일명에서 _A / _B 접미사를 스캔해
    실제 존재하는 사이트 식별자 목록을 반환.
    
    반환 예시:
        ["A", "B"]   둘 다 있는 경우
        ["A"]        A만 있는 경우
        []           접미사가 없는 경우 (구버전 호환)
    """
    tif_dir = Path(tif_dir)
    all_tifs = list(tif_dir.glob("*.tif")) + list(tif_dir.glob("*.TIF"))
    
    sites = set()
    pattern = re.compile(r'_([A-Z])(?:[^a-zA-Z0-9]|$)', re.IGNORECASE)
    for p in all_tifs:
        m = pattern.search(p.stem)
        if m:
            sites.add(m.group(1).upper())
    
    return sorted(sites)


# ============================================================
# 판정 함수
# ============================================================
def judge(index_name: str, value: float) -> str:
    """측정값에 대한 카테고리 판정 반환"""
    if index_name in VEGETATION_INDICES:
        for threshold, label in VEGETATION_CATEGORIES:
            if value >= threshold:
                return label
        return "범위 외"
    
    if index_name == "NDWI":
        for threshold, label in NDWI_CATEGORIES:
            if value >= threshold:
                return label
        return "범위 외"
    
    return "N/A"


def get_category_marker(category: str) -> str:
    """카테고리별 이모지 마커"""
    markers = {
        # 식생 지수
        "작물 절정기":      "🟢",
        "건강한 작물":      "🟢",
        "스트레스 작물":    "🟡",
        "토양·인공물":      "🟠",
        "물·눈":            "🔵",
        # NDWI
        "개방 수역":        "🔵",
        "습윤·침수 가능":   "🟡",
        "토양·식생":        "🟢",
        "건물·아스팔트":    "🟠",
        # 기타
        "범위 외":          "⚪",
        "N/A":              "⚪",
    }
    return markers.get(category, "  ")


# ============================================================
# TIF 통계 추출
# ============================================================
def extract_index_stats(tif_path, index_name: str = "NDVI") -> dict | None:
    """
    단일 TIF에서 통계 추출
    - NoData, NaN, 비정상 범위 픽셀은 마스킹
    - NDWI 외 지수는 0 픽셀(빈 영역)도 마스킹
    """
    valid_range = INDEX_VALID_RANGE.get(index_name, (-1, 1))
    
    with rasterio.open(tif_path) as src:
        band = src.read(1).astype('float32')
        
        mask = np.zeros_like(band, dtype=bool)
        if src.nodata is not None:
            mask |= (band == src.nodata)
        mask |= np.isnan(band)
        mask |= (band < valid_range[0]) | (band > valid_range[1])
        
        # NDWI는 0이 의미 있는 값일 수 있으므로 0 마스킹은 다른 지수에만 적용
        if index_name != "NDWI":
            mask |= (band == 0)
        
        valid = band[~mask]
        if valid.size == 0:
            return None
        
        return {
            "mean":   round(float(valid.mean()), 3),
            "median": round(float(np.median(valid)), 3),
            "std":    round(float(valid.std()), 3),
            "min":    round(float(valid.min()), 3),
            "max":    round(float(valid.max()), 3),
            "p25":    round(float(np.percentile(valid, 25)), 3),
            "p75":    round(float(np.percentile(valid, 75)), 3),
            "valid_pixel_ratio": round(float(valid.size / band.size), 3),
            "crs":        str(src.crs),
            "resolution": [round(r, 4) for r in src.res],
            "size":       [src.width, src.height],
        }


def extract_all_indices(tif_dir, indices: list = None, site: str = None) -> dict:
    """
    폴더에서 지수별 TIF를 자동 매칭하여 통계 추출
    
    Args:
        tif_dir: TIF 파일이 있는 폴더
        indices: 추출할 지수 목록 (기본: 전체 6개)
        site:    사이트 식별자 ("A", "B" 등). 지정 시 파일명에 _{site} 접미사가
                 붙은 TIF만 매칭. None이면 사이트 구분 없이 전체.
    
    예시:
        NDVI_A.tif, NDVI_B.tif가 있을 때
        - site="A" → NDVI_A.tif 매칭
        - site=None → 첫 번째로 발견되는 NDVI*.tif 매칭 (구버전 호환)
    """
    if indices is None:
        indices = ["NDVI", "GNDVI", "NDRE", "LCI", "OSAVI", "NDWI"]
    
    tif_dir = Path(tif_dir)
    all_tifs = list(tif_dir.glob("*.tif")) + list(tif_dir.glob("*.TIF"))
    result = {}
    
    for idx in indices:
        # 단어 경계 기반 정확 매칭 (NDVI/GNDVI 충돌 방지)
        if site:
            # 사이트 접미사 필수: NDVI_A, NDVI-A 등
            pattern = re.compile(
                rf'(?:^|[^a-zA-Z]){idx}[_\-]{site}(?:[^a-zA-Z0-9]|$)',
                re.IGNORECASE
            )
        else:
            pattern = re.compile(
                rf'(?:^|[^a-zA-Z]){idx}(?:[^a-zA-Z]|$)',
                re.IGNORECASE
            )
        
        candidates = sorted([
            p for p in all_tifs
            if pattern.search(p.stem)
        ])
        
        if candidates:
            site_tag = f" [{site}]" if site else ""
            print(f"✓ {idx}{site_tag}: {candidates[0].name}")
            stats = extract_index_stats(candidates[0], index_name=idx)
            if stats:
                result[idx] = stats
        else:
            site_tag = f" [{site}]" if site else ""
            print(f"✗ {idx}{site_tag}: 파일 없음")
    
    return result


# ============================================================
# 메타데이터 출력 (검토용)
# ============================================================
def print_metadata_summary(metadata: dict):
    """메타데이터를 보기 좋게 출력 (카테고리 판정 포함)"""
    if not metadata:
        print("⚠️  메타데이터가 비어 있습니다.")
        return
    
    print("\n" + "─" * 88)
    print(f"{'지수':<8}{'평균':>10}{'중앙값':>10}{'표준편차':>10}"
          f"{'P25':>10}{'P75':>10}   {'판정':<20}")
    print("─" * 88)
    
    for idx, stats in metadata.items():
        verdict = judge(idx, stats["mean"])
        marker = get_category_marker(verdict)
        print(
            f"{idx:<8}"
            f"{stats['mean']:>10.3f}"
            f"{stats['median']:>10.3f}"
            f"{stats['std']:>10.3f}"
            f"{stats['p25']:>10.3f}"
            f"{stats['p75']:>10.3f}"
            f"   {marker} {verdict}"
        )
    print("─" * 88)
    
    # 데이터 품질 경고
    quality_warnings = []
    for idx, stats in metadata.items():
        if stats["valid_pixel_ratio"] < 0.3:
            quality_warnings.append(
                f"  ⚠️  {idx}: 유효 픽셀 비율 {stats['valid_pixel_ratio']*100:.1f}% "
                f"(50% 미만은 신뢰도 낮음)"
            )
        if stats["std"] > 0.5:
            quality_warnings.append(
                f"  ⚠️  {idx}: 표준편차 {stats['std']:.3f}이 비정상적으로 높음 "
                f"(스케일링·마스킹 점검 필요)"
            )
    
    if quality_warnings:
        print("\n[데이터 품질 경고]")
        for w in quality_warnings:
            print(w)
    
    # 복합 판정 힌트
    hints = _generate_hints(metadata)
    if hints:
        print("\n[복합 판정 힌트]")
        for h in hints:
            print(f"  {h}")
    print()


def _generate_hints(metadata: dict) -> list:
    """복합 판정 원칙에 따른 힌트 생성"""
    hints = []
    
    # 비식생/토양 가능 (식생지수가 -0.1~0.2)
    soil_indices = []
    for idx in VEGETATION_INDICES:
        if idx in metadata:
            v = metadata[idx]["mean"]
            if -0.1 <= v < 0.2:
                soil_indices.append(f"{idx}({v:.2f})")
    if soil_indices:
        hints.append(f"🟠 비식생/토양 가능 영역 의심: {', '.join(soil_indices)}")
    
    # 스트레스 후보 (식생지수가 0.2~0.4)
    stress_indices = []
    for idx in VEGETATION_INDICES:
        if idx in metadata:
            v = metadata[idx]["mean"]
            if 0.2 <= v < 0.4:
                stress_indices.append(f"{idx}({v:.2f})")
    if stress_indices:
        hints.append(f"🟡 스트레스 후보 (식생 약화): {', '.join(stress_indices)}")
    
    # 매우 조밀한 생육 (식생지수가 0.7 이상)
    peak_indices = []
    for idx in VEGETATION_INDICES:
        if idx in metadata:
            v = metadata[idx]["mean"]
            if v >= 0.7:
                peak_indices.append(f"{idx}({v:.2f})")
    if peak_indices:
        hints.append(f"🟢 매우 조밀한 생육 (작물 절정기): {', '.join(peak_indices)}")
    
    # 수역/침수 가능
    if "NDWI" in metadata:
        ndwi_v = metadata["NDWI"]["mean"]
        if ndwi_v >= 0.3:
            hints.append(f"🔵 수역 후보: NDWI {ndwi_v:.2f} (개방 수역 가능)")
        elif ndwi_v >= 0.0:
            hints.append(f"🟡 습윤/침수 후보: NDWI {ndwi_v:.2f} (배수 점검 권장)")
    
    return hints


# ============================================================
# 단독 실행 시 테스트
# ============================================================
if __name__ == "__main__":
    import sys
    
    if len(sys.argv) > 1:
        tif_dir = sys.argv[1]
    else:
        tif_dir = "."
    
    site = sys.argv[2] if len(sys.argv) > 2 else None
    
    print(f"분석 폴더: {Path(tif_dir).absolute()}")
    
    sites = detect_sites(tif_dir)
    print(f"감지된 사이트: {sites if sites else '(접미사 없음)'}")
    
    if site:
        print(f"\n[사이트 {site}]")
        metadata = extract_all_indices(tif_dir, site=site)
        print_metadata_summary(metadata)
    elif sites:
        for s in sites:
            print(f"\n[사이트 {s}]")
            metadata = extract_all_indices(tif_dir, site=s)
            print_metadata_summary(metadata)
    else:
        metadata = extract_all_indices(tif_dir)
        print_metadata_summary(metadata)