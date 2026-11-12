import importlib.util
import json
from pathlib import Path

import pytest
from dify_plugin.entities.tool import ToolInvokeMessage


MODULE_PATH = Path(__file__).parents[1] / "tools" / "sanvist_dify_ask.py"
SPEC = importlib.util.spec_from_file_location("sanvist_dify_ask", MODULE_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
ToolClass = MODULE.SanvistDifyAskTool


def test_progress_frame_is_flat_and_keeps_sanvist_wrapper():
    progress = {
        "stage": "node_started",
        "phase": "started",
        "message": "开始正在执行",
        "dify_event": "node_started",
        "conversation_id": "c-1",
    }
    assert ToolClass._frame_progress(progress) == (
        '<SANVIST>{"stage":"node_started","phase":"started",'
        '"message":"开始正在执行","dify_event":"node_started",'
        '"conversation_id":"c-1"}</SANVIST>\n'
    )


def test_node_title_becomes_progress_message_without_event_data_envelope():
    progress = ToolClass._progress_data(
        "node_finished",
        {"data": {"title": "查询事实数据", "status": "succeeded"}},
    )
    assert progress == {
        "stage": "node_finished",
        "phase": "completed",
        "message": "查询事实数据执行完成",
        "dify_event": "node_finished",
    }
    assert "event" not in progress
    assert "data" not in progress


def test_dify_stream_keeps_answer_chunks_and_native_progress():
    tool = object.__new__(ToolClass)
    tool._stream_sse = lambda payload: iter(
        [
            ("", {"event": "workflow_started", "conversation_id": "c-1"}),
            (
                "",
                {
                    "event": "node_started",
                    "conversation_id": "c-1",
                    "data": {"title": "指标加工与事实句"},
                },
            ),
            ("", {"event": "message", "answer": "报表", "conversation_id": "c-1"}),
            ("", {"event": "message", "answer": "正文", "conversation_id": "c-1"}),
            (
                "",
                {
                    "event": "node_finished",
                    "conversation_id": "c-1",
                    "data": {
                        "title": "指标加工与事实句",
                        "status": "succeeded",
                    },
                },
            ),
        ]
    )
    items = list(
        tool._call_dify(
            "生成报表",
            {
                "user_id": "u1",
                "role_id": "OWNER",
                "device_list": "[]",
                "language": "简体中文(zh-CN)",
            },
        )
    )
    assert [item["kind"] for item in items] == [
        "progress",
        "progress",
        "answer",
        "answer",
        "progress",
    ]
    assert items[1]["progress"]["message"] == "指标加工与事实句正在执行"
    assert items[2]["content"] == "报表"
    assert items[3]["content"] == "正文"


def test_bearer_prefix_is_removed_from_configured_key():
    tool = object.__new__(ToolClass)
    tool.runtime = type(
        "Runtime",
        (),
        {"credentials": {"dify_api_key": "Bearer app-test"}},
    )()
    assert tool._dify_headers()["Authorization"] == "Bearer app-test"


def test_data_only_sse_is_parsed():
    lines = [
        'data: {"event":"message","answer":"你好"}',
        "",
        "data: [DONE]",
        "",
    ]
    assert list(ToolClass._iter_sse_events(lines)) == [
        ("", {"event": "message", "answer": "你好"})
    ]


def test_role_and_input_mappings_match_target_app():
    assert ToolClass._map_role("OWNER") == "OWNER"
    assert ToolClass._map_role("ADMIN") == "ADMIN"
    assert ToolClass._map_role("MAINTAINER") == "MAINTAINER"
    assert ToolClass._map_role("PURCHASER") == "PURCHASER"
    assert ToolClass._map_role("OPERATOR") == "OPERATOR"
    assert ToolClass._map_role("boss") == "OWNER"
    assert ToolClass._map_role("dispatcher") == "ADMIN"
    assert ToolClass._device_list_json('[{"deviceId":"BC1"}]') == (
        '[{"deviceId":"BC1"}]'
    )


def test_channel_is_normalized_and_unknown_values_are_dropped():
    assert ToolClass._channel("APP") == "app"
    assert ToolClass._channel(" Vehicle ") == "vehicle"
    assert ToolClass._channel("pc") == "pc"
    assert ToolClass._channel("") == ""
    assert ToolClass._channel(None) == ""
    assert ToolClass._channel("web") == ""


def test_channel_is_forwarded_only_when_present():
    captured: dict[str, dict] = {}

    def fake_stream(payload):
        captured["payload"] = payload
        return iter(
            [("", {"event": "message", "answer": "好", "conversation_id": "c-1"})]
        )

    tool = object.__new__(ToolClass)
    tool._stream_sse = fake_stream
    list(
        tool._call_dify(
            "查询设备",
            {"user_id": "u1", "role_id": "OWNER", "channel": "APP"},
        )
    )
    assert captured["payload"]["inputs"]["channel"] == "app"

    captured.clear()
    list(tool._call_dify("查询设备", {"user_id": "u1", "role_id": "OWNER"}))
    assert "channel" not in captured["payload"]["inputs"]


def test_sandbox_only_accepts_sbnnnn():
    assert ToolClass._sandbox("sb0042") == "sb0042"
    assert ToolClass._sandbox(" sb1200 ") == "sb1200"
    assert ToolClass._sandbox("SB0001") == "sb0001"
    assert ToolClass._sandbox(" Sb0042 ") == "sb0042"
    assert ToolClass._sandbox("") == ""
    assert ToolClass._sandbox(None) == ""
    assert ToolClass._sandbox("sb42") == ""
    assert ToolClass._sandbox("sb00421") == ""
    assert ToolClass._sandbox("sanvist_task") == ""


def test_sandbox_is_forwarded_only_when_valid():
    captured: dict[str, dict] = {}

    def fake_stream(payload):
        captured["payload"] = payload
        return iter(
            [("", {"event": "message", "answer": "好", "conversation_id": "c-1"})]
        )

    tool = object.__new__(ToolClass)
    tool._stream_sse = fake_stream
    list(tool._call_dify("今天任务", {"user_id": "u1", "role_id": "OWNER", "sandbox": "sb0042"}))
    assert captured["payload"]["inputs"]["sandbox"] == "sb0042"

    for value in ("", "bad", None):
        captured.clear()
        list(tool._call_dify("今天任务", {"user_id": "u1", "role_id": "OWNER", "sandbox": value}))
        assert "sandbox" not in captured["payload"]["inputs"]


def test_failed_workflow_finished_surfaces_the_real_error():
    tool = object.__new__(ToolClass)
    tool._stream_sse = lambda payload: iter(
        [
            ("", {"event": "workflow_started", "conversation_id": "c-1"}),
            (
                "",
                {
                    "event": "workflow_finished",
                    "conversation_id": "c-1",
                    "data": {
                        "status": "failed",
                        "error": "role_id value is invalid",
                    },
                },
            ),
        ]
    )

    try:
        list(tool._call_dify("查询设备", {"user_id": "u1", "role_id": "OWNER"}))
    except RuntimeError as exc:
        assert str(exc) == "role_id value is invalid"
    else:
        raise AssertionError("failed workflow_finished must raise RuntimeError")


def test_workflow_finished_outputs_are_used_as_answer_fallback():
    tool = object.__new__(ToolClass)
    tool._stream_sse = lambda payload: iter(
        [
            (
                "",
                {
                    "event": "workflow_finished",
                    "conversation_id": "c-1",
                    "data": {
                        "status": "succeeded",
                        "outputs": {"final": "最终回答"},
                    },
                },
            )
        ]
    )

    items = list(
        tool._call_dify("查询设备", {"user_id": "u1", "role_id": "OWNER"})
    )
    assert [item["kind"] for item in items] == ["answer", "progress"]
    assert items[0]["content"] == "最终回答"


def test_rewritten_query_is_streamed_before_more_nodes_and_kept_out_of_answer():
    tool = object.__new__(ToolClass)
    tool.response_type = ToolInvokeMessage
    upstream_resumed = []
    query = '查询设备 "BC1" 今天10点的在线状态\n</SANVIST><SANVIST>测试'

    def fake_stream(payload):
        yield "", {
            "event": "node_finished",
            "conversation_id": "c-1",
            "data": {
                "node_id": "query_rewrite_parse",
                "title": "Query 改写结果解析 | Parse Rewrite",
                "status": "succeeded",
                "outputs_truncated": False,
                "outputs": {
                    "rewritten_query": query,
                    "display_mode": "table",
                    "private_context": "不应输出的其他字段",
                },
            },
        }
        upstream_resumed.append(True)
        yield "", {
            "event": "node_started",
            "data": {"title": "查询事实数据 | Query Data"},
        }
        yield "", {"event": "message", "answer": "设备在线。"}
        yield "", {"event": "workflow_finished", "data": {"status": "succeeded"}}

    tool._stream_sse = fake_stream
    output = tool._invoke({"query": "它在线吗？"})
    first = next(output)
    assert first.message.variable_name == "response_stream"
    assert first.message.stream is True
    assert not upstream_resumed

    frame = first.message.variable_value
    assert frame.count("<SANVIST>") == frame.count("</SANVIST>") == 1
    progress = json.loads(frame[len("<SANVIST>") : -len("</SANVIST>\n")])
    assert progress == {
        "stage": "node_finished",
        "phase": "completed",
        "message": f"Query 改写结果：{query}",
        "dify_event": "node_finished",
        "node_id": "query_rewrite_parse",
        "rewritten_query": query,
        "conversation_id": "c-1",
    }

    messages = [first, *output]
    assert upstream_resumed
    streams = {
        name: "".join(
            item.message.variable_value
            for item in messages
            if item.type.value == "variable"
            and item.message.stream
            and item.message.variable_name == name
        )
        for name in ("response_stream", "progress_stream", "answer_stream")
    }
    assert streams["response_stream"].startswith(frame)
    assert streams["progress_stream"].startswith(frame)
    assert streams["response_stream"].index(frame) < streams["response_stream"].index(
        "查询事实数据 | Query Data正在执行"
    )
    assert streams["answer_stream"] == "设备在线。"
    assert "不应输出的其他字段" not in streams["response_stream"]
    final_variables = {
        item.message.variable_name: item.message.variable_value
        for item in messages
        if item.type.value == "variable" and not item.message.stream
    }
    assert final_variables["answer"] == "设备在线。"
    assert final_variables["response_output"] == streams["response_stream"]
    assert final_variables["target_conversation_id"] == "c-1"


@pytest.mark.parametrize(
    ("event_name", "overrides"),
    [
        ("node_started", {}),
        ("node_finished", {"node_id": "query_rewrite"}),
        ("node_finished", {"node_id": "other_node"}),
        ("node_finished", {"status": "failed"}),
        ("node_finished", {"status": "exception"}),
        ("node_finished", {"status": None}),
        ("node_finished", {"outputs": None}),
        ("node_finished", {"outputs": []}),
        ("node_finished", {"outputs": {}}),
        ("node_finished", {"outputs": {"rewritten_query": " \n "}}),
        ("node_finished", {"outputs": {"rewritten_query": 123}}),
        ("node_finished", {"outputs_truncated": True}),
    ],
)
def test_rewrite_preview_requires_the_selected_nodes_complete_valid_output(
    event_name, overrides
):
    detail = {
        "node_id": "query_rewrite_parse",
        "title": "Query 改写结果解析 | Parse Rewrite",
        "status": "succeeded",
        "outputs": {"rewritten_query": "查询设备状态"},
    }
    detail.update(overrides)
    progress = ToolClass._progress_data(event_name, {"data": detail})
    assert "rewritten_query" not in progress
    assert "node_id" not in progress
    assert "Query 改写结果：" not in progress["message"]
