"""
농장 구역(폴리곤)별 식생 지수 통계 추출
- API 응답에서 farmAreas 파싱
- 좌표 순서 정규화 ([위도, 경도] → [경도, 위도])
- WGS84 → TIF CRS 변환
- rasterio.mask로 구역별 픽셀 추출
- TIF 영역 밖 농장 자동 필터링
"""
import json
import re
from pathlib import Path
import numpy as np
import rasterio
from rasterio.mask import mask
from rasterio.warp import transform_geom
from shapely.geometry import shape, box

from utils.extract_metadata import (
    INDEX_VALID_RANGE,
    judge,
    get_category_marker,
)


# ============================================================
# 구역 데이터 파싱
# ============================================================
def parse_farm_areas(api_response: dict | str) -> list:
    """
    API 응답을 구역 목록으로 파싱
    - 좌표 순서를 [위도, 경도] → [경도, 위도]로 정규화
    
    Returns:
        [{"farm_id": int, "farm_name": str, "center": [lng, lat],
          "polygon_wgs84": {GeoJSON Polygon (lng, lat 순)}}, ...]
    """
    if isinstance(api_response, str):
        api_response = json.loads(api_response)
    
    farms = []
    for area in api_response.get("farmAreas", []):
        # 폴리곤 좌표 [lat, lng] → [lng, lat] 변환
        original_coords = area["polygon"]["coordinates"]
        normalized_rings = []
        for ring in original_coords:
            normalized_ring = [[pt[1], pt[0]] for pt in ring]
            normalized_rings.append(normalized_ring)
        
        polygon_geojson = {
            "type": "Polygon",
            "coordinates": normalized_rings,
        }
        
        # 중심점도 정규화 (x=lat, y=lng → lng, lat)
        center_lat = area["center"]["x"]
        center_lng = area["center"]["y"]
        
        farms.append({
            "farm_id":       area["farmId"],
            "farm_name":     area["farmName"],
            "center":        [center_lng, center_lat],
            "polygon_wgs84": polygon_geojson,
        })
    
    return farms


# ============================================================
# 좌표계 변환
# ============================================================
def reproject_polygon(geom_wgs84: dict, target_crs: str) -> dict:
    """WGS84 폴리곤을 TIF의 좌표계로 변환"""
    return transform_geom("EPSG:4326", target_crs, geom_wgs84)


# ============================================================
# TIF 영역 내 농장만 필터링
# ============================================================
def filter_farms_within_tif_extent(
    farms: list,
    tif_path: str | Path,
    buffer_ratio: float = 0.0,
) -> list:
    """
    TIF 영역과 겹치는 농장만 필터링
    
    Args:
        farms:        parse_farm_areas의 결과
        tif_path:     기준이 될 TIF 파일
        buffer_ratio: TIF 영역 확장 비율 (0.1이면 10% 여유)
    
    Returns:
        TIF 영역과 겹치는 농장 리스트
    """
    with rasterio.open(tif_path) as src:
        target_crs = str(src.crs)
        bounds = src.bounds
    
    width  = bounds.right - bounds.left
    height = bounds.top - bounds.bottom
    tif_box = box(
        bounds.left   - width  * buffer_ratio,
        bounds.bottom - height * buffer_ratio,
        bounds.right  + width  * buffer_ratio,
        bounds.top    + height * buffer_ratio,
    )
    
    result = []
    skipped = []
    
    for farm in farms:
        try:
            reprojected = reproject_polygon(farm["polygon_wgs84"], target_crs)
            farm_polygon = shape(reprojected)
            
            if farm_polygon.intersects(tif_box):
                result.append(farm)
            else:
                skipped.append(farm["farm_name"])
        except Exception as e:
            print(f"  ⚠️  {farm['farm_name']} 좌표 변환 실패: {e}")
            skipped.append(farm["farm_name"])
    
    if skipped:
        print(f"  ⚠️  TIF 영역 밖 농장 {len(skipped)}개 제외:")
        for name in skipped[:5]:
            print(f"      - {name}")
        if len(skipped) > 5:
            print(f"      ... 외 {len(skipped) - 5}개")
    
    return result


