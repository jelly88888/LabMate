# 原生函数调用协议

`providers/openai.py` 通过 HTTP 向配置的 API 根地址下的 `/chat/completions` 发送消息。请求包含 `model`、`temperature`、`messages`、`tools`、`tool_choice="auto"`。模型选择动作，工具在本地运行。服务需支持 Chat Completions 形式的原生工具调用和本项目使用的 JSON Schema。

下面是精简的协议示意，编号仅用于说明格式。

```json
{
  "role": "assistant",
  "content": null,
  "tool_calls": [
    {"id":"a","type":"function","function":{"name":"list_files","arguments":"{}"}},
    {"id":"b","type":"function","function":{"name":"calculate_fft_spacing","arguments":"{\"sample_rate_hz\":500,\"fft_points\":20822}"}}
  ]
}
```

Runtime 先追加一条含完整调用列表的 assistant 消息，再按顺序追加两条 role 为 tool 的消息。第一条的 tool_call_id 为 a，第二条为 b。消息的 content 是序列化后的 ToolResult。回传时保持一一对应，即使某个工具被拒绝也要带上该调用编号。下一轮模型可同时看到两个结果。相同轮次中重复编号会使整个模型输出无效。

## 工具契约

| 工具 | 关键参数 | 成功返回 |
|---|---|---|
| list_files | 空对象 | 文件编号、相对名、作用域、类型与大小 |
| read_text | file_id、offset、limit | 带行号的文本证据 |
| read_document | 同上 | 页、段落、表格行或幻灯片形状 |
| read_source_code | 同上 | 代码行证据，完全静态 |
| search_materials | keyword、scope、offset、limit | 命中片段、未能读取的文件编号 |
| calculate_fft_spacing | sample_rate_hz、fft_points | 计算实参与 spacing_hz |
| ask_user | question | 问题及等待状态 |
| submit_review | verdict、requirements、findings、missing_materials | 核查结果是否被接收及判定 |

注册表通过 `parameters.model_json_schema()` 生成协议定义，运行时对同一个模型调用 `model_validate`。严格模式拒绝额外字段、字符串整数和布尔点数。JSON 重复键、非有限数和异常深度也会被拒绝。

## 结束操作

ask_user 和 submit_review 只能独占一轮。若模型一次提交读文件和报告，读取可正常完成，报告会收到 `terminal_requires_separate_turn`。这保证报告是在看过上一轮返回内容之后提交的。

报告允许的判定为 consistent、inconsistent、insufficient、conflict。要求和每条发现都必须有至少一条实际读到的证据。结论分类见 [上下文管理](context_management.md)。信息不足和冲突必须列出待补内容。未通过校验不会生成完成报告。

## 新增工具

以只读统计为例，注册定义放在组装工具的代码中即可。

```python
from labmate.registry import Context, Tool
from labmate.tools import Empty, default_registry

def count_files(ctx: Context, _: Empty) -> dict:
    return {"count": len(ctx.state.available_files)}

registry = default_registry()
registry.register(Tool("count_files", "统计本次授权文件数", Empty, count_files))
# 用 Runtime(..., registry=registry) 注入。
```

需要参数时从 `models.Schema` 派生类型并定义字段上下限。处理函数只能使用允许的资源，返回可序列化字典。预期业务错误用 ToolError 传递可公开的短错误码。增加成功、拒绝、异常及回传测试。示例已有对应测试 `tests/unit/test_boundaries.py`。
