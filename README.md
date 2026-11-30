# Sanvist Dify Stream 0.3.9

独立调用目标 Dify 对话应用，不复用 Sanvist Python 业务事件协议。

插件包含两个输入契约不同、但共用标准 Dify Service API 协议的工具：

- “调用 Dify 运营助手”：调用标准 Dify `/v1/chat-messages`。
- “调用 Dify 作业指导”：调用标准 Dify `/v1/chat-messages`。

## 展会多人沙箱（0.3.6 起）

`sanvist_dify_ask` 多一个可选配置参数 `sandbox`：值为 `sbNNNN` 时写进目标应用的 `inputs.sandbox`，为空或格式不对时不传，请求与 0.3.5 完全一致。0.3.7 起不区分大小写，统一转小写后再校验和透传（`SB0001` → `sb0001`）。总入口把网关注入的 `sandbox` 绑到 TASK 节点，任务协同助手据此连对应沙箱库。方案见工作区 `docs/20-任务协同/任务协同-展会多人沙箱.md`。

## 输出协议

工作流和节点进度通过 `response_stream` 输出为扁平 SANVIST 帧：

```text
<SANVIST>{"stage":"node_started","phase":"started","message":"查询事实数据正在执行","dify_event":"node_started","conversation_id":"..."}</SANVIST>
```

不存在外层 `{"event":"status","data":...}`。运营助手的回答正文、报表和 ECharts
按原始增量写入同一个 `response_stream`，不转换成 Python 事件。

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

从 0.3.9 起，作业指导节点可在“设置 → 回答语言”绑定总入口的 `language`。插件将
`zh`、`zh-CN`、`简体中文(zh-CN)` 等中文值转为 `zh`，将 `en`、`en-US`、
`English (en-US)` 等英文值转为 `en`，写入下游的 `inputs.language`。留空或值无法识别时，
由作业指导工作流使用其现有语言规则。

`operator_role` 是与 `user_id`、`device_model` 相同的字符串配置项，
应直接绑定开始节点的 `operator_role`；插件不再提供中文下拉选项，并将
`novice_operator` 或 `skilled_operator` 英文值原样透传。其中 `inspection_image` 绑定开始节点的单文件图片变量；插件会把
Dify 文件对象转换成目标作业指导应用自定义输入所需的 `remote_url` 文件描述，不会
跨应用复用 `upload_file_id`。在 DSL 中应使用文件变量直接引用
`["100", "inspection_image"]`，不要把文件转换成 `{{#100.inspection_image#}}`
字符串。首轮会话 ID 留空，下一轮传回该工具输出的
`target_conversation_id`；回复节点选择 `response_stream`。
