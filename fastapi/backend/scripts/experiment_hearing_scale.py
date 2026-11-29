"""聞き返すか検索するかの 1 往復目の判断を、構成(コミット)ごとに同じ発話の一覧で数える。

experiment_hearing.py は発話がセットあたり 14 個で、構成の差が数回分しか出なかった。
ここでは発話の一覧を JSON で受け取り、測りたいコミットを展開した作業ツリーの
langgraph_agent・hearing をそのまま読み込んで動かす。1 往復目のグラフ
(llm_agent → 質問の取り消し → llm_agent)は、そのコミットの llm_node と
route_after_llm で組み、検索ツールと hearing ノードの手前で止める(モール API は呼ばない)。

使い方(測りたい作業ツリーの fastapi/backend で実行する):
  PYTHONPATH=. python <このファイル> --env <.env> --utterances <utterances.json> \
      --arm r13 --repeats 3 --out <responses.jsonl>
"""

import argparse
import json
import logging
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from dotenv import load_dotenv


def classify(message, ask_tool_name):
    calls = getattr(message, "tool_calls", None) or []
    names = [call["name"] for call in calls]
    text = message.content
    if isinstance(text, list):
        text = "".join(part.get("text", "") for part in text if isinstance(part, dict) and part.get("type") == "text")
    if any(name != ask_tool_name for name in names):
        return "search", names, text
    if names:
        return "ask", names, calls[0]["args"].get("question", "")
    # ツールを呼ばずに文章で聞き返した回も、聞き返しとして数える。
    if "？" in text or "?" in text:
        return "ask", names, text
    return "reply", names, text


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", type=Path, required=True)
    parser.add_argument("--utterances", type=Path, required=True)
    parser.add_argument("--arm", required=True)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--out", type=Path, required=True)
    # Bedrock の分あたりの上限を超えると、小さな呼び出しまで全部断られた(実測)。間隔を空けて投げる。
    parser.add_argument("--min-interval", type=float, default=0.0, help="発話ごとの最小の間隔(秒)")
    parser.add_argument("--resume", action="store_true", help="--out にある発話と回はとばして追記する")
    args = parser.parse_args()

    load_dotenv(args.env)
    # 計測の会話を本番の会話履歴・反応のデータベースに書かない。
    for key in ("DATABASE_URL", "INTERACTION_DATABASE_URL", "ADMIN_DATABASE_URL"):
        os.environ.pop(key, None)
    sys.dont_write_bytecode = True
    logging.disable(logging.WARNING)

    from langchain_core.messages import AIMessage, HumanMessage
    from langgraph.graph import END, START, StateGraph

    from infrastructure.gateways.langgraph import hearing
    from infrastructure.gateways.langgraph import langgraph_agent as agent

    ask_tool_name = hearing.ASK_TOOL_NAME
    graph = StateGraph(agent.State)
    graph.add_node("llm_agent", agent.llm_node)
    graph.add_edge(START, "llm_agent")
    # 1 往復目の中で llm_agent に戻る分岐(質問の取り消し・言語の書き直し)だけ残す。
    loops = {name: getattr(hearing, f"{name}_node") for name in ("search_instead", "retry_language")
             if hasattr(hearing, f"{name}_node")}
    for name, node in loops.items():
        graph.add_node(name, node)
        graph.add_edge(name, "llm_agent")

    def route(state):
        nxt = hearing.route_after_llm(state)
        return nxt if nxt in loops else END

    graph.add_conditional_edges("llm_agent", route)
    app = graph.compile()

    pace = {"next": 0.0}
    pace_lock = threading.Lock()

    def wait_turn():
        with pace_lock:
            now = time.monotonic()
            start = max(now, pace["next"])
            pace["next"] = start + args.min_interval
        time.sleep(max(0.0, start - now))

    def run_once(item, repeat):
        wait_turn()
        for attempt in range(10):
            try:
                calls, visited = [], []
                started = time.perf_counter()
                for update in app.stream(
                    {"messages": [HumanMessage(content=item["utterance"])]},
                    config={"configurable": {"thread_id": f"scale-{args.arm}-{item['id']}-{repeat}"}},
                    stream_mode="updates",
                ):
                    for node, value in update.items():
                        visited.append(node)
                        if node != "llm_agent":
                            continue
                        message = value["messages"]
                        message = message[-1] if isinstance(message, list) else message
                        if isinstance(message, AIMessage):
                            calls.append(message)
                latency_ms = (time.perf_counter() - started) * 1000
                break
            except Exception as error:  # Bedrock のスロットリングは待って再実行する
                if "Throttl" not in str(error) and "TooManyRequests" not in str(error):
                    raise
                time.sleep(min(2 ** attempt, 60) + 1)
        else:
            raise RuntimeError("Bedrock のスロットリングが続いた")

        final = calls[-1]
        decision, names, text = classify(final, ask_tool_name)
        first_ask = next((c["args"] for m in calls for c in (m.tool_calls or []) if c["name"] == ask_tool_name), None)
        usage = [getattr(m, "usage_metadata", None) or {} for m in calls]
        return {
            **item,
            "arm": args.arm,
            "repeat": repeat,
            "decision": decision,
            "tools": names,
            "text": text,
            "first_ask_args": first_ask,
            "gated": "search_instead" in visited,
            "language_retry": "retry_language" in visited,
            "llm_calls": len(calls),
            "latency_ms": round(latency_ms),
            "input_tokens": sum(u.get("input_tokens") or 0 for u in usage),
            "output_tokens": sum(u.get("output_tokens") or 0 for u in usage),
        }

    items = json.loads(args.utterances.read_text())
    jobs = [(item, repeat) for repeat in range(1, args.repeats + 1) for item in items]
    if args.resume and args.out.exists():
        done_keys = {(row["id"], row["repeat"]) for row in map(json.loads, args.out.open())}
        jobs = [(item, repeat) for item, repeat in jobs if (item["id"], repeat) not in done_keys]
    lock = threading.Lock()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    meta = {
        "arm": args.arm,
        "commit": commit,
        "model": agent.BEDROCK_MODEL_ID,
        "temperature": getattr(agent, "LLM_TEMPERATURE", None),
        "max_tokens": getattr(agent, "LLM_MAX_TOKENS", None),
        "config_version": getattr(agent, "AGENT_CONFIG_VERSION", None),
        "repeats": args.repeats,
        "n_utterances": len(items),
    }
    if not args.resume:
        args.out.with_suffix(".meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n")

    done = 0
    with args.out.open("a" if args.resume else "w") as handle, ThreadPoolExecutor(max_workers=args.workers) as pool:
        for row in pool.map(lambda job: run_once(*job), jobs):
            with lock:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
                handle.flush()
                done += 1
                if done % 50 == 0:
                    print(f"[{args.arm}] {done}/{len(jobs)}", flush=True)


if __name__ == "__main__":
    main()
