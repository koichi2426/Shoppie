from typing import Any

from infrastructure.log_util import normalize_messages

# hearing は検索の前に聞き返したときの質問文を返すノード。
REPLY_NODES = ("llm_agent", "hearing")


def extract_assistant_message(response: dict[str, Any]) -> str:
    for event in reversed(response.get("complete_raw_events", [])):
        node = next((name for name in REPLY_NODES if name in event), None)
        if node is None:
            continue
        messages = normalize_messages(event[node].get("messages", []))
        if not messages:
            continue
        last = messages[-1]
        content = getattr(last, "content", "") or ""
        if content:
            return str(content)
    return ""
