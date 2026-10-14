"""欲しいものが曖昧なときに、検索の前に聞き返す(ヒアリング)ための部品。

聞き返しを LLM の自由文に任せると、質問したのか雑談したのかをグラフ側で区別できず、
質問が続きすぎて検索に進まない状態を止められない。そこで最初の検索までは、
質問ツールか検索ツールのどちらかを必ず呼ばせ、質問は hearing ノードで返して往復を終える。
続けて聞ける回数はグラフ側で数え、上限に達したら検索を必須にする。

「品目と条件が分かっていれば聞かずに検索する」という判断も、プロンプトの指示だけでは
守られなかった(実測で具体的な発話の 3 分の 1 で聞き返した)。そこで質問ツールに、
品目とユーザーがすでに伝えたことを記録させ、聞いてよいかはグラフが決める。
"""

from typing import Literal

from langchain_core.messages import AIMessage, HumanMessage, RemoveMessage
from langchain_core.tools import tool
from langgraph.graph import END
from pydantic import BaseModel, Field

from infrastructure.gateways.langgraph.reply_language import is_wrong_language, latest_utterance

ASK_TOOL_NAME = "ask_shopper_preference"
# 検索せずに続けて聞き返せる回数。3 回目には聞き取った内容で必ず検索させ、
# 質問ばかりで商品が出てこない状態を作らない。
MAX_HEARING_QUESTIONS = 2
KNOWN_ASPECTS = ("用途", "使う人", "予算", "こだわり", "対応機種")
# 検索ツールだけを渡しても、プロンプトに名前のある質問ツールを呼ぶことがあった(実測)。
# 検索を必須にする往復では、ツールの指定に加えて LLM への入力でも検索を求める。
FORCE_SEARCH_NOTE = "（ここでは質問せず、ここまでに分かった内容で検索して）"


class AskShopperPreferenceInput(BaseModel):
    # 質問より先に置き、何が分かっているかを書いてから質問を考えさせる。
    item: str = Field(
        "",
        description="何を買うかが決まっていれば、その品目をユーザーの言葉のまま書く(例: イヤホン、earphones)。決まっていなければ空文字。",
    )
    known: list[Literal[KNOWN_ASPECTS]] = Field(
        default_factory=list,
        description="会話全体でユーザーがすでに伝えたこと。言われていないものは入れない。",
    )
    question: str = Field(
        ...,
        description=(
            "ユーザーに聞く質問。ユーザーの最新の発話と同じ言語で書く。"
            "検索結果を一番変える1点だけを聞き、答えやすい選択肢を2〜3個含める。1〜2文、80字以内。"
        ),
    )


@tool(ASK_TOOL_NAME, args_schema=AskShopperPreferenceInput)
def ask_shopper_preference_tool(question: str, item: str = "", known: list[str] | None = None) -> str:
    """欲しいものが曖昧で、検索の前に聞き取りが必要なときに、ユーザーへ質問を1つだけする。商品検索ツールと同時に呼ばない。"""
    # 実行はしない。llm_agent の後で hearing ノードへ分岐し、質問を返答として返す。
    return question


def must_search(state) -> bool:
    return bool(state.get("force_search")) or (state.get("hearing_count") or 0) >= MAX_HEARING_QUESTIONS


def _is_turn_start(state) -> bool:
    messages = state.get("messages", [])
    return bool(messages) and isinstance(messages[-1], HumanMessage)


def binding_for_turn(search_tools: list, state) -> dict:
    """この LLM 呼び出しに渡すツールと tool_choice を決める。

    - 検索しなければならない往復: 検索ツールだけを渡し、呼び出しを必須にする
    - まだ一度も検索していない会話の、往復の最初の呼び出し: 質問か検索のどちらかを必須にする。
      文章での聞き返しは数えられず、上限を越えて聞き続けた(実測)ため
    - それ以外(検索結果を受けた返答、商品を見せた後の会話): 自由に返答させる
    """
    if must_search(state):
        return {"tools": list(search_tools), "tool_choice": "any"}
    tools = [*search_tools, ask_shopper_preference_tool]
    if not state.get("searched") and _is_turn_start(state):
        return {"tools": tools, "tool_choice": "any"}
    return {"tools": tools, "tool_choice": None}


def with_force_search_note(llm_messages: list, state) -> list:
    """検索を必須にする往復では、最後の発話に検索を求める一文を足す(LLM への入力だけ)。"""
    if not must_search(state) or not llm_messages or not isinstance(llm_messages[-1], HumanMessage):
        return llm_messages
    last = llm_messages[-1]
    return [*llm_messages[:-1], HumanMessage(content=f"{last.content}\n{FORCE_SEARCH_NOTE}", id=last.id)]


