"""返答の言語を、利用者の最新の発話の言語にそろえるための部品。

システムプロンプトと例文が日本語なので、プロンプトの指示だけでは日本語以外の発話にも
日本語で返すおそれがある。日本語以外の発話のときだけ、LLM への入力の最新の発話の直後に
言語の指示を足す(会話の状態には残さない)。検索結果を受けて返答を書く呼び出しでも
最新の発話に付くので、ツール結果の後の返答にも効く。
"""

from langchain_core.messages import HumanMessage

from domain.services.agent_message_policy import AgentMessagePolicy

# 英語で書くが、英語で返させる指示にならないよう「上の発話の言語」と書く。
# 聞き返しの質問はツールの引数に書かれるため、返答だけでなく質問も対象だと明記する。
REPLY_LANGUAGE_NOTE = (
    "(Write your reply, and any question you ask through a tool, in the same language as the message above. "
    "Do not use Japanese or English unless the message above is written in it.)"
)


def needs_language_note(text: str) -> bool:
    """文字を含み、かな・漢字を含まない発話。数字や記号だけの発話では言語が分からないので足さない。"""
    return any(ch.isalpha() for ch in text) and not AgentMessagePolicy.is_japanese(text)


def with_reply_language_note(llm_messages: list) -> list:
    for index in range(len(llm_messages) - 1, -1, -1):
        message = llm_messages[index]
        if not isinstance(message, HumanMessage):
            continue
        if not isinstance(message.content, str) or not needs_language_note(message.content):
            return llm_messages
        noted = HumanMessage(content=f"{message.content}\n{REPLY_LANGUAGE_NOTE}", id=message.id)
        return [*llm_messages[:index], noted, *llm_messages[index + 1:]]
    return llm_messages


def latest_utterance(messages: list) -> str:
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            return message.content if isinstance(message.content, str) else ""
    return ""


def is_wrong_language(utterance: str, text: str) -> bool:
    """日本語以外の発話に、日本語で書いた文。英語とタガログ語のような同じ文字の言語どうしは区別できない。"""
    return needs_language_note(utterance) and AgentMessagePolicy.is_japanese(text)
