"""
농장 구역(폴리곤)별 식생 지수 통계 추출
- API 응답에서 farmAreas 파싱
- 좌표 순서 정규화 ([위도, 경도] → [경도, 위도])
- WGS84 → TIF CRS 변환
- rasterio.mask로 구역별 픽셀 추출
- TIF 영역 밖 농장 자동 필터링
- 사이트(A/B) 단위 분리 지원: TIF 파일명의 _A / _B 접미사로 구분
- 결과 딕셔너리 키는 farm_id (정수) — 동명 농장 중복 방지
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


def parse_farm_areas(api_response: dict | str) -> list:
    """
    API 응답을 구역 목록으로 파싱
    - 좌표 순서를 [위도, 경도] → [경도, 위도]로 정규화
    """
    if isinstance(api_response, str):
        api_response = json.loads(api_response)
    
    farms = []
    for area in api_response.get("farmAreas", []):
        original_coords = area["polygon"]["coordinates"]
        normalized_rings = []
        for ring in original_coords:
            normalized_ring = [[pt[1], pt[0]] for pt in ring]
            normalized_rings.append(normalized_ring)
        
        polygon_geojson = {
            "type": "Polygon",
            "coordinates": normalized_rings,
        }
        
        center_lat = area["center"]["x"]
        center_lng = area["center"]["y"]
        
        farms.append({
            "farm_id":       area["farmId"],
            "farm_name":     area["farmName"],
            "center":        [center_lng, center_lat],
            "polygon_wgs84": polygon_geojson,
        })
    
    return farms


def reproject_polygon(geom_wgs84: dict, target_crs: str) -> dict:
    """WGS84 폴리곤을 TIF의 좌표계로 변환"""
    return transform_geom("EPSG:4326", target_crs, geom_wgs84)


def filter_farms_within_tif_extent(
    farms: list,
    tif_path: str | Path,
    buffer_ratio: float = 0.0,
) -> list:
    """TIF 영역과 겹치는 농장만 필터링"""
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
            return None
        
        band = clipped[0].astype('float32')
        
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


def find_tif_for_index(
    tif_dir: Path,
    index_name: str,
    site: str = None,
) -> Path | None:
    """
    폴더에서 지수에 해당하는 TIF 파일 자동 매칭
    
    Args:
        site: "A", "B" 등. 지정 시 _{site} 또는 -{site} 접미사가 붙은 것만.
    """
    if site:
        pattern = re.compile(
            rf'(?:^|[^a-zA-Z]){index_name}[_\-]{site}(?:[^a-zA-Z0-9]|$)',
            re.IGNORECASE,
        )
    else:
        pattern = re.compile(
            rf'(?:^|[^a-zA-Z]){index_name}(?:[^a-zA-Z]|$)',
            re.IGNORECASE,
        )
    
    tif_dir = Path(tif_dir)
    all_tifs = sorted(
        list(tif_dir.glob("*.tif")) + list(tif_dir.glob("*.TIF"))
    )
    for p in all_tifs:
        if pattern.search(p.stem):
            return p
    return None


def analyze_all_zones(
    tif_dir: str | Path,
    farms: list,
    indices: list = None,
    site: str = None,
) -> dict:
    """
    모든 구역 × 모든 지수에 대해 통계 계산
    
    Returns:
        {
          farm_id (int): {                       ← 키는 정수 farm_id
            "farm_id":   int,
            "farm_name": str,
            "center":    [lng, lat],
            "indices":   {"NDVI": {...}, ...}
          }, ...
        }
    """
    if indices is None:
        indices = ["NDVI", "GNDVI", "NDRE", "LCI", "OSAVI", "NDWI"]
    
    tif_dir = Path(tif_dir)
    
    available_tifs = {}
    for idx in indices:
        tif_path = find_tif_for_index(tif_dir, idx, site=site)
        if tif_path is not None:
            available_tifs[idx] = tif_path
    
    if not available_tifs:
        site_tag = f"[사이트 {site}] " if site else ""
        print(f"⚠️  {site_tag}TIF 파일이 없습니다.")
        return {}
    
    first_tif = next(iter(available_tifs.values()))
    with rasterio.open(first_tif) as src:
        target_crs = str(src.crs)
    
    site_tag = f"(사이트 {site}) " if site else ""
    print(f"  {site_tag}대상 좌표계: {target_crs}")
    print(f"  사용 가능 지수: {list(available_tifs.keys())}")
    print(f"  분석 구역 수: {len(farms)}")
    
    result = {}
    fail_count = 0
    
    for i, farm in enumerate(farms, 1):
        farm_id   = farm["farm_id"]
        farm_name = farm["farm_name"]
        print(f"\n▶ [{i}/{len(farms)}] {farm_name} (ID: {farm_id})")
        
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
            # ★ 키를 farm_id로 — 동명 농장 중복 덮어쓰기 방지
            result[farm_id] = {
                "farm_id":   farm_id,
                "farm_name": farm_name,
                "center":    farm["center"],
                "indices":   zone_indices,
            }
        else:
            fail_count += 1
            print(f"    ⚠️  모든 지수가 추출되지 않아 결과에서 제외")
    
    if fail_count:
        print(f"\n  ⚠️  {fail_count}개 구역이 분석되지 않음")
    
    print(f"\n  📊 분석 완료: 입력 {len(farms)}개 → 결과 {len(result)}개")
    
    return result


def print_zone_summary(zone_results: dict):
    """구역별 결과를 비교 표로 출력"""
    if not zone_results:
        print("⚠️  구역 결과가 비어 있습니다.")
        return
    
    standard_order = ["NDVI", "GNDVI", "NDRE", "LCI", "OSAVI", "NDWI"]
    all_indices = set()
    for data in zone_results.values():
        all_indices.update(data["indices"].keys())
    indices = sorted(
        all_indices,
        key=lambda x: standard_order.index(x) if x in standard_order else 99,
    )
    
    name_width = 35
    col_width  = 11
    total_width = name_width + len(indices) * col_width
    
    print("\n" + "=" * total_width)
    print(f"구역별 지수 평균 비교 (총 {len(zone_results)}개 구역)")
    print("=" * total_width)
    
    header = f"{'구역 (ID)':<{name_width}}"
    for idx in indices:
        header += f"{idx:>{col_width}}"
    print(header)
    print("─" * total_width)
    
    # farm_id 순으로 정렬
    for farm_id, data in sorted(zone_results.items()):
        farm_name = data.get("farm_name", "?")
        display = f"{farm_name} (ID:{farm_id})"[:name_width - 1]
        row = f"{display:<{name_width}}"
        for idx in indices:
            if idx in data["indices"]:
                val = data["indices"][idx]["mean"]
                row += f"{val:>{col_width}.3f}"
            else:
                row += f"{'—':>{col_width}}"
        print(row)
    
    print("=" * total_width)
    print()


if __name__ == "__main__":
    import sys
    import os
    from utils.api_keys import get_key
    from utils.farm_api_client import FarmAreaClient
    from utils.extract_metadata import detect_sites
    
    TIF_DIR         = sys.argv[1] if len(sys.argv) > 1 else "."
    API_BASE_URL    = "http://192.168.50.116:8092"
    API_KEY         = get_key("FARM_API_KEY") or ""
    PUBLIC_ORG_CODE = "Z9FI40"
    CACHE_DIR       = "./cache"
    CACHE_TTL_HOURS = 24
    USE_CACHE       = True
    FORCE_SITE      = sys.argv[2] if len(sys.argv) > 2 else None
    
    if not API_KEY:
        print("❌ FARM_API_KEY 환경변수가 설정되어 있지 않습니다.")
        sys.exit(1)
    
    client = FarmAreaClient(
        base_url=API_BASE_URL, api_key=API_KEY,
        cache_dir=CACHE_DIR, cache_ttl_hours=CACHE_TTL_HOURS,
    )
    
    try:
        api_data = client.fetch_farm_areas(
            public_org_code=PUBLIC_ORG_CODE, use_cache=USE_CACHE,
        )
    except RuntimeError as e:
        print(f"❌ API 호출 실패: {e}")
        sys.exit(1)
    
    farms = parse_farm_areas(api_data)
    print(f"전체 농장: {len(farms)}개")
    
    if FORCE_SITE:
        sites = [FORCE_SITE]
    else:
        sites = detect_sites(TIF_DIR) or [None]
    
    for site in sites:
        site_tag = f"[사이트 {site}]" if site else "[단일]"
        print(f"\n{'█'*70}\n█  {site_tag} 분석\n{'█'*70}")
        
        reference_tif = None
        for idx in ["NDVI", "GNDVI", "NDRE", "LCI", "OSAVI", "NDWI"]:
            reference_tif = find_tif_for_index(Path(TIF_DIR), idx, site=site)
            if reference_tif:
                break
        
        if reference_tif is None:
            print(f"⚠️  {site_tag} TIF 파일이 없습니다.")
            continue
        
        print(f"  기준 TIF: {reference_tif.name}")
        farms_in_extent = filter_farms_within_tif_extent(farms, reference_tif)
        print(f"\nTIF 영역 내 농장: {len(farms_in_extent)}개")
        
        for f in farms_in_extent:
            print(f"  - [{f['farm_id']:>3}] {f['farm_name']}")
        
        zone_results = analyze_all_zones(TIF_DIR, farms_in_extent, site=site)
        print_zone_summary(zone_results)