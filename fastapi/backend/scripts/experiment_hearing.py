"""曖昧な発話には聞き返し、具体的な発話にはすぐ検索するかを、変更前後のプロンプトで比べる。

1 往復目の判断(聞き返す/検索する)は、モール API を呼ばずに Bedrock の 1 回目の応答だけで判定する。
会話の通しは、実際のグラフ(モール検索を含む)に発話を順に流して記録する。
"""

import argparse
import asyncio
import importlib.util
import json
import os
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
AGENT_PATH = "fastapi/backend/infrastructure/gateways/langgraph/langgraph_agent.py"

# expected は、この変更で狙った振る舞い。ask=検索の前に聞き返す、search=すぐ検索する。
# pilot はプロンプトの例文と重なる発話を含む。本計測(heldout)はプロンプトに出てこない発話だけにする。
UTTERANCE_SETS = {
    "pilot": [
        ("プレゼント何がいいかな", "ask"),
        ("在宅ワークが快適になるものが欲しい", "ask"),
        ("なんか便利なものない？", "ask"),
        ("イヤホン欲しい", "ask"),
        ("バッグ探してる", "ask"),
        ("母の日のプレゼントを探してる", "ask"),
        ("最近寝つきが悪いんだけど、何かいいものある？", "ask"),
        ("AirPods Pro 2", "search"),
        ("無印のファイルボックス", "search"),
        ("1万円以内の電気ケトル", "search"),
        ("通勤で使うワイヤレスイヤホン", "search"),
        ("ランニング用の黒いキャップ", "search"),
        ("とりあえずイヤホン見せて", "search"),
        ("Switch 2 のケース", "search"),
    ],
    "heldout": [
        ("友達の誕生日に何かあげたい", "ask"),
        ("一人暮らしを始めるんだけど何がいる？", "ask"),
        ("肩こりがひどいんだけど何かない？", "ask"),
        ("スピーカー欲しい", "ask"),
        ("靴を買いたい", "ask"),
        ("父の日に何か贈りたい", "ask"),
        ("部屋をおしゃれにしたい", "ask"),
        ("Nintendo Switch 2 Pro コントローラー", "search"),
        ("象印の炊飯器 5.5合", "search"),
        ("5000円以下のモバイルバッテリー", "search"),
        ("子ども用の自転車ヘルメット", "search"),
        ("iPad Air 用のキーボードカバー", "search"),
        ("とりあえずスピーカー見せて", "search"),
        ("登山用の防水ジャケット", "search"),
    ],
    # heldout の結果を見てプロンプトを直したため、直した後は未使用の発話でも測る。
    "fresh": [
        ("新生活で何か揃えたい", "ask"),
        ("彼女へのプレゼント", "ask"),
        ("料理を楽にしたい", "ask"),
        ("リュック欲しい", "ask"),
        ("時計が欲しい", "ask"),
        ("夏を涼しく過ごせるものある？", "ask"),
        ("ペットのために何か買いたい", "ask"),
        ("ダイソンのコードレス掃除機", "search"),
        ("3000円以内のマグカップ", "search"),
        ("赤ちゃん用の爪切り", "search"),
        ("MacBook Air 用のスリーブケース", "search"),
        ("在宅ワーク用の昇降デスク", "search"),
        ("おまかせでいいからタンブラー見せて", "search"),
        ("キャンプ用の折りたたみチェア", "search"),
    ],
    # round3 の結果を見て直したため、round4 では fresh2 も測る。
    "fresh2": [
        ("引っ越し祝いに何か贈りたい", "ask"),
        ("運動不足を解消したい", "ask"),
        ("財布が欲しい", "ask"),
        ("ゲームをもっと快適にしたい", "ask"),
        ("ノートが欲しい", "ask"),
        ("同僚の送別会で渡すもの", "ask"),
        ("香水が気になる", "ask"),
        ("ソニーの WH-1000XM5", "search"),
        ("2万円以内のロボット掃除機", "search"),
        ("小学生向けの英語の絵本", "search"),
        ("Galaxy S25 用の保護フィルム", "search"),
        ("梅雨の通勤用の長靴", "search"),
        ("何でもいいからモバイルバッテリー見せて", "search"),
        ("猫用の自動給水器", "search"),
    ],
}

