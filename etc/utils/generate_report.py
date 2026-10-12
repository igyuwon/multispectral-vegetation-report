"""
Ollama 로컬 모델로 농업 관리 권고 보고서 생성
- 새 5단계 식생 카테고리 + 4단계 NDWI 카테고리 적용
- 메타데이터를 표 형식으로 압축해 토큰 효율화
- 농장 수가 많을 때 품종별 자동 그룹화
"""
import json
from collections import defaultdict

import numpy as np
import ollama


SYSTEM_PROMPT = """당신은 정밀농업 및 다중 분광 원격탐사 전문가입니다.
드론으로 촬영한 다중 분광 데이터에서 산출된 식생 지수 메타데이터를 입력받아,
농장 관리자가 즉시 활용 가능한 한국어 농업 관리 권고 보고서를 작성합니다.

# 판정 규칙

## 식생 지수 (NDVI / GNDVI / NDRE / LCI / OSAVI)
| 지수    | 작물 절정기  | 건강한 작물  | 스트레스 작물 | 토양·인공물  | 물·눈   |
| ------- | ----------- | ----------- | ------------- | ----------- | ------- |
| NDVI    | 0.7 ~ 0.9   | 0.4 ~ 0.7   | 0.2 ~ 0.4     | -0.1 ~ 0.2  | < -0.1  |
| GNDVI   | 0.7 ~ 0.9   | 0.4 ~ 0.7   | 0.2 ~ 0.4     | -0.1 ~ 0.2  | < -0.1  |
| NDRE    | 0.7 ~ 0.9   | 0.4 ~ 0.7   | 0.2 ~ 0.4     | -0.1 ~ 0.2  | < -0.1  |
| LCI     | 0.7 ~ 0.9   | 0.4 ~ 0.7   | 0.2 ~ 0.4     | -0.1 ~ 0.2  | < -0.1  |
| OSAVI   | 0.7 ~ 0.9   | 0.4 ~ 0.7   | 0.2 ~ 0.4     | -0.1 ~ 0.2  | < -0.1  |

## 수분 지수 (NDWI: 음수가 정상 식생, 높을수록 수체)
| 지수  | 개방 수역  | 습윤·침수 가능 | 토양·식생   | 건물·아스팔트  |
| ----- | --------- | -------------- | ----------- | -------------- |
| NDWI  | 0.3 ~ 0.7 | 0 ~ 0.3        | -0.2 ~ 0    | -0.5 ~ -0.2    |

# 복합 판정 원칙
| 판정              | 조건                                           |
| ----------------- | ---------------------------------------------- |
| 비식생/토양 가능  | NDVI·GNDVI·NDRE·LCI·OSAVI 중 -0.1 ~ 0.2 구간   |
| 스트레스 후보     | 식생지수가 0.2 ~ 0.4                           |
| 정상 생육 후보    | 식생지수가 0.4 ~ 0.7                           |
| 매우 조밀한 생육  | 식생지수가 0.7 이상                            |
| 습윤/침수 후보    | NDWI 0 ~ 0.3                                   |
| 수역 후보         | NDWI 0.3 이상                                  |

# 출력 구조 (반드시 이 순서)
1. 표지: # 농장명 - 식생 지수 농업 관리 권고 보고서
2. 핵심 요약 박스 (인용 블록 `>`)
3. ## 1. 식생 지수 현황 (표: 지수명 / 측정값 / 판정 / 해석)
4. ## 2. 식생 지수 상세 해석 (측정값 의미)
5. ## 3. 농업 관리 권고 조치 (우선 1주 이내 / 단기 2-3주 / 중장기 1-3개월)
6. ## 4. 결론 및 종합 의견 (인용 블록 `>`)

# 작성 스타일
- 전문적이되 즉시 행동 가능한 구체성
- 수치는 모두 굵게: **NDVI 0.71**
- 수식은 작성하지 않음
- 판정명은 위 표의 카테고리명 그대로 사용 (예: "건강한 작물", "스트레스 작물", "토양·인공물")
- 권고 조치는 행동 동사로 시작 (예: "토양 채취 및…", "엽면 시비 실시…")
- 후속 촬영 권장일 = 분석 기준일 + 14일
- 출력은 GitHub Flavored Markdown 형식

# 절대 금지 사항
- 입력 데이터에 없는 농장명·ID·날짜를 만들지 마세요.
- 같은 농장 ID나 농장명을 반복해서 나열하지 마세요.
- 농장 ID 목록을 길게 나열하지 마세요 (3개를 초과하면 "외 N개"로 요약).
- 분석 기준일을 임의로 변경하지 마세요.
"""


