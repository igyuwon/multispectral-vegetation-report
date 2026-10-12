"""
ルールベース農業管理推奨レポート生成器 (LLM未使用) — 日本語版
- 閾値判定の結果をテンプレートに直接埋め込む
- 結果が100%一貫しており高速
- zones キーは farm_id (整数)。農場名は各項目の "farm_name" から読み取る。
- レポート表示にはIDを露出せず農場名のみ使用 (内部キーとしてのみ farm_id を使用)
"""
from datetime import datetime, timedelta
from collections import defaultdict
import numpy as np

from utils.extract_metadata import judge as _judge_ko, INDEX_VALID_RANGE


# ============================================================
# judge() のカテゴリー (韓国語) → 日本語マッピング
# extract_metadata.judge() は韓国語のカテゴリー文字列を返すため、
# 日本語の辞書キーと突き合わせるには変換が必要。
# ※ judge() 側のカテゴリーが追加・変更された場合はここも更新すること。
# ============================================================
_VERDICT_KO_TO_JP = {
    "작물 절정기":    "作物絶頂期",
    "건강한 작물":    "健康な作物",
    "스트레스 작물":  "ストレス作物",
    "토양·인공물":    "土壌・人工物",
    "물·눈":          "水・雪",
    "개방 수역":      "開放水域",
    "습윤·침수 가능": "湿潤・冠水可能",
    "토양·식생":      "土壌・植生",
    "건물·아스팔트":  "建物・アスファルト",
}


def judge(idx: str, value: float) -> str:
    """judge() の韓国語カテゴリーを日本語に変換して返すラッパー。
    マッピングにない場合は元の文字列をそのまま返す (フォールバック)。"""
    ko = _judge_ko(idx, value)
    return _VERDICT_KO_TO_JP.get(ko, ko)


# ============================================================
# 指数別説明辞書
# ============================================================
INDEX_DESCRIPTIONS = {
    "NDVI":  "正規化植生指数。光合成活性と葉面積を推定",
    "GNDVI": "緑正規化植生指数。葉緑素濃度に敏感に反応",
    "NDRE":  "レッドエッジ指数。窒素ストレスを早期に検知",
    "LCI":   "葉緑素指数。葉緑素a・bの総含有量を推定",
    "OSAVI": "土壌補正植生指数。希薄な植生区域でも安定的",
    "NDWI":  "正規化水分指数。植生水分含量と水体検出に使用",
}

CATEGORY_INTERPRETATION = {
    "作物絶頂期":        "光合成活性が非常に高く、キャノピーが密です。現在の管理水準を維持してください。",
    "健康な作物":        "正常な植生活力を示しています。定期管理で十分です。",
    "ストレス作物":      "植生活力が低下しています。栄養・水分状態の点検が必要です。",
    "土壌・人工物":      "植生がほとんどない領域です。欠株、土壌露出、または非植生構造物の可能性があります。",
    "水・雪":            "植生がないか、水体・残雪と推定されます。現地確認が必要です。",
    "開放水域":          "農地内に水体が存在します。冠水または水たまりの可能性があります。",
    "湿潤・冠水可能":    "水分過多の状態です。排水設備の点検が必要です。",
    "土壌・植生":        "正常な植生水分状態です。",
    "建物・アスファルト": "非植生の人工領域と推定されます。",
}

