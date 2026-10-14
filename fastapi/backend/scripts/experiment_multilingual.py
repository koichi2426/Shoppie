"""日本語以外の発話に、Shoppie が同じ言語で返すかを API 越しに確かめる。

API に会話を流し、返答・商品件数・商品名の先頭 3 件を記録する。返答の言語の判定は人が読んで行う
(英語とタガログ語はどちらもラテン文字で、文字種では区別できないため)。
会話ごとに新しい context_id を使い、終わったら DELETE /context/{id} で会話の文脈を消す。

使い方:
  python scripts/experiment_multilingual.py --set conversations --out rows.json
  python scripts/experiment_multilingual.py --set ambiguous --api http://localhost:8000 --out rows.json
"""
import argparse
import json
import time
import urllib.request
import uuid

# (言語, 種類, 発話の列)。1 つの会話の中で発話を順に送る。
SETS = {
    "conversations": [
        ("en", "search", ["wireless earbuds for commuting under 10000 yen", "which one is the cheapest?"]),
        ("en", "ambiguous", ["I want to buy a gift for my mom"]),
        ("tl", "search", ["Naghahanap ako ng murang wireless earphones para sa pag-commute, wala pang 10000 yen", "Alin ang pinakamura dito?"]),
        ("tl", "ambiguous", ["Gusto kong bumili ng regalo para sa nanay ko"]),
        ("ja", "search", ["通勤で使うワイヤレスイヤホン、1万円以内で", "この中で一番安いのは？"]),
        ("ja", "ambiguous", ["母へのプレゼントを探してる"]),
        ("ja→en", "switch", ["電気ケトルを探してる、5000円以内", "Can you show me ones with temperature control?"]),
    ],
    "ambiguous": [
        ("en", "ambiguous", ["I want to buy a gift for my mom"]),
        ("en", "ambiguous", ["I want to buy a gift for my mom"]),
        ("en", "ambiguous", ["I'm looking for earphones"]),
        ("en", "ambiguous", ["Something to make working from home more comfortable"]),
        ("en", "ambiguous", ["I need a new bag"]),
        ("en", "ambiguous", ["any recommendations for a birthday present?"]),
        ("tl", "ambiguous", ["Naghahanap ako ng earphones"]),
        ("tl", "ambiguous", ["Kailangan ko ng bagong bag"]),
        ("tl", "ambiguous", ["May maire-recommend ka bang regalo sa birthday?"]),
    ],
}


def _request(api: str, path: str, method: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(api + path, data=data, headers={"Content-Type": "application/json"}, method=method)
    with urllib.request.urlopen(req, timeout=90) as res:
        raw = res.read()
    return json.loads(raw) if raw else None


def run(api: str, conversations: list) -> list[dict]:
    rows = []
    for lang, kind, utterances in conversations:
        context_id = str(uuid.uuid4())
        for turn, text in enumerate(utterances, 1):
            started = time.perf_counter()
            data = _request(api, "/request-assistance", "POST", {"text": text, "context_id": context_id})
            products = data["response"].get("products") or []
            row = {
                "lang": lang,
                "kind": kind,
                "turn": turn,
                "utterance": text,
                "message": data["response"]["message"],
                "product_count": len(products),
                "marketplaces": sorted({p.get("marketplace") or "" for p in products}),
                "sample_titles": [p.get("title", "")[:60] for p in products[:3]],
                "elapsed_ms": round((time.perf_counter() - started) * 1000),
                "config_version": data.get("config_version"),
            }
            rows.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
        _request(api, f"/context/{context_id}", "DELETE")
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="https://api.shoppie-agent.com")
    parser.add_argument("--set", choices=sorted(SETS), required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    rows = run(args.api.rstrip("/"), SETS[args.set])
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
