# 单实验 MCP 服务

服务与客户端使用官方 [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) 的 stdio 传输。每个服务进程绑定一个课程、一个实验和一个独立的证据集合，退出后清空内存状态。工具只开放结构化参数，不能通过 MCP 改变目录、执行源代码或启动任意程序。

## 运行

从仓库根目录执行以下命令。第一个命令启动等待客户端消息的服务，第二个命令会另外启动一个服务子进程并完成整套验证。只想验证时直接执行第二个命令。

```powershell
uv run --frozen python -m labmate.mcp_server --course dsp --job 01
uv run --frozen python scripts/mcp_client.py
```

客户端配置示例使用项目根目录作为工作目录。

```json
{
  "mcpServers": {
    "labmate-demo": {
      "command": "uv",
      "args": ["run", "--frozen", "python", "-m", "labmate.mcp_server", "--course", "dsp", "--job", "01"]
    }
  }
}
```

默认只允许 examples/v2 中的模拟课程。显式加 `--allow-local-materials` 才能挂载 courses 中该课程知识、历史、模板、个人规则及指定实验。启动前核对客户端是否将结果发往远程服务。只能在已授权的本地客户端使用真实材料，客户端转发材料需另行确认。未授权时保持默认演示配置。可传 `--goal` 指定本次需求，例如仅完成习题 1。

## 工具契约

- list_courses 只报告本进程授权的课程。list_materials 列出范围内的文档编号。search_knowledge、read_evidence 和 inspect_source_code 都会登记真正读取的证据。
- check_requirements 与 check_conflicts 会改变该进程状态。calculate_fft_spacing 需要采样率、点数和对应证据列表。
- generate_report 生成内存草稿，validate_citations 校验引用。Word 导出需要在工作台执行，服务没有写入报告文件的接口。
- 工具发现从参数模型生成 JSON Schema。inspect_source_code 与 generate_report 分别映射到 Registry 的 inspect_code 和 generate_draft。SDK 负责握手和传输，Registry 负责参数及权限判断。每次返回 call_id、ok、data、error，拒绝时 isError 为真。
- 进程内串行处理状态变更。每次调用将时间、调用编号、状态、错误类别、耗时记录于 runs/mcp 下的独立 JSONL 文件。日志不保存参数原文、材料或模型密钥。

## 已验证

官方客户端通过真实子进程发现 10 个工具。非法路径参数与未授权编号均被拒绝。读取 DSP 教学材料后，服务计算得到 0.024013063106329842 Hz，生成草稿并返回有效引用列表。该测试覆盖本机协议互通，不评价外部客户端或付费模型的决策能力。
