import json

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from infrastructure.gateways.langgraph.agent_response import extract_assistant_message
from infrastructure.gateways.langgraph.hearing import (
    ASK_TOOL_NAME,
    MAX_HEARING_QUESTIONS,
    ask_shopper_preference_tool,
    drop_ask_when_searching,
    has_ask_calls,
    has_search_calls,
    hearing_node,
    FORCE_SEARCH_NOTE,
    binding_for_turn,
    question_is_premature,
    retry_language_node,
    route_after_llm,
    search_instead_node,
    with_force_search_note,
)
from infrastructure.gateways.langgraph.tool_result_summary import messages_for_llm

SEARCH_TOOL = "search_yahoo_products_with_filters_tool"


def _ask(question: str, message_id: str = "ai-ask", item: str = "", known: list | None = None) -> AIMessage:
    args = {"item": item, "known": known or [], "question": question}
    return AIMessage(
        content=[
            {"type": "text", "text": "聞いてみるね"},
            {"type": "tool_use", "id": "call-ask", "name": ASK_TOOL_NAME, "input": args},
        ],
        tool_calls=[{"id": "call-ask", "name": ASK_TOOL_NAME, "args": args}],
        id=message_id,
    )


def _search(call_id: str = "call-search") -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"id": call_id, "name": SEARCH_TOOL, "args": {"query": "イヤホン"}}],
    )


def _names(binding):
    return [getattr(tool, "name", tool) for tool in binding["tools"]]


def test_binding_requires_question_or_search_until_first_search():
    turn_start = {"messages": [HumanMessage(content="プレゼント")]}
    binding = binding_for_turn(["search"], turn_start)
    assert _names(binding) == ["search", ASK_TOOL_NAME]
    assert binding["tool_choice"] == "any"

    after_tool = {"messages": [HumanMessage(content="イヤホン"), _search(), ToolMessage(content="[]", tool_call_id="call-search")]}
    assert binding_for_turn(["search"], after_tool)["tool_choice"] is None

    searched = {**turn_start, "searched": True}
    assert binding_for_turn(["search"], searched)["tool_choice"] is None


def test_binding_forces_search_at_limit_or_after_premature_question():
    for state in (
        {"messages": [HumanMessage(content="母に")], "hearing_count": MAX_HEARING_QUESTIONS},
        {"messages": [HumanMessage(content="子ども用ヘルメット")], "force_search": True, "searched": True},
    ):
        binding = binding_for_turn(["search"], state)
        assert _names(binding) == ["search"]
        assert binding["tool_choice"] == "any"


def test_force_search_note_is_added_only_when_search_is_required():
    messages = [HumanMessage(content="母に", id="h1")]

    assert with_force_search_note(messages, {"hearing_count": 0}) == messages
    noted = with_force_search_note(messages, {"hearing_count": MAX_HEARING_QUESTIONS})
    assert noted[-1].content == f"母に\n{FORCE_SEARCH_NOTE}"
    assert messages[-1].content == "母に"


def test_question_is_premature_only_when_item_and_condition_known():
    assert not question_is_premature(_ask("誰に贈る？"))
    assert not question_is_premature(_ask("何に使う？", item="イヤホン"))
    assert not question_is_premature(_ask("何を買う？", known=["使う人"]))
    assert not question_is_premature(_ask("何に使う？", item="スピーカー", known=["何でもいい", "おまかせ"]))
    assert question_is_premature(_ask("何歳？", item="自転車ヘルメット", known=["使う人"]))
    assert route_after_llm({"messages": [_ask("何歳？", item="ヘルメット", known=["使う人"])]}) == "search_instead"


def test_premature_question_after_forced_search_is_returned_without_loop():
    state = {"messages": [_ask("何歳？", item="ヘルメット", known=["使う人"])], "force_search": True}

    assert route_after_llm(state) == "hearing"
    assert hearing_node(state)["force_search"] is False


def test_search_instead_removes_question_and_forces_search():
    result = search_instead_node({"messages": [HumanMessage(content="子ども用ヘルメット"), _ask("何歳？", "ai-x")]})

    assert result["force_search"] is True
    assert result["messages"][0].id == "ai-x"


def test_route_after_llm_separates_question_search_and_reply():
    assert route_after_llm({"messages": [_ask("誰へのプレゼント？")]}) == "hearing"
    assert route_after_llm({"messages": [_search()]}) == "tools"
    assert route_after_llm({"messages": [AIMessage(content="見つけたよ！")]}) == END


