"""responses-*.jsonl を集計し、summary.json と figure.png を作る。

実行: python3 analyze.py(このディレクトリで)
"""

import json
import math
import random
import statistics
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ARMS = [
    ("r11", "プロンプトだけ(回11)"),
    ("main", "グラフで判定(main・本番)"),
]
BOOTSTRAP = 10000


def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (center - half, center + half)


def binom_two_sided(k, n):
    """符号検定(p=0.5)の両側 p 値。"""
    if n == 0:
        return 1.0
    probs = [math.comb(n, i) / 2 ** n for i in range(n + 1)]
    observed = probs[k]
    return min(1.0, sum(p for p in probs if p <= observed + 1e-12))


def load(arm):
    path = HERE / f"responses-{arm}.jsonl"
    return [json.loads(line) for line in path.open()]


def per_utterance(rows, decision):
    counts = defaultdict(int)
    for row in rows:
        counts[row["id"]] += row["decision"] == decision
    return counts


def rate_block(rows, decision):
    k = sum(r["decision"] == decision for r in rows)
    n = len(rows)
    lo, hi = wilson(k, n)
    return {"k": k, "n": n, "rate": round(k / n, 4), "ci95": [round(lo, 4), round(hi, 4)]}


def compare(base_rows, arm_rows, decision, ids):
    """発話ごとの回数で、arm と base の差(割合)をブートストラップし、符号検定する。"""
    base = per_utterance(base_rows, decision)
    other = per_utterance(arm_rows, decision)
    repeats = len(base_rows) / len(ids)
    diffs = [(other[i] - base[i]) / repeats for i in ids]
    rng = random.Random(20261129)
    boots = sorted(
        statistics.fmean(rng.choice(diffs) for _ in ids) for _ in range(BOOTSTRAP)
    )
    fewer = sum(d < 0 for d in diffs)
    more = sum(d > 0 for d in diffs)
    return {
        "diff": round(statistics.fmean(diffs), 4),
        "ci95": [round(boots[int(0.025 * BOOTSTRAP)], 4), round(boots[int(0.975 * BOOTSTRAP)], 4)],
        "utterances_fewer": fewer,
        "utterances_more": more,
        "utterances_same": len(ids) - fewer - more,
        "sign_test_p": float(f"{binom_two_sided(min(fewer, more), fewer + more):.3g}"),
    }


