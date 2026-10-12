"""API 키 로더.

환경변수를 먼저 보고, 없으면 프로젝트 루트의 .api_keys 파일(KEY=VALUE 형식, git 제외)에서 찾는다.
"""

import os
from pathlib import Path
from typing import Optional

KEYS_FILE = Path(__file__).resolve().parents[2] / ".api_keys"


def get_key(name: str) -> Optional[str]:
    """키를 찾지 못하면 None. 환경변수가 빈 문자열이면 그대로 빈 문자열을 돌려준다."""
    if name in os.environ:
        return os.environ[name]
    if KEYS_FILE.exists():
        for line in KEYS_FILE.read_text().splitlines():
            k, sep, v = line.partition("=")
            if sep and k.strip() == name:
                return v.strip()
    return None