def test_drop_ask_when_searching_keeps_only_search_call():
    mixed = AIMessage(
        content=[
            {"type": "tool_use", "id": "call-ask", "name": ASK_TOOL_NAME, "input": {"question": "予算は？"}},
            {"type": "tool_use", "id": "call-search", "name": SEARCH_TOOL, "input": {"query": "イヤホン"}},
        ],
        tool_calls=[
            {"id": "call-ask", "name": ASK_TOOL_NAME, "args": {"question": "予算は？"}},
            {"id": "call-search", "name": SEARCH_TOOL, "args": {"query": "イヤホン"}},
        ],
    )

    result = drop_ask_when_searching(mixed)

    assert [call["name"] for call in result.tool_calls] == [SEARCH_TOOL]
    assert [part["name"] for part in result.content] == [SEARCH_TOOL]
    assert route_after_llm({"messages": [result]}) == "tools"


def test_hearing_node_replaces_tool_call_with_question_text():
    result = hearing_node({"messages": [HumanMessage(content="プレゼント"), _ask("誰に贈る？")], "hearing_count": 1})

    replaced = result["messages"][0]
    assert replaced.id == "ai-ask"
    assert replaced.content == "誰に贈る？"
    assert not replaced.tool_calls
    assert result["hearing_count"] == 2


def test_question_after_search_keeps_previous_products_for_llm():
    """聞き返した後も、直前に見せた商品を LLM が参照できる。"""
    products = json.dumps([{"title": "イヤホンA", "price": 3000}], ensure_ascii=False)
    history = [
        HumanMessage(content="イヤホン"),
        _search(),
        ToolMessage(content=products, tool_call_id="call-search", name=SEARCH_TOOL),
        AIMessage(content="見つけたよ！"),
        HumanMessage(content="うーん"),
    ]
    question = hearing_node({"messages": [*history, _ask("通勤用と運動用ならどっち？")]})["messages"][0]

    llm_messages = messages_for_llm([*history, question])

    assert any(isinstance(message, ToolMessage) for message in llm_messages)
    assert llm_messages[-1].content == "通勤用と運動用ならどっち？"


class _ScriptedLLM:
    """渡されたツールを記録し、決めた順に AIMessage を返す。"""

    def __init__(self, replies):
        self.replies = list(replies)
        self.bound_tool_names = []
        self.tool_choices = []

    def __call__(self, state):
        binding = binding_for_turn(["search"], state)
        self.bound_tool_names.append(_names(binding))
        self.tool_choices.append(binding["tool_choice"])
        result = drop_ask_when_searching(self.replies.pop(0))
        if has_search_calls(result):
            return {"messages": result, "hearing_count": 0, "force_search": False, "searched": True,
                    "language_retry": False}
        if not has_ask_calls(result):
            return {"messages": result, "language_retry": False}
        return {"messages": result}


def _graph(llm):
    from typing_extensions import Annotated, TypedDict
    from langgraph.graph.message import AnyMessage, add_messages

    class State(TypedDict):
        messages: Annotated[list[AnyMessage], add_messages]
        hearing_count: int
        force_search: bool
        searched: bool
        language_retry: bool

    def tool(state):
        call_id = state["messages"][-1].tool_calls[0]["id"]
        return {"messages": [ToolMessage(content="[]", tool_call_id=call_id, name=SEARCH_TOOL)]}

    graph = StateGraph(State)
    graph.add_node("llm_agent", llm)
    graph.add_node("tool", tool)
    graph.add_node("hearing", hearing_node)
    graph.add_node("search_instead", search_instead_node)
    graph.add_node("retry_language", retry_language_node)
    graph.add_edge(START, "llm_agent")
    graph.add_conditional_edges(
        "llm_agent",
        route_after_llm,
        {"tools": "tool", "hearing": "hearing", "search_instead": "search_instead",
         "retry_language": "retry_language", END: END},
    )
    graph.add_edge("tool", "llm_agent")
    graph.add_edge("hearing", END)
    graph.add_edge("search_instead", "llm_agent")
    graph.add_edge("retry_language", "llm_agent")
    return graph.compile(checkpointer=MemorySaver())