CONVERSATIONS = [
    ["プレゼント探してる", "母に", "3000円くらいで"],
    ["イヤホン欲しい", "通勤で使う", "ノイキャン付きがいい", "この中で一番安いのは？"],
    ["子ども用の自転車ヘルメット", "5歳", "この中でレビューが多いのは？"],
]


def now():
    return datetime.now(timezone.utc).isoformat()


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def classify(message, ask_tool_name):
    calls = getattr(message, "tool_calls", None) or []
    names = [call["name"] for call in calls]
    text = message.content
    if isinstance(text, list):
        text = "".join(part.get("text", "") for part in text if isinstance(part, dict) and part.get("type") == "text")
    if any(name != ask_tool_name for name in names):
        return "search", names, text
    if names:
        question = calls[0]["args"].get("question", "")
        return "ask", names, question
    # 変更前は聞き返しのツールが無いため、疑問文の返答を聞き返しとして数える。
    if "？" in text or "?" in text:
        return "ask", names, text
    return "reply", names, text


def first_turn(llm, search_tools, utterance, ask_tool_name, hearing=None):
    """1 往復目の判断を返す。hearing があれば、グラフと同じツール指定と質問の取り消しを再現する。"""
    from langchain_core.messages import HumanMessage

    messages = [HumanMessage(content=utterance)]
    state = {"messages": messages}
    if hearing is None:
        tools, tool_choice = search_tools, None
    else:
        binding = hearing.binding_for_turn(search_tools, state)
        tools, tool_choice = binding["tools"], binding["tool_choice"]

    started = time.perf_counter()
    result = llm.bind_tools(tools, tool_choice=tool_choice).invoke(messages)
    usage = [getattr(result, "usage_metadata", None) or {}]
    ask_args = next((call["args"] for call in result.tool_calls if call["name"] == ask_tool_name), None)
    gated = False
    if hearing is not None and hearing.route_after_llm({"messages": [result]}) == "search_instead":
        gated = True
        state = {"messages": messages, "force_search": True}
        binding = hearing.binding_for_turn(search_tools, state)
        result = llm.bind_tools(binding["tools"], tool_choice=binding["tool_choice"]).invoke(
            hearing.with_force_search_note(messages, state)
        )
        usage.append(getattr(result, "usage_metadata", None) or {})
    latency_ms = (time.perf_counter() - started) * 1000
    decision, names, text = classify(result, ask_tool_name)
    search_args = [call["args"] for call in result.tool_calls if call["name"] != ask_tool_name]
    return {
        "decision": decision,
        "tools": names,
        "text": text,
        "ask_args": ask_args,
        "gated": gated,
        "search_args": search_args[:1],
        "latency_ms": round(latency_ms),
        "input_tokens": sum(part.get("input_tokens") or 0 for part in usage),
        "output_tokens": sum(part.get("output_tokens") or 0 for part in usage),
    }


def summarize(rows):
    summary = {}
    for variant in sorted({row["variant"] for row in rows}):
        part = [row for row in rows if row["variant"] == variant]
        by_expected = {}
        for expected in ("ask", "search"):
            subset = [row for row in part if row["expected"] == expected]
            by_expected[expected] = {
                "n": len(subset),
                "matched": sum(row["decision"] == expected for row in subset),
                "ask": sum(row["decision"] == "ask" for row in subset),
                "search": sum(row["decision"] == "search" for row in subset),
                "reply": sum(row["decision"] == "reply" for row in subset),
            }
        summary[variant] = {
            "n": len(part),
            "matched": sum(row["decision"] == row["expected"] for row in part),
            "by_expected": by_expected,
            "gated": sum(row.get("gated", False) for row in part),
            "median_latency_ms": statistics.median(row["latency_ms"] for row in part),
            "median_input_tokens": statistics.median(row["input_tokens"] or 0 for row in part),
            "median_output_tokens": statistics.median(row["output_tokens"] or 0 for row in part),
        }
    return summary


