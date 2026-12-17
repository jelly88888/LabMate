# 本地工作台 API

服务通常在 http://127.0.0.1:8000。启动后访问 [/openapi.json](http://127.0.0.1:8000/openapi.json) 获取 FastAPI 自动生成的路径、参数和请求模型。下文路径均以 /api 开头。未启用依赖外部脚本的交互文档。

同源请求只接受本机主机名。POST、PATCH、DELETE 均带请求头 `X-LabMate: workspace`。JSON 用 UTF-8。常规错误返回 `{"error":"说明"}`，403 表示来源或授权不合规，404 表示范围中无记录，409 表示状态冲突，413、415、422 分别表示大小、类型或参数问题。成功返回资源对象、列表或动作结果。SSE 和图片有独立媒体类型。

| 方法及路径 | 说明 |
| --- | --- |
| GET /health，/version | app 和 version |
| GET，POST /courses | 课程集合。创建需要 course_id 和 name，支持 language、sections、rules |
| GET，PATCH /courses/{cid} | 查看或更改规则、章节、default_template、archived |
| GET，POST /tasks | 工作台历史或新建任务，返回 id |
| GET，PATCH /tasks/{uid} | 详情含 summary、trace、messages。修改体为 archived 布尔值 |
| POST /tasks/{uid}/run，/resume | 共用调度器，支持 answer、online、vision、embeddings、authorization |
| POST /tasks/{uid}/cancel | 请求停止，随后等待 settled 或查询任务终态 |
| GET /tasks/{uid}/events | text/event-stream。after 和 Last-Event-ID 均为已接收的事件序号，取较大者 |
| GET /tasks/{uid}/report | markdown、evidence、requirements、conflicts、manifest、done、versions。省略 revision 读当前版，旧版本号从 0 开始 |
| GET /tasks/{uid}/evidence，/requirements，/conflicts，/trace | 各路径均接在同一任务编号之后，返回当前保存的独立视图 |
| GET /cli-tasks，POST /cli-tasks/{uid}/attach | 列出或接入尚未登记的本机 V0.2 命令行任务 |
| POST /materials/upload | multipart/form-data，字段 file、category、course_id、可选 job。每次一个文件，最多 64 MiB |
| GET /materials，/knowledge/documents | 查询 course_id、可选 job 和 demo。未指定 job 时只挂载共享范围 |
| GET /materials/{docid}，/materials/{docid}/image | 同一范围内按 document_id 读解析结果或 JPEG。image 接受 asset 和 version 哈希 |
| PATCH，DELETE /materials/{uid} | 使用上传记录 id，即列表里的 upload。PATCH 提交 category 及可选 course_id、job。DELETE 停用副本 |
| POST /knowledge/index | course_id、可选 job、demo、rebuild。结果含 changed、cached、parts |
| GET /knowledge/chunks/{key} | key 是片段 evidence_id，查询需 course_id 和可选 job |
| POST /knowledge/search | course_id、query，支持 job、top_k、mode 和 authorization。返回 mode、ms、items 与 warning |
| GET，PATCH /settings | 查询过滤密钥。保存时提交整组配置，省略项恢复默认值。空密钥保留原值，clear_key 可停用 |
| POST /settings/test-connection | 需独立授权，仅请求配置服务的 /models |
| GET /evaluations，/evaluations/{id} | 历史摘要和样本明细，v1、v2 为仓库基线 |
| POST /evaluations/run | 同步运行隔离的 V0.2 规则场景，返回 id 和 summary。结果仅保存在本机 |

## 最小离线调用

先启动服务。在项目根目录的 PowerShell 中执行，使用仓库里的教学材料。

```powershell
$base = "http://127.0.0.1:8000/api"
$headers = @{"X-LabMate" = "workspace"}
$body = '{"course_id":"mcu","job":"01","demo":true,"request":"Check the LED experiment"}'
$task = Invoke-RestMethod "$base/tasks" -Method Post -Headers $headers -ContentType application/json -Body $body
$url = "$base/tasks/$($task.id)"
Invoke-RestMethod "$url/run" -Method Post -Headers $headers -ContentType application/json -Body '{}'
do {
    Start-Sleep -Milliseconds 300
    $state = Invoke-RestMethod $url
} while ($state.status -eq "running")
$state.status
(Invoke-RestMethod "$url/report").markdown
```

## 在线请求的边界

任务、向量检索和连接检查分别使用 POST /tasks/{uid}/authorization、/knowledge/authorization、/settings/authorization。前两项提交拟执行的同一组参数，最后一项提交空对象。生成预览阶段只访问本机。用户明确同意后，客户端才将一次性字段 authorization 附到原请求。180 秒后、变更设置或更改材料后需重新确认。调用方有责任提供真实的人机确认，票据不能防范已经控制了本机的恶意程序。

工作台对话调用 OpenAI-compatible 原生工具接口。向量模式可选 bm25、embedding、hybrid，融合成功时服务端返回 hybrid_rrf。离线评测从不调用在线接口。详细样例见 tests/api。