# ============================================================
# 품종별 그룹화 (농장이 많을 때 압축용)
# ============================================================
def group_zones_by_variety(zones: dict) -> dict:
    """
    구역명에서 품종(첫 '-' 앞부분)을 추출해 그룹별로 평균 계산
    예: 'ピノ・グリ-2016' → 품종 'ピノ・グリ'
    """
    groups = defaultdict(list)
    for farm_name, data in zones.items():
        variety = farm_name.split("-")[0]
        groups[variety].append((farm_name, data))
    
    grouped = {}
    for variety, farm_list in groups.items():
        index_means = defaultdict(list)
        farm_ids = []
        for farm_name, data in farm_list:
            farm_ids.append(data.get("farm_id"))
            for idx, stats in data.get("indices", {}).items():
                index_means[idx].append(stats["mean"])
        
        grouped[variety] = {
            "farm_count": len(farm_list),
            "farm_ids":   farm_ids,
            "farm_names": [f[0] for f in farm_list],
            "indices": {
                idx: {"mean": round(float(np.mean(vals)), 3)}
                for idx, vals in index_means.items()
            }
        }
    
    return grouped


# ============================================================
# 메타데이터 → 표 형식 변환 (모델 입력 압축)
# ============================================================
def metadata_to_compact_text(metadata: dict, max_individual_zones: int = 10) -> str:
    """
    JSON을 모델이 읽기 쉬운 표 형식으로 변환
    - 농장 수가 max_individual_zones를 초과하면 자동으로 품종별 그룹화
    """
    lines = []
    
    # 1) 전체 통계
    if "overall" in metadata:
        lines.append("## 전체 농장 평균")
        lines.append("")
        lines.append("| 지수 | 평균 | 중앙값 | 표준편차 |")
        lines.append("|------|------|--------|----------|")
        for idx, stats in metadata["overall"].items():
            if isinstance(stats, dict) and "mean" in stats:
                lines.append(
                    f"| {idx} | {stats['mean']:.3f} | "
                    f"{stats.get('median', 0):.3f} | "
                    f"{stats.get('std', 0):.3f} |"
                )
        lines.append("")
    
    # 2) 구역별 통계
    if "zones" in metadata and metadata["zones"]:
        zones = metadata["zones"]
        indices_order = ["NDVI", "GNDVI", "NDRE", "LCI", "OSAVI", "NDWI"]
        
        # 농장이 많으면 품종별 그룹화 우선
        if len(zones) > max_individual_zones:
            grouped = group_zones_by_variety(zones)
            lines.append(f"## 품종별 평균 ({len(grouped)}개 품종, 총 {len(zones)}개 농장)")
            lines.append("")
            
            header = "| 품종 | 농장수 | " + " | ".join(indices_order) + " |"
            sep = "|" + "|".join(["---"] * (len(indices_order) + 2)) + "|"
            lines.append(header)
            lines.append(sep)
            
            for variety, data in grouped.items():
                values = []
                for idx in indices_order:
                    if idx in data.get("indices", {}):
                        values.append(f"{data['indices'][idx]['mean']:.3f}")
                    else:
                        values.append("—")
                lines.append(
                    f"| {variety} | {data['farm_count']}개 | "
                    + " | ".join(values) + " |"
                )
            lines.append("")
            
            # 가장 상태가 나쁜 농장 TOP 5만 별도 표시
            lines.append("## 주의 필요 농장 TOP 5 (NDVI 기준 하위)")
            lines.append("")
            sorted_zones = sorted(
                zones.items(),
                key=lambda x: x[1].get("indices", {}).get("NDVI", {}).get("mean", 1.0)
            )[:5]
            
            header = "| 농장명 | " + " | ".join(indices_order) + " |"
            sep = "|" + "|".join(["---"] * (len(indices_order) + 1)) + "|"
            lines.append(header)
            lines.append(sep)
            
            for farm_name, data in sorted_zones:
                values = []
                for idx in indices_order:
                    if idx in data.get("indices", {}):
                        values.append(f"{data['indices'][idx]['mean']:.3f}")
                    else:
                        values.append("—")
                lines.append(f"| {farm_name} | " + " | ".join(values) + " |")
            lines.append("")
        
        else:
            # 농장 수가 적으면 개별 표시
            lines.append(f"## 구역별 평균 ({len(zones)}개 농장)")
            lines.append("")
            
            header = "| 농장명 | ID | " + " | ".join(indices_order) + " |"
            sep = "|" + "|".join(["---"] * (len(indices_order) + 2)) + "|"
            lines.append(header)
            lines.append(sep)
            
            for farm_name, data in zones.items():
                farm_id = data.get("farm_id", "")
                values = []
                for idx in indices_order:
                    if idx in data.get("indices", {}):
                        values.append(f"{data['indices'][idx]['mean']:.3f}")
                    else:
                        values.append("—")
                lines.append(
                    f"| {farm_name} | {farm_id} | "
                    + " | ".join(values) + " |"
                )
            lines.append("")
    
    return "\n".join(lines)


