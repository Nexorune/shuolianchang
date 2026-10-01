# 说练场

一个移动端优先的 Web/PWA 表达练习产品。用户设定真实场景后录音，卡顿时主动索取少量结构或关键词提示，结束后获得可追溯到原话的总结与建议。

代码仓库：[nexorithium/shuolianchang](https://github.com/nexorithium/shuolianchang)（私有）。仓库包含前后端源码、PRD、开发文档和验收资料；本机 `.env`、录音、数据库和运行日志不随代码上传。克隆后按下方说明安装依赖、填写自己的 API 配置并启动；当前尚未公开部署。

当前处于阶段 3 正式前端第 1 阶段，同时保留阶段 2 的真人样例评分待办。本地 Whisper 与 Qwen 模型已停用并删除，当前由 AIHubMix 的 `whisper-large-v3-turbo` 转写普通话，`gpt-5.4-mini` 生成严格结构化反馈；受限测试 Key 已在本机配置并完成真实全链路冒烟，密钥值不进入仓库或前端。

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
- 同一浏览器重新打开页面时，可通过“查看上次练习报告”读取已完成结果，不再次调用模型。
- PRD V0.2 正式前端：亮色练习工作台、深色沉浸录音、分阶段等待、报告式结果页。
- 结果页支持围绕首要建议发起 60 秒聚焦重练，保留原场景和隐私策略。

## 尚未完成

- 产品经理设备上的真人麦克风验收，以及 5–10 条真实样例评分。
- 邮箱验证码登录和跨设备同步。
- 完整历史、跨轮趋势对比和 PWA 安装。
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

## 修改模型 API

项目有独立 FastAPI 后端，但目前没有后台管理网页。模型配置统一放在项目根目录的 `.env`，不要写进前端：

```dotenv
ANALYSIS_PROVIDER=aihubmix
AIHUBMIX_BASE_URL=https://aihubmix.com/v1
AIHUBMIX_TRANSCRIPTION_MODEL=whisper-large-v3-turbo
AIHUBMIX_FEEDBACK_MODEL=gpt-5.4-mini
```

- 更换 AIHubMix 内的反馈模型：修改 `AIHUBMIX_FEEDBACK_MODEL`。
- 更换转写模型：修改 `AIHUBMIX_TRANSCRIPTION_MODEL`。
- 更换 OpenAI 兼容网关：修改 `AIHUBMIX_BASE_URL`，同时替换对应 Key；正式开发时应把这些变量改为通用 Provider 命名。
- 修改后必须重启后端，正在运行的进程不会自动读取新配置。
- 当前测试 Key 限制了可用模型。先在 AIHubMix 的 Key 权限里加入目标模型，否则只改 `.env` 会返回无权限错误。
- API Key 只允许保存在后端 `.env` 或部署平台 Secret，不能放入浏览器设置页、截图、日志或 Git。

## 本地运行

推荐双击项目根目录的 **`启动说练场.command`**。它会检查并复用已运行的服务，缺失时在后台启动前后端，确认就绪后打开网页；关闭启动终端不会关闭服务。电脑重启后需要再次双击。本机地址只在这台电脑上有效，并非公开部署。

诊断日志在 `.local-runtime/8000.log` 和 `.local-runtime/3000.log`（不提交到 Git）。前端优先使用已有生产构建；修改前端代码后，先在 `frontend` 执行 `npm run build`，再重启前端，才能看到更新。没有生产构建时使用开发模式。

手动开发运行方式如下：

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

已完成报告保存在后端，但目前仍按浏览器生成的本机身份隔离。请用录音时的同一浏览器资料打开；如果浏览器数据被清除或换了浏览器，新身份不会自动看到旧报告，也不会为此重新计费。

录音中点击“卡住了，帮我接着说”会显示结构问题、关键词和带占位符的参考说法。结果页可回听原录音，点击证据时间点可跳播。选择“保留原音频”的练习，在同一浏览器重新打开报告时仍可回听；选择“不保留”时，仅当前未刷新的报告页临时回听，刷新或离开后原录音无法恢复。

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
2. 选择场景并填写练习任务，点击“准备开始练习”。
3. 点击“检测麦克风”，浏览器询问时选择“允许”；说一句话，看到音量条变化。
4. 开始录音，尝试暂停、继续，并点击“卡住了，帮我接着说”。
5. 结束录音前确认，先回放，再提交。
6. 配置 AIHubMix Key 后提交，等待云端转写与反馈；完成后检查总结、证据和行动建议是否都来自这次录音。
7. 在结果页点击“针对这一条再练 60 秒”，确认场景和听众保留、本轮目标替换为聚焦建议。
8. 连续使用 5–10 条不同长度的普通话样例记录可用性评分，作为阶段 2 最终验收依据。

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
- [后端技术适配声明](docs/阶段文档/技术适配声明.md)
- [前端技术适配声明](docs/阶段文档/前端技术适配声明.md)
- [阶段 2 技术开发文档](docs/阶段文档/阶段2-第1阶段技术开发文档.md)
- [阶段 3 前端开发文档](docs/阶段文档/阶段3-第1阶段前端开发文档.md)
- [项目状态](docs/项目状态.md)
- [阶段证据](docs/evidence/)