# ============================================================
# 구역별 통계 추출
# ============================================================
def extract_zone_stats(
    tif_path,
    polygon_geom_in_tif_crs,
    index_name: str = "NDVI",
) -> dict | None:
    """단일 TIF에서 폴리곤 영역만 잘라 통계 추출"""
    valid_range = INDEX_VALID_RANGE.get(index_name, (-1, 1))
    
    with rasterio.open(tif_path) as src:
        try:
            clipped, _ = mask(
                src,
                [polygon_geom_in_tif_crs],
                crop=True,
                filled=True,
                nodata=src.nodata,
            )
        except ValueError:
            # 폴리곤이 TIF 영역 밖에 있을 때
            return None
        
        band = clipped[0].astype('float32')
        
        # 마스킹: NoData + NaN + 비정상 범위
        mask_arr = np.zeros_like(band, dtype=bool)
        if src.nodata is not None:
            mask_arr |= (band == src.nodata)
        mask_arr |= np.isnan(band)
        mask_arr |= (band < valid_range[0]) | (band > valid_range[1])
        if index_name != "NDWI":
            mask_arr |= (band == 0)
        
        valid = band[~mask_arr]
        if valid.size == 0:
            return None
        
        return {
            "mean":   round(float(valid.mean()), 3),
            "median": round(float(np.median(valid)), 3),
            "std":    round(float(valid.std()), 3),
            "p25":    round(float(np.percentile(valid, 25)), 3),
            "p75":    round(float(np.percentile(valid, 75)), 3),
            "pixel_count": int(valid.size),
        }


def find_tif_for_index(tif_dir: Path, index_name: str) -> Path | None:
    """폴더에서 지수에 해당하는 TIF 파일 자동 매칭 (단어 경계 기반)"""
    pattern = re.compile(
        rf'(?:^|[^a-zA-Z]){index_name}(?:[^a-zA-Z]|$)',
        re.IGNORECASE,
    )
    tif_dir = Path(tif_dir)
    all_tifs = list(tif_dir.glob("*.tif")) + list(tif_dir.glob("*.TIF"))
    for p in all_tifs:
        if pattern.search(p.stem):
            return p
    return None


def analyze_all_zones(
    tif_dir: str | Path,
    farms: list,
    indices: list = None,
) -> dict:
    """
    모든 구역 × 모든 지수에 대해 통계 계산
    
    Returns:
        {
          "farm_name": {
            "farm_id": int,
            "center": [lng, lat],
            "indices": {"NDVI": {...}, "GNDVI": {...}, ...}
          }, ...
        }
    """
    if indices is None:
        indices = ["NDVI", "GNDVI", "NDRE", "LCI", "OSAVI", "NDWI"]
    
    tif_dir = Path(tif_dir)
    
    # 사용 가능한 지수 TIF만 미리 매핑
    available_tifs = {}
    for idx in indices:
        tif_path = find_tif_for_index(tif_dir, idx)
        if tif_path is not None:
            available_tifs[idx] = tif_path
    
    if not available_tifs:
        print("⚠️  TIF 파일이 없습니다.")
        return {}
    
    # 기준 좌표계
    first_tif = next(iter(available_tifs.values()))
    with rasterio.open(first_tif) as src:
        target_crs = str(src.crs)
    
    print(f"  대상 좌표계: {target_crs}")
    print(f"  사용 가능 지수: {list(available_tifs.keys())}")
    print(f"  분석 구역 수: {len(farms)}")
    
    result = {}
    fail_count = 0
    
    for i, farm in enumerate(farms, 1):
        farm_name = farm["farm_name"]
        print(f"\n▶ [{i}/{len(farms)}] {farm_name} (ID: {farm['farm_id']})")
        
        try:
            polygon_reprojected = reproject_polygon(farm["polygon_wgs84"], target_crs)
        except Exception as e:
            print(f"    ❌ 좌표 변환 실패: {e}")
            fail_count += 1
            continue
        
        zone_indices = {}
        for idx, tif_path in available_tifs.items():
            try:
                stats = extract_zone_stats(tif_path, polygon_reprojected, index_name=idx)
            except Exception as e:
                print(f"    ⚠️  {idx} 계산 실패: {e}")
                continue
            
            if stats:
                verdict = judge(idx, stats["mean"])
                stats["verdict"] = verdict
                zone_indices[idx] = stats
                marker = get_category_marker(verdict)
                print(f"    {idx:<6} {stats['mean']:>7.3f}  {marker} {verdict}  "
                      f"({stats['pixel_count']:,} px)")
            else:
                print(f"    {idx:<6}   N/A   (영역 외 또는 유효 픽셀 없음)")
        
        if zone_indices:
            result[farm_name] = {
                "farm_id":  farm["farm_id"],
                "center":   farm["center"],
                "indices":  zone_indices,
            }
        else:
            fail_count += 1
            print(f"    ⚠️  모든 지수가 추출되지 않아 결과에서 제외")
    
    if fail_count:
        print(f"\n  ⚠️  {fail_count}개 구역이 분석되지 않음 (TIF 영역 외 또는 데이터 없음)")
    
    return result


