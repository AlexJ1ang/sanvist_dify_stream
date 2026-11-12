# sanvist_dify_stream 0.3.9 合并版

合并两份 0.3.8 的改动：

- 运营助手：`query_rewrite_parse` 成功完成后，立即通过现有 SANVIST `node_finished`
  帧展示 `outputs.rewritten_query`，消息为 `Query 改写结果：…`。
- 作业指导助手：增加可选 `channel` 输入；去除首尾空白并转为小写后，仅透传
  `vehicle`、`app`、`pc`，其他值省略。保留同事提交的实现和测试。

## 使用

在 Dify 插件管理中通过本地文件安装 `sanvist_dify_stream-0.3.9.difypkg`。
同一插件身份和原有工具名称保持不变，现有工作流无需重新插入工具节点。
主工作流回复节点继续绑定 `response_stream`；前端读取 SANVIST 的 `message` 即可显示改写结果。

作业指导助手如需按渠道调用，在原工具节点绑定新增的 `channel` 参数。
目标应用需要声明同名可选输入；不绑定时保持原有请求。

## 来源与验证

- 共同基线：`67e9c9fde64bf7ddc882631672d598647093b1b7`。
- 本地运营助手 Query 改写展示，与用户提供的 `sanvist_dify_stream-0.3.8-complete(1).zip`
  进行三方合并，无冲突；合并前文件已单独备份。
- 已核对同事包内的插件运行文件与其提供的源码一致。
- Python 3.12 下完整测试：`python -m pytest -q -p no:cacheprovider tests`，47 项通过。
- 安装包排除测试、缓存、Git 元数据和历史安装包；完整 ZIP 另附合并后源码及测试。
- 本次未安装、发布或运行线上应用；安装后需验证真实调用效果。

`SHA256SUMS.txt` 记录安装包校验值。