RECOMMENDATIONS = {
    "ストレス作物": {
        "priority": [
            "土壌採取および精密分析の実施 (窒素・リン酸・カリ・pHの確認)",
            "葉分析による栄養状態の定量診断 (新梢4〜5番目の葉)",
            "灌漑・ドリップホースの詰まりの有無を点検",
        ],
        "short": [
            "葉面施肥の実施 (尿素0.3〜0.5%水溶液)",
            "土壌検査結果に基づく追肥計画の策定",
        ],
        "long": [
            "土壌有機物含量の増大 (堆肥投入)",
            "月1回の定期マルチスペクトル撮影による回復推移のモニタリング",
        ],
    },
    "土壌・人工物": {
        "priority": [
            "現地確認後、欠株または土壌露出領域の識別",
            "非植生領域が農地か人工構造物かを区分",
        ],
        "short": [
            "欠株領域への補植計画の策定",
            "土壌露出領域へのマルチングまたは被覆の検討",
        ],
        "long": [
            "次期シーズンの植栽密度の再設計",
            "非植生領域の面積推移の追跡 (時系列分析)",
        ],
    },
    "湿潤・冠水可能": {
        "priority": [
            "排水路の詰まりの有無を緊急点検",
            "冠水疑い区域の土壌含水率の測定",
        ],
        "short": [
            "灌漑均一度の点検および点滴ホース圧力の調整",
            "低地区域の排水経路の再設計",
        ],
        "long": [
            "農地全体の排水勾配の再設計",
            "次期シーズンの灌漑スケジュールのデータに基づく最適化",
        ],
    },
    "開放水域": {
        "priority": [
            "水体領域の現地確認および即時排水作業の実施",
            "ブドウ根の呼吸阻害防止のための土壌通気の点検",
        ],
        "short": [
            "排水設備の補強および追加排水路の施工検討",
            "水体発生原因の分析 (降雨、地下水、灌漑過多など)",
        ],
        "long": [
            "農地全体の排水システムの再設計",
            "水体発生が頻発する区域への永久排水設備の設置",
        ],
    },
    "作物絶頂期": {
        "priority": [
            "現行の灌漑・施肥管理水準の維持",
            "着色・糖度の進行状況の定期点検",
        ],
        "short": [
            "収穫期突入前の品質均一度のモニタリング",
            "病害虫発生の有無の定期点検",
        ],
        "long": [
            "収穫後の土壌栄養回復計画の策定",
            "次期シーズンの適正な負荷調節計画",
        ],
    },
    "健康な作物": {
        "priority": [
            "現在の植生状態は良好、定期管理を継続",
            "異常兆候の早期発見のための週次巡回",
        ],
        "short": [
            "生育段階に応じた施肥管理計画の策定",
            "病害虫予察活動の定期実施",
        ],
        "long": [
            "収穫期までの定期モニタリング体制の維持",
            "月1回のマルチスペクトル撮影による推移追跡",
        ],
    },
}


# ============================================================
# ヘルパー関数
# ============================================================
def _format_number(value: float, decimals: int = 3) -> str:
    return f"**{value:.{decimals}f}**"


def _next_capture_date(analysis_date: str, days: int = 14) -> str:
    try:
        dt = datetime.strptime(analysis_date, "%Y-%m-%d")
        return (dt + timedelta(days=days)).strftime("%Y-%m-%d")
    except ValueError:
        return f"分析基準日 + {days}日"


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
    区域名から品種を抽出してグループ化
    zones キーは farm_id、農場名は data["farm_name"] から読み取る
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
            "farm_labels": [fn for fid, fn, _ in farm_list],   # ID除去、農場名のみ
            "indices": {
                idx: round(float(np.mean(vals)), 3)
                for idx, vals in index_means.items()
            }
        }
    return grouped


# ============================================================
# 各セクション生成関数
# ============================================================
def _build_summary(overall: dict, zone_count: int = 0) -> str:
    verdicts = {idx: judge(idx, stats["mean"]) for idx, stats in overall.items()
                if isinstance(stats, dict) and "mean" in stats}

    priority_categories = ["開放水域", "土壌・人工物", "ストレス作物", "湿潤・冠水可能"]
    concerns = [v for v in verdicts.values() if v in priority_categories]

    ndvi_value = overall.get("NDVI", {}).get("mean", 0)
    ndvi_verdict = verdicts.get("NDVI", "")

    lines = ["> **[要点まとめ]**"]
    lines.append(f"> 全農場の平均NDVIは {_format_number(ndvi_value)} で **{ndvi_verdict}** の状態です。")

    if concerns:
        unique_concerns = list(dict.fromkeys(concerns))
        lines.append(f"> ただし {', '.join(unique_concerns)} など一部の指数で注意が必要な信号が検出されました。")
    else:
        lines.append("> 全指数が正常範囲にあり、現在の管理水準を維持していただければ問題ありません。")

    if zone_count > 0:
        lines.append(f"> 計 **{zone_count}農場** の区域を個別に分析し、推奨措置を導き出しました。")

    return "\n".join(lines)


