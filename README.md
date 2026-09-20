# 表达练习教练

一个移动端优先的 Web/PWA 表达练习产品。用户设定真实场景后录音，卡顿时主动索取少量结构或关键词提示，结束后获得可追溯到原话的总结与建议。

当前处于阶段 2 的 AIHubMix 真实分析验收期：本地 Whisper 与 Qwen 模型已停用并删除，改为 AIHubMix 云端 API。默认由 `whisper-large-v3-turbo` 转写普通话，`gpt-5.4-mini` 生成严格结构化反馈；配置 Key 前不会发起调用或产生费用。

## 当前已实现

- 三个 P0 场景：自我介绍、工作汇报、主题演讲。
- 首次使用必须主动选择原音频保留策略，没有默认勾选。
- 浏览器麦克风检测与开始、暂停、继续、结束录音状态。
- 录音中主动请求提示；最多 3 个关键词和 1 个结构问题。
- IndexedDB 分片缓存，刷新或上传失败后可恢复尚未提交的录音。
- FastAPI + SQLite 持久化练习、提示事件、录音、分析任务与反馈。
- 音频大小、声明类型、真实文件头、安全文件名和设备归属校验。
- 持久化分析任务、统一错误结构、服务重启后的中断任务恢复。
- 可替换的分析 Provider 契约，以及结构化反馈和证据校验。
- 真实结果页展示总结、优点、改进动作、原话证据、维度和带时间戳转写。

## 尚未完成

- AIHubMix API Key 配置、真实全链路冒烟和成本上限确认。
- 产品经理设备上的真人麦克风验收，以及 5–10 条真实样例评分。
- 邮箱验证码登录和跨设备同步。
- 正式视觉系统、完整历史、重练对比和 PWA 安装。
- 云资源、公开部署与生产级认证。

## 环境

- Node.js 22+（当前验证：24.19.0）
- Python 3.12.x（当前使用 Codex 工作区 Python 3.12.14）
- Git

系统自带 Python 3.9 不满足项目要求，不要用它创建虚拟环境。

## 第一次启动

在项目根目录执行：

```bash
/Users/zzymima0000/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 -m venv .venv
.venv/bin/pip install -e 'backend[dev]'
cd backend
../.venv/bin/alembic upgrade head
cd ../frontend
npm install
```

当前无需下载本地模型。复制配置示例并在本地填入 AIHubMix Key：

```bash
cp .env.example .env
```

打开 `.env`，只在 `AIHUBMIX_API_KEY=` 后填入 Key。真实密钥不得写入代码、前端或提交到 Git。语音文件会发送到 AIHubMix 及其上游模型服务商；当前限制单个文件最大 25MB。

## 本地运行

打开两个终端。

终端 1：

```bash
cd "/Users/zzymima0000/Desktop/AI project/表达练习教练/backend"
../.venv/bin/alembic upgrade head
../.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

终端 2：

```bash
cd "/Users/zzymima0000/Desktop/AI project/表达练习教练/frontend"
npm run dev -- --hostname 127.0.0.1 --port 3000
```

浏览器打开 [http://127.0.0.1:3000](http://127.0.0.1:3000)。后端接口文档位于 [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)。

## 自动验证

后端：

```bash
cd backend
../.venv/bin/python -m compileall -q app
../.venv/bin/pytest
```

前端：

```bash
cd frontend
npm run typecheck
npm run lint
npm run build
```

## 产品经理照着验收

1. 打开本地页面，确认必须在“分析后删除”和“保留原音频”之间主动选择。
2. 选择场景并填写练习任务，点击“整理练习卡”。
3. 点击“检测麦克风”，浏览器询问时选择“允许”；说一句话，看到音量条变化。
4. 开始录音，尝试暂停、继续，并点击“卡住了，帮我接着说”。
5. 结束录音前确认，先回放，再提交。
6. 配置 AIHubMix Key 后提交，等待云端转写与反馈；完成后检查总结、证据和行动建议是否都来自这次录音。
7. 连续使用 5–10 条不同长度的普通话样例记录可用性评分，作为阶段 2 最终验收依据。

如果第 3 步没有弹出权限请求：点击地址栏左侧的权限图标，将麦克风改为“允许”，刷新后重试。

## 数据与隐私

- 运行数据位于 `data/`，不会提交到 Git。
- 未上传录音片段暂存在当前浏览器 IndexedDB。
- 用户提交分析后，录音、转写和反馈输入会离开本机并由 AIHubMix/上游供应商处理。
- 日志不得记录完整音频、全文转写或任何密钥。
- `X-Client-Id` 只是本机 MVP 的设备隔离标识，不是正式登录认证。
- 删除与保留策略、生产鉴权和云端合规边界详见 PRD与阶段文档。

## 项目文档

- [产品 PRD](docs/PRD/表达能力练习产品PRD.md)
- [技术适配声明](docs/阶段文档/技术适配声明.md)
- [阶段 2 技术开发文档](docs/阶段文档/阶段2-第1阶段技术开发文档.md)
- [项目状态](docs/项目状态.md)
- [阶段证据](docs/evidence/)
