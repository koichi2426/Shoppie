from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from infrastructure.gateways.langgraph.reply_language import (
    REPLY_LANGUAGE_NOTE,
    with_reply_language_note,
)


def test_note_is_added_to_latest_non_japanese_utterance_after_tool_results():
    messages = [
        HumanMessage(content="イヤホン欲しい", id="h1"),
        AIMessage(content="どっちが近い？", id="a1"),
        HumanMessage(content="murang wireless earphones", id="h2"),
        AIMessage(content="", id="a2", tool_calls=[{"name": "search", "args": {}, "id": "t1"}]),
        ToolMessage(content="[]", tool_call_id="t1"),
    ]
    noted = with_reply_language_note(messages)
    assert noted[2].content == f"murang wireless earphones\n{REPLY_LANGUAGE_NOTE}"
    assert noted[2].id == "h2"
    assert noted[0].content == "イヤホン欲しい"
    # 会話の状態に残る元のメッセージは書き換えない。
    assert messages[2].content == "murang wireless earphones"


def test_note_is_not_added_to_japanese_or_number_only_utterances():
    for text in ("1万円以内のケトル", "5000"):
        messages = [HumanMessage(content=text, id="h1")]
        assert with_reply_language_note(messages) == messages
