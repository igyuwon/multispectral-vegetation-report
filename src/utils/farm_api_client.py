"""
농장 구역 API 클라이언트
- 실시간 API 호출 + 응답 캐싱
- 농장 필터링 (테스트 농장 제외, 특정 농장 선택 등)
"""
import json
import time
from pathlib import Path
from datetime import datetime, timedelta
import requests


class FarmAreaClient:
    """농장 구역 정보 API 클라이언트"""
    
    def __init__(
        self,
        base_url: str,
        api_key: str,
        cache_dir: str = None,
        cache_ttl_hours: int = 24,
        timeout: int = 30,
    ):
        """
        Args:
            base_url:        API 베이스 URL (예: http://192.168.50.116:8092)
            api_key:         X-Api-Key 값
            cache_dir:       응답 캐시 폴더 (None이면 캐시 비활성화)
            cache_ttl_hours: 캐시 유효 시간 (시간 단위)
            timeout:         요청 타임아웃 (초)
        """
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.cache_ttl = timedelta(hours=cache_ttl_hours)
        self.timeout = timeout
        
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
    
    def _cache_path(self, public_org_code: str) -> Path:
        return self.cache_dir / f"farm_areas_{public_org_code}.json"
    
    def _load_cache(self, public_org_code: str) -> dict | None:
        """캐시 파일이 있고 유효하면 반환, 없으면 None"""
        if not self.cache_dir:
            return None
        
        cache_path = self._cache_path(public_org_code)
        if not cache_path.exists():
            return None
        
        mtime = datetime.fromtimestamp(cache_path.stat().st_mtime)
        if datetime.now() - mtime > self.cache_ttl:
            return None
        
        try:
            return json.loads(cache_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None
    
    def _save_cache(self, public_org_code: str, data: dict):
        """응답을 캐시에 저장"""
        if not self.cache_dir:
            return
        cache_path = self._cache_path(public_org_code)
        cache_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )
    
    def fetch_farm_areas(
        self,
        public_org_code: str,
        use_cache: bool = True,
        retry: int = 2,
    ) -> dict:
        """
        농장 구역 정보 조회 (캐시 우선)
        
        Args:
            public_org_code: 조회할 조직 코드
            use_cache:       캐시 사용 여부
            retry:           실패 시 재시도 횟수
        
        Returns:
            API 응답 dict {"publicOrgCode": str, "farmAreas": [...]}
        """
        # 1) 캐시 확인
        if use_cache:
            cached = self._load_cache(public_org_code)
            if cached is not None:
                print(f"  ✓ 캐시 사용: {self._cache_path(public_org_code).name}")
                return cached
        
        # 2) API 호출
        url = f"{self.base_url}/internal/test/farm-areas"
        params = {"publicOrgCode": public_org_code}
        headers = {"X-Api-Key": self.api_key}
        
        last_error = None
        for attempt in range(retry + 1):
            try:
                print(f"  → API 호출: {url}?publicOrgCode={public_org_code} "
                      f"(시도 {attempt + 1}/{retry + 1})")
                response = requests.get(
                    url,
                    params=params,
                    headers=headers,
                    timeout=self.timeout,
                )
                response.raise_for_status()
                
                data = response.json()
                farm_count = len(data.get("farmAreas", []))
                print(f"  ✓ 응답 수신: {farm_count}개 농장")
                
                # 3) 캐시 저장
                self._save_cache(public_org_code, data)
                return data
                
            except requests.exceptions.Timeout:
                last_error = "타임아웃"
            except requests.exceptions.ConnectionError as e:
                last_error = f"연결 실패 ({e})"
            except requests.exceptions.HTTPError as e:
                last_error = f"HTTP {response.status_code}: {e}"
                # 4xx 에러는 재시도해도 의미 없으므로 즉시 중단
                if 400 <= response.status_code < 500:
                    break
            except json.JSONDecodeError:
                last_error = "응답이 JSON이 아님"
            
            if attempt < retry:
                wait = 2 ** attempt
                print(f"  ⚠️  {last_error} → {wait}초 후 재시도")
                time.sleep(wait)
        
        raise RuntimeError(f"API 호출 실패: {last_error}")


# ============================================================
# 농장 필터링 유틸
# ============================================================
def filter_farms(
    farm_areas: list,
    exclude_test: bool = True,
    farm_ids: list = None,
    name_patterns: list = None,
) -> list:
    """
    농장 목록 필터링
    
    Args:
        farm_areas:    원본 farmAreas 리스트
        exclude_test:  'test'로 시작하는 농장명 제외
        farm_ids:      포함할 farmId 리스트 (None이면 전체)
        name_patterns: 농장명에 포함되어야 할 키워드 리스트 (OR 조건)
    
    Returns:
        필터링된 farmAreas
    """
    result = farm_areas
    
    # 테스트 농장 제외
    if exclude_test:
        result = [
            f for f in result
            if not f["farmName"].lower().startswith("test")
            and "test" not in f["farmName"].lower()
        ]
    
    # ID 필터
    if farm_ids is not None:
        farm_id_set = set(farm_ids)
        result = [f for f in result if f["farmId"] in farm_id_set]
    
    # 이름 패턴 필터
    if name_patterns:
        result = [
            f for f in result
            if any(p in f["farmName"] for p in name_patterns)
        ]
    
    return result


def print_farm_summary(farm_areas: list):
    """농장 목록 요약 출력 (품종별 그룹화)"""
    print(f"\n총 {len(farm_areas)}개 농장\n")
    
    # 품종별 그룹화 (이름에서 첫 번째 '-' 앞부분을 품종으로)
    by_variety = {}
    for farm in farm_areas:
        variety = farm["farmName"].split("-")[0]
        by_variety.setdefault(variety, []).append(farm)
    
    for variety in sorted(by_variety.keys()):
        farms = by_variety[variety]
        print(f"▶ {variety} ({len(farms)}개)")
        for f in farms:
            print(f"    [{f['farmId']:>3}] {f['farmName']}")
    print()


# ============================================================
# 단독 실행 테스트
# ============================================================
if __name__ == "__main__":
    from utils.api_keys import get_key
    
    client = FarmAreaClient(
        base_url="http://192.168.50.116:8092",
        api_key=get_key("FARM_API_KEY") or "",
        cache_dir="./cache",
        cache_ttl_hours=24,
    )
    
    data = client.fetch_farm_areas(public_org_code="Z9FI40")
    
    # 전체 농장
    print("\n=== 전체 농장 ===")
    print_farm_summary(data["farmAreas"])
    
    # 테스트 농장 제외
    print("=== 테스트 제외 ===")
    filtered = filter_farms(data["farmAreas"], exclude_test=True)
    print_farm_summary(filtered)