def main():
    data = {arm: load(arm) for arm, _ in ARMS}
    meta = {arm: json.loads((HERE / f"responses-{arm}.meta.json").read_text()) for arm, _ in ARMS}
    items = json.loads((HERE / "utterances.json").read_text())
    ids = {e: [i["id"] for i in items if i["expected"] == e] for e in ("search", "ask")}
    categories = sorted({(i["expected"], i["category"]) for i in items}, key=lambda x: (x[0] != "search", x[1]))

    summary = {"meta": meta, "arms": {}, "vs_r11": {}, "categories": {}}
    for arm, label in ARMS:
        rows = data[arm]
        spec = [r for r in rows if r["expected"] == "search"]
        amb = [r for r in rows if r["expected"] == "ask"]
        first_ask_known_empty = [
            r for r in spec
            if r["decision"] == "ask" and r.get("first_ask_args") is not None
            and not r["first_ask_args"].get("known")
        ]
        summary["arms"][arm] = {
            "label": label,
            "specific_ask": rate_block(spec, "ask"),
            "specific_search": rate_block(spec, "search"),
            "specific_reply": sum(r["decision"] == "reply" for r in spec),
            "ambiguous_ask": rate_block(amb, "ask"),
            "ambiguous_search": sum(r["decision"] == "search" for r in amb),
            "ambiguous_reply": sum(r["decision"] == "reply" for r in amb),
            "specific_ask_by_text": sum(r["decision"] == "ask" and not r["tools"] for r in spec),
            "ambiguous_ask_by_text": sum(r["decision"] == "ask" and not r["tools"] for r in amb),
            "gated": sum(r["gated"] for r in rows),
            "gated_specific": sum(r["gated"] for r in spec),
            "gated_ambiguous": sum(r["gated"] for r in amb),
            "specific_ask_with_empty_known": len(first_ask_known_empty),
            "median_latency_ms": statistics.median(r["latency_ms"] for r in rows),
            "median_input_tokens": statistics.median(r["input_tokens"] for r in rows),
            "median_output_tokens": statistics.median(r["output_tokens"] for r in rows),
        }
        if arm != "r11":
            summary["vs_r11"][arm] = {
                "specific_ask": compare(
                    [r for r in data["r11"] if r["expected"] == "search"], spec, "ask", ids["search"]),
                "ambiguous_ask": compare(
                    [r for r in data["r11"] if r["expected"] == "ask"], amb, "ask", ids["ask"]),
            }
        for expected, category in categories:
            part = [r for r in rows if r["category"] == category]
            summary["categories"].setdefault(category, {"expected": expected})[arm] = rate_block(part, "ask")

    # 前回の計測(具体 14 発話×3 回=42 回ずつ)の大きさで、今回測った差を見分けられた確率。
    r11 = summary["arms"]["r11"]["specific_ask"]["rate"]
    r13 = summary["arms"]["main"]["specific_ask"]["rate"]
    rng = random.Random(1)
    sims, hits = 20000, 0
    for _ in range(sims):
        a = sum(rng.random() < r11 for _ in range(42))
        b = sum(rng.random() < r13 for _ in range(42))
        # 2 標本の割合の差の z 検定(両側 5%)
        p = (a + b) / 84
        se = math.sqrt(p * (1 - p) * 2 / 42) if 0 < p < 1 else 0
        hits += se > 0 and abs(a - b) / 42 / se > 1.96
    summary["small_sample_power"] = {
        "n_per_arm": 42,
        "assumed_rates": {"r11": r11, "main": r13},
        "power": round(hits / sims, 3),
    }

    (HERE / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: summary[k] for k in ("arms", "vs_r11", "small_sample_power")}, ensure_ascii=False, indent=1))
    draw(summary)


def draw(summary):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["font.family"] = ["Hiragino Sans", "sans-serif"]
    ink, ink2, series, grid = "#191919", "#666666", "#257de0", "#e5e5e5"
    fig, axes = plt.subplots(1, 2, figsize=(10, 2.8), sharey=True)
    panels = [("specific_ask", "具体的な発話(100発話×3回)で聞き返した割合"),
              ("ambiguous_ask", "曖昧な発話(50発話×3回)で聞き返した割合")]
    labels = [summary["arms"][a]["label"] for a, _ in ARMS]
    for ax, (key, title) in zip(axes, panels):
        values = [summary["arms"][a][key] for a, _ in ARMS]
        rates = [v["rate"] * 100 for v in values]
        lows = [r - v["ci95"][0] * 100 for r, v in zip(rates, values)]
        highs = [v["ci95"][1] * 100 - r for r, v in zip(rates, values)]
        y = list(range(len(ARMS)))[::-1]
        ax.barh(y, rates, height=0.55, color=series)
        ax.errorbar(rates, y, xerr=[lows, highs], fmt="none", ecolor=ink2, elinewidth=1.2, capsize=3)
        for yi, r, h, v in zip(y, rates, highs, values):
            ax.text(r + h + 2, yi, f"{r:.0f}%  ({v['k']}/{v['n']})",
                    va="center", fontsize=9, color=ink)
        ax.set_xlim(0, 135)
        ax.set_xticks([0, 20, 40, 60, 80, 100])
        ax.set_yticks(y, labels, fontsize=9, color=ink)
        ax.set_title(title, fontsize=10, color=ink, loc="left")
        ax.xaxis.grid(True, color=grid)
        ax.set_axisbelow(True)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_bounds(0, 100)
        ax.tick_params(colors=ink2, length=0)
    fig.text(0.01, 0.01, "線は 95% 信頼区間(Wilson)。Claude Haiku 4.5、temperature 0.7、1 往復目の判断だけを数えた。",
             fontsize=8, color=ink2)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(HERE / "figure.png", dpi=160)


if __name__ == "__main__":
    main()