def _build_index_table(overall: dict) -> str:
    lines = ["| 指数名 | 測定値 | 判定 | 解釈 |"]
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
        lines.append(f"測定平均値は {_format_number(value)} で **{verdict}** カテゴリーに該当します。")
        if "median" in stats:
            lines.append(f"中央値 {_format_number(stats['median'])}、標準偏差 {_format_number(stats.get('std', 0))} で分布が測定されました。")
        lines.append("")
        lines.append(interpretation)
        lines.append("")

    return "\n".join(lines)


def _build_zone_section(zones: dict) -> str:
    """
    区域別分析セクション
    - zones キーは farm_id (整数、内部識別用)
    - 農場名は data["farm_name"] から読み取る
    - レポート表示には農場名のみ使用 (ID露出なし)
    """
    if not zones:
        return ""

    lines = []
    indices_order = ["NDVI", "GNDVI", "NDRE", "LCI", "OSAVI", "NDWI"]

    lines.append(f"## 2-1. 区域別詳細分析 ({len(zones)}農場)")
    lines.append("")

    # NDVI昇順ソート (注意農場が先に出るように)
    sorted_zones = sorted(
        zones.items(),
        key=lambda x: x[1].get("indices", {}).get("NDVI", {}).get("mean", 1.0)
    )

    for i, (farm_id, data) in enumerate(sorted_zones, 1):
        farm_name = data.get("farm_name", f"区域 {farm_id}")
        indices = data.get("indices", {})

        # ─────────────────────────────────────
        # 下位セクションタイトル — 農場名のみ (ID除去)
        # ─────────────────────────────────────
        lines.append(f"### 2-1-{i}. {farm_name}")
        lines.append("")

        # ─────────────────────────────────────
        # 指数表
        # ─────────────────────────────────────
        lines.append("| 指数 | 測定値 | 判定 |")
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
        # 総合判定 一行サマリー
        # ─────────────────────────────────────
        ndvi_val = indices.get("NDVI", {}).get("mean", 0)
        ndvi_verdict = judge("NDVI", ndvi_val)

        summary = _build_zone_summary(indices, ndvi_verdict)
        if summary:
            lines.append(f"**総合判定:** {summary}")
            lines.append("")

        # ─────────────────────────────────────
        # 必要措置
        # ─────────────────────────────────────
        zone_recs = _aggregate_recommendations(list(set(zone_verdicts)))

        lines.append("**必要措置:**")
        lines.append("")

        if zone_recs["priority"]:
            lines.append("*優先措置 (1週間以内)*")
            for r in zone_recs["priority"][:3]:
                lines.append(f"- {r}")
            lines.append("")

        if zone_recs["short"]:
            lines.append("*短期措置 (2〜3週間)*")
            for r in zone_recs["short"][:2]:
                lines.append(f"- {r}")
            lines.append("")

        if not zone_recs["priority"] and not zone_recs["short"]:
            lines.append("- 別途措置なし、現行の管理水準を維持")
            lines.append("")

        lines.append("---")
        lines.append("")

    return "\n".join(lines)