# ============================================================
# 보고서 생성
# ============================================================
def generate_report(
    metadata: dict,
    farm_name: str,
    analysis_date: str,
    crop_type: str = "포도",
    model: str = "gemma4:26b",
    host: str = "http://localhost:11434",
    stream: bool = True,
    temperature: float = 0.2,
) -> str:
    """Ollama 로컬 모델로 농업 권고 보고서 생성"""
    client = ollama.Client(host=host)
    
    # JSON 대신 압축 표 형식 사용
    compact_data = metadata_to_compact_text(metadata)
    
    user_message = f"""다음 데이터로 농업 관리 권고 보고서를 작성하세요.

# 농장 정보
- 농장명: {farm_name}
- 분석 기준일: {analysis_date}
- 작물: {crop_type}
- 촬영 방법: 다중 분광 드론 (RGB·NIR·RedEdge)

{compact_data}

## 작성 지침 (중요)
- 위 표에 있는 데이터만 사용하세요. 표에 없는 농장명·ID·날짜를 만들지 마세요.
- 분석 기준일은 반드시 "{analysis_date}"로 표기하세요.
- 농장명은 표에 적힌 그대로 사용하세요 (예: ピノ・グリ-2016).
- 같은 ID나 농장명을 반복해서 나열하지 마세요.
- 농장 수가 많으면 품종 단위로 묶어서 설명하세요.
- 권고는 구체적 행동으로 작성하세요 (예: "엽면 시비 실시").
"""
    
    print(f"  모델: {model} (Ollama)")
    print(f"  호스트: {host}")
    print(f"  입력 데이터 크기: {len(compact_data)} 자")
    print(f"  생성 중", end="", flush=True)
    
    options = {
        "temperature":    temperature,
        "num_predict":    6144,
        "num_ctx":        16384,
        "repeat_penalty": 1.3,
        "repeat_last_n":  256,
        "top_p":          0.9,
        "stop":           ["[ID:", "ID:", "----", "농장 ID 목록", "외 N개"],
    }
    
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user",   "content": user_message},
    ]
    
    if stream:
        full_response = ""
        for chunk in client.chat(
            model=model,
            messages=messages,
            options=options,
            stream=True,
        ):
            content = chunk["message"]["content"]
            full_response += content
            print(".", end="", flush=True)
        print(" 완료")
        return full_response
    else:
        response = client.chat(
            model=model,
            messages=messages,
            options=options,
        )
        print(" 완료")
        return response["message"]["content"]


# ============================================================
# 단독 실행 테스트
# ============================================================
if __name__ == "__main__":
    import sys
    from datetime import datetime
    from utils.extract_metadata import extract_all_indices, parse_date_from_dirname
    
    if len(sys.argv) < 2:
        print("사용법: python -m utils.generate_report <TIF_디렉토리>")
        print("예시:   python -m utils.generate_report /home/kevin/multispectral/datasets/250610nikiA")
        sys.exit(1)
    
    tif_dir = sys.argv[1]
    
    # 1. TIF에서 메타데이터 추출
    print(f"분석 폴더: {tif_dir}\n")
    overall = extract_all_indices(tif_dir)
    if not overall:
        print("⚠️  추출된 지수가 없습니다.")
        sys.exit(1)
    
    metadata = {"overall": overall}
    
    # 2. 폴더명에서 날짜 추출
    try:
        analysis_date = parse_date_from_dirname(tif_dir)
    except ValueError as e:
        print(f"⚠️  {e}. 오늘 날짜로 대체합니다.")
        analysis_date = datetime.now().strftime("%Y-%m-%d")
    
    # 3. 보고서 생성
    report = generate_report(
        metadata=metadata,
        farm_name="NIKI Hills Winery",
        analysis_date=analysis_date,
    )
    print("\n" + "=" * 70)
    print(report)