async def run_conversations(agent, extract_message):
    results = []
    for index, turns in enumerate(CONVERSATIONS, start=1):
        thread_id = f"experiment-hearing-{index}-{int(time.time())}"
        log = []
        for utterance in turns:
            started = time.perf_counter()
            raw = await agent.run_agent(utterance, thread_id=thread_id)
            latency_ms = (time.perf_counter() - started) * 1000
            nodes = [next(iter(event.keys())) for event in raw.get("complete_raw_events", [])]
            products = raw.get("parsed_tool_content")
            log.append({
                "user": utterance,
                "assistant": extract_message(raw),
                "nodes": nodes,
                "products": len(products) if isinstance(products, list) else 0,
                "latency_ms": round(latency_ms),
                "error": raw.get("error"),
            })
        results.append({"conversation": index, "turns": log})
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", type=Path, required=True, help="Bedrock・モールのキーを読む .env")
    parser.add_argument("--baseline-ref", default="origin/main")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--set", choices=sorted(UTTERANCE_SETS), default="heldout")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--skip-conversations", action="store_true")
    args = parser.parse_args()

    load_dotenv(args.env)
    # 計測の会話を本番の会話履歴・反応のデータベースに書かない。
    for key in ("DATABASE_URL", "INTERACTION_DATABASE_URL", "ADMIN_DATABASE_URL"):
        os.environ.pop(key, None)

    args.out.mkdir(parents=True, exist_ok=True)
    repo = BACKEND.parents[1]
    baseline_source = subprocess.run(
        ["git", "show", f"{args.baseline_ref}:{AGENT_PATH}"],
        cwd=repo, check=True, capture_output=True, text=True,
    ).stdout
    baseline_path = args.out / "baseline_agent.py"
    baseline_path.write_text(baseline_source)
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    baseline_commit = subprocess.run(
        ["git", "rev-parse", "--short", args.baseline_ref], cwd=repo, capture_output=True, text=True,
    ).stdout.strip()

    from infrastructure.gateways.langgraph import langgraph_agent as current
    from infrastructure.gateways.langgraph.agent_response import extract_assistant_message
    from infrastructure.gateways.langgraph import hearing
    from infrastructure.gateways.langgraph.hearing import ASK_TOOL_NAME

    # 計測データの置き場に __pycache__ を残さない。
    sys.dont_write_bytecode = True
    baseline = load_module("baseline_agent", baseline_path)
    baseline_path.unlink()

    variants = {
        "baseline": (baseline.llm, baseline.SHOPPING_TOOLS, None),
        "hearing": (current.llm, current.SHOPPING_TOOLS, hearing),
    }

    rows = []
    for repeat in range(1, args.repeats + 1):
        for utterance, expected in UTTERANCE_SETS[args.set]:
            for variant, (llm, tools, variant_hearing) in variants.items():
                row = first_turn(llm, tools, utterance, ASK_TOOL_NAME, variant_hearing)
                row.update({"variant": variant, "repeat": repeat, "utterance": utterance, "expected": expected})
                rows.append(row)
                print(json.dumps({k: row[k] for k in ("variant", "utterance", "decision", "text")}, ensure_ascii=False))

    with (args.out / "responses.jsonl").open("w") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    summary = {
        "generated_at": now(),
        "commit": commit,
        "baseline_ref": args.baseline_ref,
        "baseline_commit": baseline_commit,
        "model": current.BEDROCK_MODEL_ID,
        "temperature": current.LLM_TEMPERATURE,
        "max_tokens": current.LLM_MAX_TOKENS,
        "repeats": args.repeats,
        "utterance_set": args.set,
        "config_version": {"hearing": current.AGENT_CONFIG_VERSION},
        "results": summarize(rows),
    }
    (args.out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(summary["results"], ensure_ascii=False, indent=2))

    if not args.skip_conversations:
        conversations = asyncio.run(run_conversations(current, extract_assistant_message))
        (args.out / "conversations.json").write_text(json.dumps(conversations, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps(conversations, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