def _call_name(call) -> str | None:
    if isinstance(call, dict):
        return call.get("name")
    return getattr(call, "name", None)


def _ask_calls(message) -> list:
    return [call for call in (getattr(message, "tool_calls", None) or []) if _call_name(call) == ASK_TOOL_NAME]


def has_ask_calls(message) -> bool:
    return bool(_ask_calls(message))


def has_search_calls(message) -> bool:
    calls = getattr(message, "tool_calls", None) or []
    return any(_call_name(call) != ASK_TOOL_NAME for call in calls)


def drop_ask_when_searching(message: AIMessage) -> AIMessage:
    """質問と検索を同時に出したときは、検索を優先して質問の呼び出しを取り除く。

    質問の呼び出しを残すと ToolNode が実行できないツールとしてエラーを返し、
    次の往復で対応する結果のない tool_use が Bedrock に送られる。
    """
    if not _ask_calls(message) or not has_search_calls(message):
        return message

    tool_calls = [call for call in message.tool_calls if _call_name(call) != ASK_TOOL_NAME]
    content = message.content
    if isinstance(content, list):
        content = [
            part
            for part in content
            if not (
                isinstance(part, dict)
                and part.get("type") == "tool_use"
                and part.get("name") == ASK_TOOL_NAME
            )
        ]
    return message.model_copy(update={"tool_calls": tool_calls, "content": content})


def _ask_args(message) -> dict:
    for call in _ask_calls(message):
        args = call.get("args", {}) if isinstance(call, dict) else getattr(call, "args", {})
        return args or {}
    return {}


def question_is_premature(message) -> bool:
    """品目が決まっていて、ほかに1つでも分かっていることがあれば、聞く前に検索して見せる。

    細かい条件(年齢・容量・予算など)は、商品を見せた後の返答で聞く。
    known は列挙の外の値を返すことがあったため、決めた項目だけを数える。
    """
    args = _ask_args(message)
    item = str(args.get("item") or "").strip()
    known = [aspect for aspect in (args.get("known") or []) if aspect in KNOWN_ASPECTS]
    return bool(item) and bool(known)


def route_after_llm(state) -> str:
    messages = state.get("messages", [])
    if not messages:
        return END
    last = messages[-1]
    if not (getattr(last, "tool_calls", None) or []):
        return END
    if _ask_calls(last) and not has_search_calls(last):
        # 検索を必須にした後も質問が来たら、取り消しを繰り返さず質問として返す(ループさせない)。
        if question_is_premature(last) and not state.get("force_search"):
            return "search_instead"
        # 日本語以外の発話に日本語で聞き返したら(英語の発話の 3/7 回、実測)、1 回だけ書き直させる。
        # 書き直しても日本語なら、往復を止めないためそのまま返す。
        if not state.get("language_retry") and is_wrong_language(latest_utterance(messages), hearing_question(last)):
            return "retry_language"
        return "hearing"
    return "tools"


def search_instead_node(state) -> dict:
    """早すぎる質問を履歴から消し、次の llm_agent で検索を必須にする。"""
    last = state.get("messages", [])[-1]
    return {"messages": [RemoveMessage(id=last.id)], "force_search": True}


def retry_language_node(state) -> dict:
    """発話と違う言語の質問を履歴から消し、次の llm_agent でもう一度書かせる。"""
    last = state.get("messages", [])[-1]
    return {"messages": [RemoveMessage(id=last.id)], "language_retry": True}


def _text_content(message) -> str:
    content = getattr(message, "content", "")
    if isinstance(content, list):
        return "".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return str(content or "")


def hearing_question(message) -> str:
    question = str(_ask_args(message).get("question", "")).strip()
    return question or _text_content(message).strip()


def hearing_node(state) -> dict:
    """質問ツールの呼び出しを、同じ id の質問文の AIMessage に置き換えて往復を終える。

    tool_use を履歴に残すと、対応する ToolMessage が直近のツール結果として扱われ、
    直前に見せた商品の一覧が LLM の文脈から外れる。置き換えれば、次の往復の
    「この中でどれがいい」に直前の検索結果で答えられる。
    """
    messages = state.get("messages", [])
    last = messages[-1]
    question = hearing_question(last)
    replaced = AIMessage(content=question, id=last.id)
    return {
        "messages": [replaced],
        "hearing_count": (state.get("hearing_count") or 0) + 1,
        "force_search": False,
        "language_retry": False,
    }