def test_graph_stops_asking_after_limit_and_resets_after_search():
    llm = _ScriptedLLM([
        _ask("誰に贈る？", "ai-1"),
        _ask("予算はどれくらい？", "ai-2"),
        _search("call-1"),
        AIMessage(content="見つけたよ！母の日ならハンカチに絞る？"),
        _ask("色の好みはある？", "ai-3"),
    ])
    app = _graph(llm)
    config = {"configurable": {"thread_id": "t"}}

    first = list(app.stream({"messages": [HumanMessage(content="プレゼント探してる")]}, config))
    assert extract_assistant_message({"complete_raw_events": first}) == "誰に贈る？"
    list(app.stream({"messages": [HumanMessage(content="母に")]}, config))
    assert app.get_state(config).values["hearing_count"] == MAX_HEARING_QUESTIONS

    third = list(app.stream({"messages": [HumanMessage(content="3000円くらい")]}, config))
    assert extract_assistant_message({"complete_raw_events": third}) == "見つけたよ！母の日ならハンカチに絞る？"
    assert ASK_TOOL_NAME not in llm.bound_tool_names[2]
    assert llm.tool_choices[2] == "any"
    assert app.get_state(config).values["hearing_count"] == 0

    list(app.stream({"messages": [HumanMessage(content="もう少し見たい")]}, config))
    assert ASK_TOOL_NAME in llm.bound_tool_names[4]
    # 商品を見せた後は、文章で答えてよい(「この中でどれがいい」など)。
    assert llm.tool_choices[4] is None
    stored = app.get_state(config).values["messages"]
    assert not any(
        call["name"] == ASK_TOOL_NAME
        for message in stored
        for call in (getattr(message, "tool_calls", None) or [])
    )


def test_graph_searches_instead_of_premature_question():
    llm = _ScriptedLLM([
        _ask("何歳くらい？", "ai-early", item="自転車ヘルメット", known=["使う人"]),
        _search("call-1"),
        AIMessage(content="見つけたよ！何歳くらいの子かな？"),
    ])
    app = _graph(llm)
    config = {"configurable": {"thread_id": "t"}}

    events = list(app.stream({"messages": [HumanMessage(content="子ども用の自転車ヘルメット")]}, config))

    assert [next(iter(event)) for event in events] == ["llm_agent", "search_instead", "llm_agent", "tool", "llm_agent"]
    assert llm.tool_choices == ["any", "any", None]
    assert extract_assistant_message({"complete_raw_events": events}) == "見つけたよ！何歳くらいの子かな？"
    values = app.get_state(config).values
    assert values["force_search"] is False
    assert not any(message.id == "ai-early" for message in values["messages"])


def test_graph_rewrites_japanese_question_to_non_japanese_utterance_once():
    llm = _ScriptedLLM([
        _ask("イヤホンは何に使うのかな？", "ai-ja"),
        _ask("What will you mainly use them for, commuting or workouts?", "ai-en"),
    ])
    app = _graph(llm)
    config = {"configurable": {"thread_id": "t"}}

    events = list(app.stream({"messages": [HumanMessage(content="I'm looking for earphones")]}, config))

    assert [next(iter(event)) for event in events] == ["llm_agent", "retry_language", "llm_agent", "hearing"]
    assert extract_assistant_message({"complete_raw_events": events}) == (
        "What will you mainly use them for, commuting or workouts?"
    )
    values = app.get_state(config).values
    assert values["language_retry"] is False
    assert values["hearing_count"] == 1
    assert not any(message.id == "ai-ja" for message in values["messages"])


def test_graph_returns_question_when_rewrite_is_still_japanese():
    llm = _ScriptedLLM([
        _ask("バッグは何に使う？", "ai-1"),
        _ask("通勤・旅行どっちが近い？", "ai-2"),
    ])
    app = _graph(llm)
    config = {"configurable": {"thread_id": "t"}}

    events = list(app.stream({"messages": [HumanMessage(content="I need a new bag")]}, config))

    assert [next(iter(event)) for event in events] == ["llm_agent", "retry_language", "llm_agent", "hearing"]
    assert extract_assistant_message({"complete_raw_events": events}) == "通勤・旅行どっちが近い？"
    assert app.get_state(config).values["language_retry"] is False


def test_route_does_not_rewrite_japanese_question_to_japanese_utterance():
    state = {"messages": [HumanMessage(content="イヤホン欲しい"), _ask("何に使う？")]}
    assert route_after_llm(state) == "hearing"