# ============================================================
# 결과 요약 출력
# ============================================================
def print_zone_summary(zone_results: dict):
    """구역별 결과를 비교 표로 출력"""
    if not zone_results:
        print("⚠️  구역 결과가 비어 있습니다.")
        return
    
    # 모든 지수 목록 (표준 순서 유지)
    standard_order = ["NDVI", "GNDVI", "NDRE", "LCI", "OSAVI", "NDWI"]
    all_indices = set()
    for data in zone_results.values():
        all_indices.update(data["indices"].keys())
    indices = sorted(
        all_indices,
        key=lambda x: standard_order.index(x) if x in standard_order else 99,
    )
    
    # 비교 표
    name_width = 30
    col_width  = 11
    total_width = name_width + len(indices) * col_width
    
    print("\n" + "=" * total_width)
    print(f"구역별 지수 평균 비교 (총 {len(zone_results)}개 구역)")
    print("=" * total_width)
    
    # 헤더
    header = f"{'구역':<{name_width}}"
    for idx in indices:
        header += f"{idx:>{col_width}}"
    print(header)
    print("─" * total_width)
    
    # 각 구역 (이름이 길면 자르기)
    for farm_name, data in zone_results.items():
        display_name = farm_name[:name_width - 2]
        row = f"{display_name:<{name_width}}"
        for idx in indices:
            if idx in data["indices"]:
                val = data["indices"][idx]["mean"]
                row += f"{val:>{col_width}.3f}"
            else:
                row += f"{'—':>{col_width}}"
        print(row)
    
    print("=" * total_width)
    print()


# ============================================================
# 단독 실행 테스트 (실시간 API 호출)
# ============================================================
if __name__ == "__main__":
    import sys
    import os
    from utils.farm_api_client import FarmAreaClient, filter_farms
    
    # ────────────── 설정 ──────────────
    TIF_DIR         = sys.argv[1] if len(sys.argv) > 1 else "."
    API_BASE_URL    = "http://192.168.50.116:8092"
    API_KEY         = os.environ.get("FARM_API_KEY", "")
    PUBLIC_ORG_CODE = "Z9FI40"
    CACHE_DIR       = "./cache"
    CACHE_TTL_HOURS = 24
    USE_CACHE       = True
    EXCLUDE_TEST    = True
    # ──────────────────────────────────
    
    if not API_KEY:
        print("❌ FARM_API_KEY 환경변수가 설정되어 있지 않습니다.")
        print("   export FARM_API_KEY='...' 로 설정하세요.")
        sys.exit(1)
    
    # 1) API 호출
    print("=" * 70)
    print("[1/4] 농장 구역 정보 API 조회")
    print("=" * 70)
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
        sys.exit(1)
    
    raw_farms = api_data["farmAreas"]
    print(f"\n전체 농장: {len(raw_farms)}개")
    
    # 2) 필터링 (테스트 농장 제외)
    print("\n" + "=" * 70)
    print("[2/4] 농장 필터링")
    print("=" * 70)
    filtered_farms = filter_farms(raw_farms, exclude_test=EXCLUDE_TEST)
    print(f"필터링 후: {len(filtered_farms)}개 (테스트 제외: {EXCLUDE_TEST})")
    
    farms = parse_farm_areas({"farmAreas": filtered_farms})
    
    # 3) TIF 영역 내 농장만 선별
    print("\n" + "=" * 70)
    print("[3/4] TIF 영역 내 농장 선별")
    print("=" * 70)
    
    reference_tif = None
    for idx in ["NDVI", "GNDVI", "NDRE", "LCI", "OSAVI", "NDWI"]:
        reference_tif = find_tif_for_index(Path(TIF_DIR), idx)
        if reference_tif:
            break
    
    if reference_tif is None:
        print(f"❌ {TIF_DIR}에 TIF 파일이 없습니다.")
        sys.exit(1)
    
    print(f"  기준 TIF: {reference_tif.name}")
    farms_in_extent = filter_farms_within_tif_extent(farms, reference_tif)
    print(f"\nTIF 영역 내 농장: {len(farms_in_extent)}개")
    
    if not farms_in_extent:
        print("❌ TIF 영역과 겹치는 농장이 없습니다.")
        sys.exit(1)
    
    for f in farms_in_extent:
        print(f"  - [{f['farm_id']:>3}] {f['farm_name']}")
    
    # 4) 구역별 분석
    print("\n" + "=" * 70)
    print("[4/4] 구역별 식생 지수 분석")
    print("=" * 70)
    zone_results = analyze_all_zones(TIF_DIR, farms_in_extent)
    print_zone_summary(zone_results)