def _build_zone_summary(indices: dict, ndvi_verdict: str) -> str:
    """区域指数の組み合わせから一行の総合判定を生成"""
    if not indices:
        return ""

    issues = []

    ndre_val = indices.get("NDRE", {}).get("mean", 1.0)
    lci_val  = indices.get("LCI", {}).get("mean", 1.0)
    if ndre_val < 0.3 and lci_val < 0.3:
        issues.append("窒素欠乏の疑い")

    osavi_val = indices.get("OSAVI", {}).get("mean", 1.0)
    ndvi_val  = indices.get("NDVI", {}).get("mean", 0)
    if osavi_val < 0.3 and ndvi_val >= 0.4:
        issues.append("欠株・植栽密度の問題の可能性")

    ndwi_val = indices.get("NDWI", {}).get("mean", -1.0)
    if ndwi_val >= 0.3:
        issues.append("水体または冠水領域の存在")
    elif ndwi_val >= 0:
        issues.append("湿潤・排水点検が必要")

    base = f"全般的に **{ndvi_verdict}** の状態"

    if issues:
        return base + " — " + ", ".join(issues)
    else:
        return base + " — 追加の懸念事項なし"


def _build_conclusion(overall: dict, analysis_date: str, zones: dict = None) -> str:
    next_date = _next_capture_date(analysis_date, days=14)

    ndvi = overall.get("NDVI", {}).get("mean", 0)
    ndvi_verdict = judge("NDVI", ndvi)

    lines = ["> **[総合意見]**"]
    lines.append(f"> 本分析は {analysis_date} 時点のマルチスペクトルドローン撮影データに基づいて作成されました。")
    lines.append(f"> 全体平均NDVI {_format_number(ndvi)}({ndvi_verdict})で測定され、上記の推奨措置に従って段階的に対応してください。")

    if zones:
        lines.append(f"> 計 **{len(zones)}区域** に対する個別分析結果を参考に、区域別の差別化管理を推奨します。")

    lines.append(f">")
    lines.append(f"> **後続撮影推奨日: {next_date}** (分析基準日 +14日)")

    return "\n".join(lines)


# ============================================================
# メイン関数
# ============================================================
def generate_report(
    metadata: dict,
    farm_name: str,
    analysis_date: str,
    crop_type: str = "ブドウ",
    **kwargs,
) -> str:
    """ルールベース農業管理推奨レポート生成"""
    if "overall" in metadata:
        overall = metadata["overall"]
        zones = metadata.get("zones", {})
    else:
        overall = metadata
        zones = {}

    print(f"  レポート作成中 (区域数: {len(zones)})...", end="", flush=True)

    sections = []

    # 表紙
    sections.append(f"# {farm_name} - 植生指数 農業管理推奨レポート")
    sections.append("")
    sections.append(
        f"**分析基準日:** {analysis_date}  |  "
        f"**作物:** {crop_type}  |  "
        f"**撮影方法:** マルチスペクトルドローン (RGB・NIR・RedEdge)"
    )
    sections.append("")

    # 要点まとめ
    sections.append(_build_summary(overall, zone_count=len(zones)))
    sections.append("")

    # §1 植生指数の現況
    sections.append("## 1. 植生指数の現況")
    sections.append("")
    sections.append(_build_index_table(overall))
    sections.append("")

    # §2 詳細解釈
    sections.append("## 2. 植生指数の詳細解釈")
    sections.append("")
    sections.append(_build_index_detail(overall))

    # 区域別分析 (ある場合のみ)
    if zones:
        sections.append(_build_zone_section(zones))

    # §3 結論および総合意見
    sections.append("## 3. 結論および総合意見")
    sections.append("")
    sections.append(_build_conclusion(overall, analysis_date, zones))
    sections.append("")

    print(" 完了")
    return "\n".join(sections)


# ============================================================
# 単独実行テスト
# ============================================================
if __name__ == "__main__":
    import sys
    from datetime import datetime
    from utils.extract_metadata import extract_all_indices, parse_date_from_dirname

    if len(sys.argv) < 2:
        print("使用法: python -m utils.report_builder_jp <TIFディレクトリ>")
        sys.exit(1)

    tif_dir = sys.argv[1]
    print(f"分析フォルダ: {tif_dir}\n")

    overall = extract_all_indices(tif_dir)
    if not overall:
        print("⚠️  抽出された指数がありません。")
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