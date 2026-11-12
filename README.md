# Sanvist Dify Stream 0.3.9

独立调用目标 Dify 对话应用，不复用 Sanvist Python 业务事件协议。

插件包含两个输入契约不同、但共用标准 Dify Service API 协议的工具：

- “调用 Dify 运营助手”：调用标准 Dify `/v1/chat-messages`。
- “调用 Dify 作业指导”：调用标准 Dify `/v1/chat-messages`。

## 合并版本（0.3.9）

合并两份 0.3.8 的改动：运营助手提前展示 Query 改写结果，以及作业指导助手的
可选 `channel` 入参透传。保留原有工具名称、授权字段、入参绑定和流输出契约。
作业指导助手若需传渠道，在原工具节点上绑定新增的 `channel` 即可；留空时保持原有请求。

## 展会多人沙箱（0.3.6 起）

`sanvist_dify_ask` 多一个可选配置参数 `sandbox`：值为 `sbNNNN` 时写进目标应用的 `inputs.sandbox`，为空或格式不对时不传，请求与 0.3.5 完全一致。0.3.7 起不区分大小写，统一转小写后再校验和透传（`SB0001` → `sb0001`）。总入口把网关注入的 `sandbox` 绑到 TASK 节点，任务协同助手据此连对应沙箱库。方案见工作区 `docs/20-任务协同/任务协同-展会多人沙箱.md`。

## 输出协议

工作流和节点进度通过 `response_stream` 输出为扁平 SANVIST 帧：

```text
<SANVIST>{"stage":"node_started","phase":"started","message":"查询事实数据正在执行","dify_event":"node_started","conversation_id":"..."}</SANVIST>
```

不存在外层 `{"event":"status","data":...}`。运营助手的回答正文、报表和 ECharts
按原始增量写入同一个 `response_stream`，不转换成 Python 事件。

### 运营助手提前展示 Query 改写结果（0.3.8 起）

运营助手工具收到 `query_rewrite_parse`（“Query 改写结果解析”）节点的
`node_finished` 事件时，若节点成功且 `outputs.rewritten_query` 是非空字符串，
会立即把校验后的 Query 加入该节点的进度帧，无需等待工作流完成：

```text
<SANVIST>{"stage":"node_finished","phase":"completed","message":"Query 改写结果：查询指定设备今天10点的在线状态","dify_event":"node_finished","node_id":"query_rewrite_parse","rewritten_query":"查询指定设备今天10点的在线状态","conversation_id":"..."}</SANVIST>
```

该帧进入现有的 `response_stream`、`progress_stream` 以及最终 `response_output`。
前端若已展示 SANVIST 的 `message`，即可看到改写结果；也可读取新增的
`rewritten_query` 字段单独展示。主工作流回复节点仍绑定 `response_stream`。
`answer_stream` 和最终 `answer` 继续只包含最终回答。

这里只展示解析节点产出的 Query，不展示 `query_rewrite` 模型节点的原始 JSON。
未执行到该节点、节点未成功、输出缺失/为空/被截断时，保留原有进度信息。
匹配依赖节点 ID `query_rewrite_parse`；若目标工作流重建了该节点，需要同步更新插件。
这项 Query 展示只作用于运营助手工具。

作业指导工具从目标应用收到整段回答时，会把卡片以外的普通正文拆成约 48 字的
流块、逐块发送到 `response_stream` 和 `answer_stream`，并作短暂间隔，避免前端
一次性显示整段文字。`<COMPONENT>...</COMPONENT>` 卡片保持完整，不拆分 JSON；
最终的 `answer`、`response_output` 和会话 ID 输出仍保持原有契约。若目标工作流
本身直到末尾的校验/回复节点才产出正文，插件无法让正文早于该节点开始出现，
但收到正文后会渐进展示。运营助手工具不受这项改动影响。

## Provider 配置

- `dify_base_url`：`https://dify-sanvist.etripon.com`
- `dify_api_key`：目标 Dify 应用自己的 Service API Key。可填写 `app-...`；如果误带
  `Bearer ` 前缀，插件会自动去除，避免重复生成 `Bearer Bearer ...`。

插件只保留这一组授权字段。请在 Dify 中为同一个插件分别创建“运营助手”和
“作业指导助手”两套授权，每套填写目标应用的 URL 和 Service API Key。两个应用在
同一 Dify 实例时 URL 可以相同，API Key 用于区分目标应用。节点需要选择对应授权。

## 主工作流绑定

将 Dify 分支原来的工具节点替换为本插件的“调用 Dify 运营助手”：

- 绑定 `sys.query`、`user_id`、`role_id`、`device_list`、`reference_time`、`language`。
- 0.3.2 起新增可选入参 `channel`（`vehicle` / `app` / `pc`）：绑定后原样转发给目标
  应用的 `channel` 输入；留空或非法值时不发送该字段，目标应用未声明 `channel` 也
  不受影响。
- 首轮 `conversation_id` 留空；后续绑定上一轮的 `target_conversation_id`。
- 回复节点选择 `response_stream`，即可同时收到扁平 SANVIST 进度和原始 Dify 回答。
- 仅需纯回答时选择 `answer_stream`。

作业指导分支使用“调用 Dify 作业指导”节点，绑定 `sys.query`、`user_id`、
`device_model`、`operator_role`、`inspection_image` 和该目标应用自己的
`conversation_id`。从 0.3.8 起，可以在“设置 → 来源渠道”绑定开始节点的 `channel`。
插件去除首尾空白、转为小写，再将 `vehicle`、`app` 或 `pc` 转发到目标应用的
`inputs.channel`。留空或值不在此范围内时省略该字段。目标应用需要声明同名可选输入。

`operator_role` 是与 `user_id`、`device_model` 相同的字符串配置项，
应直接绑定开始节点的 `operator_role`；插件不再提供中文下拉选项，并将
`novice_operator` 或 `skilled_operator` 英文值原样透传。其中 `inspection_image` 绑定开始节点的单文件图片变量；插件会把
Dify 文件对象转换成目标作业指导应用自定义输入所需的 `remote_url` 文件描述，不会
跨应用复用 `upload_file_id`。在 DSL 中应使用文件变量直接引用
`["100", "inspection_image"]`，不要把文件转换成 `{{#100.inspection_image#}}`
字符串。首轮会话 ID 留空，下一轮传回该工具输出的
`target_conversation_id`；回复节点选择 `response_stream`。
