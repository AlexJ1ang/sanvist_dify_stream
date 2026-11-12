import json
import re
from collections.abc import Generator, Iterable, Iterator
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

import httpx
from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage


class SanvistDifyAskTool(Tool):
    def _invoke(
        self,
        tool_parameters: dict[str, Any],
    ) -> Generator[ToolInvokeMessage, None, None]:
        query = str(tool_parameters.get("query") or "").strip()
        if not query:
            raise ValueError("用户问题不能为空")

        answer_parts: list[str] = []
        response_parts: list[str] = []
        target_conversation_id = str(
            tool_parameters.get("conversation_id") or ""
        ).strip()

        try:
            for item in self._call_dify(query, tool_parameters):
                kind = str(item.get("kind") or "")
                conversation_id = str(item.get("conversation_id") or "").strip()
                if conversation_id:
                    target_conversation_id = conversation_id

                if kind == "answer":
                    content = str(item.get("content") or "")
                    if not content:
                        continue
                    answer_parts.append(content)
                    response_parts.append(content)
                    yield self.create_stream_variable_message(
                        "response_stream", content
                    )
                    yield self.create_stream_variable_message(
                        "answer_stream", content
                    )
                elif kind == "progress":
                    progress = item.get("progress")
                    if not isinstance(progress, dict):
                        continue
                    frame = self._frame_progress(progress)
                    response_parts.append(frame)
                    yield self.create_stream_variable_message(
                        "response_stream", frame
                    )
                    yield self.create_stream_variable_message(
                        "progress_stream", frame
                    )
        except Exception as exc:
            message = str(exc).strip() or type(exc).__name__
            progress = {
                "stage": "error",
                "phase": "failed",
                "message": message,
                "dify_event": "error",
            }
            if target_conversation_id:
                progress["conversation_id"] = target_conversation_id
            frame = self._frame_progress(progress)
            response_parts.append(frame)
            yield self.create_stream_variable_message("response_stream", frame)
            yield self.create_stream_variable_message("progress_stream", frame)
            fallback = f"Dify 运营助手调用失败：{message}"
            answer_parts.append(fallback)
            response_parts.append(fallback)
            yield self.create_stream_variable_message("response_stream", fallback)
            yield self.create_stream_variable_message("answer_stream", fallback)

        answer = "".join(answer_parts).strip()
        response_output = "".join(response_parts)
        if not answer:
            raise RuntimeError("目标 Dify 应用没有返回有效回答")

        yield self.create_variable_message("response_output", response_output)
        yield self.create_variable_message("answer", answer)
        yield self.create_variable_message(
            "target_conversation_id", target_conversation_id
        )
        yield self.create_text_message(answer)

    def _call_dify(
        self,
        query: str,
        parameters: dict[str, Any],
    ) -> Iterator[dict[str, Any]]:
        user_id = str(parameters.get("user_id") or "anonymous").strip()[:64]
        conversation_id = str(parameters.get("conversation_id") or "").strip()
        payload = {
            "inputs": {
                "user_id": user_id,
                "role_id": self._map_role(parameters.get("role_id")),
                "reference_time": self._reference_time(
                    parameters.get("reference_time")
                ),
                "device_list": self._device_list_json(
                    parameters.get("device_list")
                ),
                "language": str(
                    parameters.get("language") or "简体中文"
                )[:32],
            },
            "query": query,
            "response_mode": "streaming",
            "conversation_id": conversation_id,
            "user": user_id,
            "files": [],
        }
        channel = self._channel(parameters.get("channel"))
        if channel:
            payload["inputs"]["channel"] = channel
        sandbox = self._sandbox(parameters.get("sandbox"))
        if sandbox:
            payload["inputs"]["sandbox"] = sandbox

        final_conversation_id = conversation_id
        emitted_answer = False
        for event_name, data in self._stream_sse(payload):
            effective_event = str(
                data.get("event") or event_name or "message"
            ).lower()
            returned_id = str(data.get("conversation_id") or "").strip()
            if returned_id:
                final_conversation_id = returned_id

            if effective_event in {"message", "agent_message"}:
                content = self._first_text(data, ("answer", "content", "text"))
                if content:
                    emitted_answer = True
                    yield {
                        "kind": "answer",
                        "content": content,
                        "conversation_id": final_conversation_id,
                    }
                continue

            if effective_event in {"error", "workflow_failed"}:
                message = self._first_text(
                    data, ("message", "error", "detail", "answer")
                ) or "目标 Dify 应用返回错误"
                raise RuntimeError(message)

            if effective_event == "workflow_finished":
                detail = data.get("data")
                detail = detail if isinstance(detail, dict) else data
                status = str(detail.get("status") or "succeeded").lower()
                if status in {"failed", "error", "stopped"}:
                    message = self._first_text(
                        detail, ("error", "message", "detail")
                    ) or "目标 Dify 工作流执行失败"
                    raise RuntimeError(message)

                if not emitted_answer:
                    content = self._workflow_output_text(data)
                    if content:
                        emitted_answer = True
                        yield {
                            "kind": "answer",
                            "content": content,
                            "conversation_id": final_conversation_id,
                        }

            if effective_event in {
                "workflow_started",
                "workflow_finished",
                "node_started",
                "node_finished",
                "agent_thought",
            }:
                progress = self._progress_data(effective_event, data)
                if final_conversation_id:
                    progress["conversation_id"] = final_conversation_id
                yield {
                    "kind": "progress",
                    "progress": progress,
                    "conversation_id": final_conversation_id,
                }

        if not emitted_answer:
            raise RuntimeError("目标 Dify 应用没有返回 message/answer")

    def _stream_sse(
        self,
        payload: dict[str, Any],
    ) -> Iterator[tuple[str, dict[str, Any]]]:
        with httpx.Client(
            timeout=httpx.Timeout(connect=10, read=180, write=10, pool=10),
            follow_redirects=True,
        ) as client:
            with client.stream(
                "POST",
                self._dify_url(),
                headers=self._dify_headers(),
                json=payload,
            ) as response:
                if response.status_code >= 400:
                    response.read()
                    raise RuntimeError(self._http_error(response))
                yield from self._iter_sse_events(response.iter_lines())

    def _dify_url(self) -> str:
        base_url = str(
            self.runtime.credentials.get("dify_base_url") or ""
        ).strip()
        parsed = urlparse(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Dify Service API 地址配置无效")
        base_url = base_url.rstrip("/")
        if base_url.endswith("/v1"):
            return f"{base_url}/chat-messages"
        return f"{base_url}/v1/chat-messages"

    def _dify_headers(self) -> dict[str, str]:
        token = str(
            self.runtime.credentials.get("dify_api_key") or ""
        ).strip()
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        if not token:
            raise ValueError("目标 Dify 应用 API Key 尚未配置")
        return {
            "Accept": "text/event-stream",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        }

    @staticmethod
    def _progress_data(
        event_name: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        nested = payload.get("data")
        detail = nested if isinstance(nested, dict) else payload
        title = str(detail.get("title") or "").strip()
        succeeded = str(detail.get("status") or "succeeded").lower() not in {
            "failed",
            "error",
            "stopped",
        }

        if event_name == "node_started":
            phase = "started"
            message = f"{title}正在执行" if title else "目标 Dify 节点正在执行"
        elif event_name == "node_finished":
            if succeeded:
                phase = "completed"
                message = f"{title}执行完成" if title else "目标 Dify 节点执行完成"
            else:
                phase = "failed"
                message = f"{title}执行失败" if title else "目标 Dify 节点执行失败"
        else:
            phase = "started" if event_name.endswith("started") else "completed"
            message = {
                "workflow_started": "目标 Dify 工作流已开始",
                "workflow_finished": "目标 Dify 工作流已完成",
                "agent_thought": "目标 Dify 应用正在分析",
            }.get(event_name, "目标 Dify 应用正在处理")

        progress = {
            "stage": event_name,
            "phase": phase,
            "message": message,
            "dify_event": event_name,
        }
        # Display the validated query used downstream, not the LLM's raw JSON.
        if (
            event_name == "node_finished"
            and detail.get("node_id") == "query_rewrite_parse"
            and str(detail.get("status") or "").lower() == "succeeded"
            and not detail.get("outputs_truncated")
        ):
            outputs = detail.get("outputs")
            rewritten_query = (
                outputs.get("rewritten_query") if isinstance(outputs, dict) else None
            )
            if isinstance(rewritten_query, str) and rewritten_query.strip():
                rewritten_query = rewritten_query.strip()
                progress["node_id"] = "query_rewrite_parse"
                progress["rewritten_query"] = rewritten_query
                progress["message"] = f"Query 改写结果：{rewritten_query}"
        return progress

    @staticmethod
    def _frame_progress(progress: dict[str, Any]) -> str:
        payload = json.dumps(
            progress,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        # Query text may contain protocol tags; keep them inside the JSON string.
        payload = payload.replace("<", "\\u003c").replace(">", "\\u003e")
        return f"<SANVIST>{payload}</SANVIST>\n"

    @staticmethod
    def _iter_sse_events(
        lines: Iterable[str],
    ) -> Iterator[tuple[str, dict[str, Any]]]:
        event_name = ""
        data_lines: list[str] = []

        def flush() -> tuple[str, dict[str, Any]] | None:
            nonlocal event_name, data_lines
            raw_data = "\n".join(data_lines).strip()
            current_event = event_name
            event_name = ""
            data_lines = []
            if not raw_data or raw_data == "[DONE]":
                return None
            try:
                decoded = json.loads(raw_data)
            except json.JSONDecodeError:
                decoded = {"content": raw_data}
            if not isinstance(decoded, dict):
                decoded = {"content": decoded}
            return current_event, decoded

        for raw_line in lines:
            line = str(raw_line or "").rstrip("\r\n")
            if line == "":
                item = flush()
                if item is not None:
                    yield item
                continue
            if line.startswith(":"):
                continue
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip())

        item = flush()
        if item is not None:
            yield item

    @staticmethod
    def _sandbox(value: Any) -> str:
        # 展会多人沙箱编号，由网关按登录用户分配；只放行 sbNNNN（不区分大小写，统一转小写），其他值一律不传（子应用即连主库）
        sandbox = str(value or "").strip().lower()
        return sandbox if re.fullmatch(r"sb\d{4}", sandbox) else ""

    @staticmethod
    def _channel(value: Any) -> str:
        channel = str(value or "").strip().lower()
        return channel if channel in {"vehicle", "app", "pc"} else ""

    @staticmethod
    def _map_role(value: Any) -> str:
        role = str(value or "OWNER").strip().upper()
        return {
            "BOSS": "OWNER",
            "DISPATCHER": "ADMIN",
            "OPERATOR": "OPERATOR",
            "OWNER": "OWNER",
            "ADMIN": "ADMIN",
            "MAINTAINER": "MAINTAINER",
            "PURCHASER": "PURCHASER",
        }.get(role, "ADMIN")

    @staticmethod
    def _reference_time(value: Any) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        try:
            return datetime.fromisoformat(text).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            return text[:32]

    @staticmethod
    def _device_list_json(value: Any) -> str:
        if isinstance(value, str):
            try:
                value = json.loads(value or "[]")
            except json.JSONDecodeError:
                value = []
        if not isinstance(value, list):
            value = []
        devices = [item for item in value if isinstance(item, dict)]
        return json.dumps(devices, ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _first_text(payload: Any, keys: tuple[str, ...]) -> str:
        if not isinstance(payload, dict):
            return ""
        for key in keys:
            value = payload.get(key)
            if value in (None, ""):
                continue
            if isinstance(value, str):
                return value
            return json.dumps(value, ensure_ascii=False)
        return ""

    @classmethod
    def _workflow_output_text(cls, payload: Any) -> str:
        if not isinstance(payload, dict):
            return ""
        detail = payload.get("data")
        detail = detail if isinstance(detail, dict) else payload
        outputs = detail.get("outputs")
        for candidate in (outputs, detail):
            text = cls._first_text(
                candidate,
                ("answer", "final", "text", "content", "output", "response"),
            )
            if text:
                return text
        if isinstance(outputs, dict):
            strings = [
                value.strip()
                for value in outputs.values()
                if isinstance(value, str) and value.strip()
            ]
            if len(strings) == 1:
                return strings[0]
        return ""

    @staticmethod
    def _http_error(response: httpx.Response) -> str:
        detail = ""
        try:
            payload = response.json()
            if isinstance(payload, dict):
                value = (
                    payload.get("detail")
                    or payload.get("message")
                    or payload.get("error")
                    or payload
                )
                detail = value if isinstance(value, str) else json.dumps(
                    value, ensure_ascii=False
                )
        except ValueError:
            detail = response.text.strip()
        suffix = f"：{detail}" if detail else ""
        return f"HTTP {response.status_code}{suffix}"
