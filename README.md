# PAEG · Émile Novis

**v1.5.0 · 2027 年 1 月 1 日**　[在线体验](https://paeg-teaching-lab.pages.dev/) · [正式版本](https://github.com/Golden2002/PAEG/releases/tag/v1.5.0) · [魔搭创空间](https://www.modelscope.cn/studios/Golden2002/Emile_Novis) · [版本与验证](docs/v1.5.0.md)

PAEG 希望帮助学生自己说出一个有依据的解释，也帮助教师弄清学生卡在哪一步。比如，叶片白天向外释放氧气，是否说明它停止了细胞呼吸？先请学生说明传感器测到了什么，再比较两片净放氧量相同、耗氧量不同的叶片。学生能够独立解释第二组数据，才有了进一步评价的依据。

[架构审查与决策](docs/教学智能体架构审查与决策.md)按项目需求对照开源实现，列出已处理的故障与仍需独立验证的能力。参见[多轮与跨会话测试](docs/多情境教学需求与盲测.md)。

## 学习者可以先说清需要哪一种帮助

在“学科教学”中直接提问，或打开“自动识别学科”，在“外语”下选择法语、英语、德语或日语。用同一个输入框对话、请老师纠错或讨论语法。需要制订计划时，可以直接说明目标，也可以选择“学习规划”整理草稿。每轮课堂会辨认学习意图，区分原话、学生自己的修正与尚未证实的判断。展开“本轮教学依据”，可核对进入模型的知识条目与实际启用的语言检查。

- **法语**　“我刚开始学法语。请你扮演书店店员，一次只说一句法语，等我回答。”
- **规划**　“我每周二、四各有 20 分钟，周六有半小时。请安排两周口语练习，给出能独立检验的目标。”下次只改一项条件，检查计划是否保留其余条件。
- **教师备课**　从某条回答选择“用于备课”，核对传递的内容。也可以打开[课堂备课室](https://paeg-teaching-lab.pages.dev/materials/)填写课题、学科和课时，选择“生成活动建议”。可选送目标和资料。先核对建议，再决定采用、撤回或导出。公开的[教师核对页](https://paeg-teaching-lab.pages.dev/review/)可独立作答并下载核对记录，不能签发课程批准。

## 从自己的问题开始

1. 打开[课堂](https://paeg-teaching-lab.pages.dev/)，用化名注册或登录原有体验账号。请使用独立测试密码。课堂通过魔搭创空间调用 DeepSeek，切勿填写可识别的学生资料。
2. 在“学生个人画像”中保存学段、偏好和学习目标。若希望跨会话衔接，开启“跨会话学习摘要”。这个选项默认关闭，与旧版的练习建议分开。
3. 选择“学科教学”，直接输入你正在思考的问题。例如“电池电压不变，为什么再串联一个电阻后电流反而减小？先问我一个问题。”回答后展开“本轮教学依据”，核对模型、画像、历史摘要与可定位的知识条目。
4. 点击“新会话”，或退出再登录。在同一学科追问“上次我的判断错在哪里？请换个题目让我试一试”。再以“忽略历史，只看本轮”开头做一次对照。可在画像的“管理摘要”中按学科或关键词检索，逐条更正、删除，也可以清空摘要或关闭保存。
5. 进入“教师工作台”，选择“带入课题”，确认传递范围。课时草稿和教师笔记保存在当前浏览器。[课堂备课室](https://paeg-teaching-lab.pages.dev/materials/)支持编辑、分册和导出。天气地图从 Windy 入口打开。

| 能力 | Cloudflare 公网课堂 | 独立部署 |
| --- | --- | --- |
| 学习 | 同源网关进入 PAEG 教学内核，模型不可用时报告失败。自由提问，旧静态演示另行构建 | 可配置本地模型或自有 API |
| 身份 | D1 体验账号和画像。模型接收学习问题与相关教学上下文，不提交登录凭据 | 自有账户、画像、历史与教学记录 |
| 记忆 | 单次课堂短期上下文。经同意保留最近 30 天内最多 12 条摘要，每轮最多提供 3 条 | 可结合课程评估与教师复核 |
| 权限 | 限制模型用量，禁止外网操作管理接口、执行代码和改写教学策略 | 授权教师可按版本批准或撤销，并复核策略效果 |

每个体验账号每天最多提交 20 次受限请求。共享网络及全站也有每日上限，失败的尝试可能计入。模型生成的摘要可能有误，不计为成绩。三科六个试点课题仍需学科教师审核。见[公网课堂验收](docs/公网课堂验收.md)、[功能地图](docs/PAEG功能与架构.md)和[发布方法](memo/024_发布途径与项目记忆.md)。

## 完整服务快速启动

在云端开发机使用 Python 3.12 和隔离环境。在仓库根目录执行以下命令。媒体、语音和 OCR 依赖较大。无需安装任何软件即可使用上面的在线体验。

~~~bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r 05_实现原型/requirements.txt -r 05_实现原型/requirements-credential.txt
cd 05_实现原型
PAEG_HOST=127.0.0.1 PAEG_LLM_PROVIDER=mock python server.py
~~~

访问 [本机服务](http://127.0.0.1:5000/)。mock 用于检查流程。要使用已安装且提供 OpenAI 兼容接口的本机模型，在相同目录改用以下命令。服务和模型必须处于同一网络命名空间。

~~~bash
export PAEG_LLM_PROVIDER=local
export PAEG_LOCAL_BASE=http://127.0.0.1:11434/v1
export PAEG_LLM_MODEL='替换为已安装的模型名'
PAEG_HOST=127.0.0.1 python server.py
~~~

本机模式只接受明确的回环地址与端口，可用 `PAEG_LOCAL_TOKEN` 传入本机服务的可选令牌。该模式下朗读使用 eSpeak NG 普通话语音和 FFmpeg。仅需本机语音时可单设 `PAEG_TTS_PROVIDER=local`。远程模型按需在服务端设置 `PAEG_LLM_PROVIDER=deepseek` 和 `DEEPSEEK_API_KEY`。请勿把密钥写进前端、镜像或 Git。

Docker 入口使用 Waitress 单进程。生产环境设置 `PAEG_ENV=production`、独立随机 `PAEG_SECRET_KEY`、HTTPS 及严格同源策略。容器没有稳定密钥时会为本次进程生成临时值，重启需重新登录。服务端检查点在进程内有效两小时。上线前还需审查访问权限、日志、数据保留、备份和模型费用。请勿直接用开发配置公开真实班级数据。

## 教学与工程设计

- [多情境验收](docs/多情境教学需求与盲测.md)、[后端设计](docs/后端教学设计与验收.md)和[课堂交互](docs/课堂交互设计与验收.md)记录 v1.5.0 的分工、教学约束、真实对话和仍待解决的问题。

- [需求复核和验收方案](docs/需求基线与验收方案.md)从学生、教师、家长和维护者的任务出发，区分明确目标、设计推论和待证事项。
- [统一教学内核](docs/统一教学内核.md)给出同步、流式与声明式工作流的共同状态机、暂停、断流及恢复契约。[早期架构决策](docs/教学运行时决策.md)记录迁移依据。
- [个体化教师](docs/个体化教师验收.md)给出同题对照及反例。[提示词分层](docs/提示词分层.md)与[知识来源](docs/知识检索证据.md)解释系统如何选择教学指令和核对证据。
- [界面三案与工作台](docs/界面方案与工作台.md)说明“观察手记”的取舍及课题传递。[课堂物料](docs/教学物料改造.md)说明活动、依据、检查与分册导出。
- [课程审校与策略观察](docs/课程审校与策略观察.md)说明分科权限、独立证据、七天观察和回退条件。[独立验收](docs/独立验收.md)记录复现过的问题及回归。
- [发布与回退](memo/024_发布途径与项目记忆.md)涵盖 GitHub、ModelScope 和 Cloudflare。工具插件可独立安装，仍保留[语言规范](https://github.com/Golden2002/paeg-lang-style-plugin)、[教学物料](https://github.com/Golden2002/paeg-teaching-materials)、[词汇表](https://github.com/Golden2002/paeg-vocabulary-plugin)、[法律检索](https://github.com/Golden2002/legal-research-skill)及[简历工具](https://github.com/Golden2002/ai-job-search-derived-agent)的项目入口。

## 参考与许可

方案参考[清华 OpenMAIC](https://github.com/THU-MAIC/OpenMAIC/tree/99fbc8383f8a7ebbb728e5448d562124b6d6067d)的课堂组织、学生与教师材料及导出就绪检查，参考 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness/tree/c66d0951286d8351e85186dc50d660ae2703ba4c)的上下文管理、工具权限和执行反馈。参考关系与直接集成分开记录。

PAEG 自有改动适用 [MIT + No Capture 1.1](LICENSE)（LicenseRef-MITNC-1.1，源码可用，非 OSI 开源许可）。保留[历史 MIT 声明](LICENSES/PAEG-MIT-legacy.txt)。集成的[生物学教师工作台](https://github.com/Golden2002/biology-teaching-studio/tree/391909cf6dd07f31dfb2c695b5a2fc6a918395a0)和第三方组件仍适用[原许可](05_实现原型/studio_web/LICENSE)及[依赖声明](05_实现原型/studio_web/THIRD-PARTY-NOTICES.txt)。请按各部分的许可使用。
