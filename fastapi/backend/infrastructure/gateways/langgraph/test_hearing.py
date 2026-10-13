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
    has_search_calls,
    hearing_node,
    route_after_llm,
    tool_choice_for_turn,
    tools_for_turn,
)
from infrastructure.gateways.langgraph.tool_result_summary import messages_for_llm

SEARCH_TOOL = "search_yahoo_products_with_filters_tool"


def _ask(question: str, message_id: str = "ai-ask") -> AIMessage:
    return AIMessage(
        content=[
            {"type": "text", "text": "聞いてみるね"},
            {"type": "tool_use", "id": "call-ask", "name": ASK_TOOL_NAME, "input": {"question": question}},
        ],
        tool_calls=[{"id": "call-ask", "name": ASK_TOOL_NAME, "args": {"question": question}}],
        id=message_id,
    )


def _search(call_id: str = "call-search") -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"id": call_id, "name": SEARCH_TOOL, "args": {"query": "イヤホン"}}],
    )


def test_tools_for_turn_removes_ask_tool_at_limit():
    search_tools = ["yahoo", "rakuten"]

    assert tools_for_turn(search_tools, 0)[-1] is ask_shopper_preference_tool
    assert tools_for_turn(search_tools, MAX_HEARING_QUESTIONS - 1)[-1] is ask_shopper_preference_tool
    assert tools_for_turn(search_tools, MAX_HEARING_QUESTIONS) == search_tools


def test_tool_choice_requires_search_at_limit():
    assert tool_choice_for_turn(MAX_HEARING_QUESTIONS - 1) is None
    assert tool_choice_for_turn(MAX_HEARING_QUESTIONS) == "any"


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
        hearing_count = state.get("hearing_count") or 0
        tools = tools_for_turn(["search"], hearing_count)
        self.bound_tool_names.append([getattr(tool, "name", tool) for tool in tools])
        self.tool_choices.append(tool_choice_for_turn(hearing_count))
        result = drop_ask_when_searching(self.replies.pop(0))
        if has_search_calls(result):
            return {"messages": result, "hearing_count": 0}
        return {"messages": result}


def _graph(llm):
    from typing_extensions import Annotated, TypedDict
    from langgraph.graph.message import AnyMessage, add_messages

    class State(TypedDict):
        messages: Annotated[list[AnyMessage], add_messages]
        hearing_count: int

    def tool(state):
        call_id = state["messages"][-1].tool_calls[0]["id"]
        return {"messages": [ToolMessage(content="[]", tool_call_id=call_id, name=SEARCH_TOOL)]}

    graph = StateGraph(State)
    graph.add_node("llm_agent", llm)
    graph.add_node("tool", tool)
    graph.add_node("hearing", hearing_node)
    graph.add_edge(START, "llm_agent")
    graph.add_conditional_edges("llm_agent", route_after_llm, {"tools": "tool", "hearing": "hearing", END: END})
    graph.add_edge("tool", "llm_agent")
    graph.add_edge("hearing", END)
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
    stored = app.get_state(config).values["messages"]
    assert not any(
        call["name"] == ASK_TOOL_NAME
        for message in stored
        for call in (getattr(message, "tool_calls", None) or [])
    )
