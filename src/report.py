#!/usr/bin/env python3
import sys
import re
from pathlib import Path
import requests

from utils.api_keys import get_key

API_URL = "http://192.168.50.245:18081/reports"
API_KEY = get_key("REPORT_API_KEY")
if not API_KEY:
    sys.exit("REPORT_API_KEY 환경변수 또는 .api_keys 파일에 키를 설정하세요.")
BASE = Path("/mnt/nas3/Datasets_modified/vms/multispectral/spectral_result")
FARM = "NQ0NFE"

TIMEOUT = 600  # 초. TIF 로딩이 오래 걸리니 넉넉히

HEADERS = {
    "Content-Type": "application/json",
    "X-Api-Key": API_KEY,
}

SITE_PATTERN = re.compile(r"_([A-Z]+)\.tif$")


def find_sites(date_dir: Path) -> list[str]:
    sites = set()
    for f in date_dir.iterdir():
        m = SITE_PATTERN.search(f.name)
        if m:
            sites.add(m.group(1))
    return sorted(sites)


def main():
    farm_dir = BASE / FARM
    if not farm_dir.is_dir():
        print(f"농장 폴더 없음: {farm_dir}")
        sys.exit(1)

    for year_dir in sorted(farm_dir.iterdir()):
        if not year_dir.is_dir():
            continue
        year = year_dir.name

        for date_dir in sorted(year_dir.iterdir()):
            if not date_dir.is_dir():
                continue
            date = date_dir.name          # 250715
            fulldate = f"20{date}"        # 20250715

            for site in find_sites(date_dir):
                canonical = f"{FARM}/{year}/{date}"
                job_id = f"{FARM}_{fulldate}_{site}"
                # 보고서는 날짜 폴더 안에 생성됨
                report_file = date_dir / f"{fulldate}_REPORT_{site}.pdf"

                if report_file.is_file():
                    print(f"=== SKIP {canonical} site={site} (이미 존재)")
                    continue

                print(f">>> {canonical} site={site} -> {report_file.name}")
                payload = {
                    "externalJobId": job_id,
                    "canonical": canonical,
                    "site": site,
                }
                try:
                    resp = requests.post(
                        API_URL, json=payload, headers=HEADERS, timeout=TIMEOUT
                    )
                    print(f"    [{resp.status_code}] {resp.text}")
                except requests.exceptions.Timeout:
                    print(f"    [TIMEOUT] {job_id} ({TIMEOUT}s 초과)")
                except requests.exceptions.RequestException as e:
                    print(f"    [ERROR] {job_id}: {e}")


if __name__ == "__main__":
    main()