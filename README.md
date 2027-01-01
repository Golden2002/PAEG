# PAEG · Émile Novis

**v1.4.0 · 2027 年 1 月 1 日**　[在线体验](https://paeg-teaching-lab.pages.dev/) · [正式版本](https://github.com/Golden2002/PAEG/releases/tag/v1.4.0) · [魔搭创空间](https://www.modelscope.cn/studios/Golden2002/Emile_Novis) · [版本与验证](docs/v1.4.0.md)

PAEG 希望帮助学生自己说出一个有依据的解释，也帮助教师弄清学生卡在哪一步。比如，叶片白天向外释放氧气，是否说明它停止了细胞呼吸？先请学生说明传感器测到了什么，再比较两片净放氧量相同、耗氧量不同的叶片。学生能够独立解释第二组数据，才有了进一步评价的依据。

## 从一节课开始

1. 在首页选择“细胞呼吸”，编辑后发送问题。尝试“提示”“举例”和“随堂小测”，留意净量与总量的区别。
2. 如需保留偏好，使用页面上的“登录/注册”。在线体验支持化名账号、修改昵称、学段、个人描述、问卷、退出和删除。请使用独立测试密码，避免填写真实学生资料。天气入口打开 Windy。
3. 打开“教师工作台”，选择“带入课题”。核对要传递的文字后再确认。教师笔记和课时草稿保存在当前浏览器，清理浏览器前请先导出。
4. 进入[课堂备课室](https://paeg-teaching-lab.pages.dev/materials/)，准备一份 45 分钟教案。修改检查问题，查看学生版，保存 JSON 以便下一次修订。在[审校页](https://paeg-teaching-lab.pages.dev/review/)可以整理审校意见。

**验证个体化教学。** 在“学生个人画像”选择“基础入门”，提问“细胞呼吸”。改成“深入钻研”后重问，比较提示和推理任务。勾选“记住下次练习建议”，完成一道随堂小测。退出再登录，回到同一课，答错后会先辨析条件，答对后会先换情境。输入“完整讲解”可跳过本次调整。关闭开关会删除跨课建议，问卷可单独修改。

| 能力 | Cloudflare 在线体验 | Python 完整服务 |
| --- | --- | --- |
| 学习 | 六节预设活动、提示、变式、18 道公开练习 | 学科教学、问答、方法、检索、闲聊、倾诉。自由对话质量依赖所选模型 |
| 身份 | 独立的 D1 体验账户与画像，未接入旧账户库 | 自有账户、画像、历史与教学记录。生产配置绑定服务端会话 |
| 备课 | 课时工作台、离线起草、修订、打印与 JSON | 另有模型备课、可编辑 PPTX、教师与学生分册、ZIP 导出 |
| 评价 | 练习不计入审定成绩。仅收集本机审校草稿 | 授权教师按版本批准或撤销。可选长期记录、策略观察与回退 |

在线体验不调用通用大模型。静态 ZIP 也不包含账户服务。三科六个试点课题均待真实学科教师审核。公开样题不适合作为保密测验。原有学段和学科配置、教学法、工具与承诺的覆盖面见[功能地图](docs/PAEG功能与架构.md)。

## 完整服务快速启动

在云端开发机使用 Python 3.12 和隔离环境。在仓库根目录执行以下命令。媒体、语音和 OCR 依赖较大。无需安装任何软件即可使用上面的在线体验。

~~~bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r 05_实现原型/requirements.txt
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

- [需求复核和验收方案](docs/需求基线与验收方案.md)从学生、教师、家长和维护者的任务出发，区分明确目标、设计推论和待证事项。
- [统一教学内核](docs/统一教学内核.md)给出同步、流式与声明式工作流的共同状态机、暂停、断流及恢复契约。[早期架构决策](docs/教学运行时决策.md)记录迁移依据。
- [个体化教师](docs/个体化教师验收.md)给出同题对照及反例。[提示词分层](docs/提示词分层.md)与[知识来源](docs/知识检索证据.md)解释系统如何选择教学指令和核对证据。
- [界面三案与工作台](docs/界面方案与工作台.md)说明“观察手记”的取舍及课题传递。[课堂物料](docs/教学物料改造.md)说明活动、依据、检查与分册导出。
- [课程审校与策略观察](docs/课程审校与策略观察.md)说明分科权限、独立证据、七天观察和回退条件。[独立验收](docs/独立验收.md)记录复现过的问题及回归。
- [发布与回退](memo/024_发布途径与项目记忆.md)涵盖 GitHub、ModelScope 和 Cloudflare。工具插件可独立安装，仍保留[语言规范](https://github.com/Golden2002/paeg-lang-style-plugin)、[教学物料](https://github.com/Golden2002/paeg-teaching-materials)、[词汇表](https://github.com/Golden2002/paeg-vocabulary-plugin)、[法律检索](https://github.com/Golden2002/legal-research-skill)及[简历工具](https://github.com/Golden2002/ai-job-search-derived-agent)的项目入口。

## 参考与许可

方案参考[清华 OpenMAIC](https://github.com/THU-MAIC/OpenMAIC/tree/99fbc8383f8a7ebbb728e5448d562124b6d6067d)的课堂组织、学生与教师材料及导出就绪检查，参考 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness/tree/c66d0951286d8351e85186dc50d660ae2703ba4c)的上下文管理、工具权限和执行反馈。参考关系与直接集成分开记录。

PAEG 自有改动适用 [MIT + No Capture 1.1](LICENSE)（LicenseRef-MITNC-1.1，源码可用，非 OSI 开源许可）。保留[历史 MIT 声明](LICENSES/PAEG-MIT-legacy.txt)。集成的[生物学教师工作台](https://github.com/Golden2002/biology-teaching-studio/tree/391909cf6dd07f31dfb2c695b5a2fc6a918395a0)和第三方组件仍适用[原许可](05_实现原型/studio_web/LICENSE)及[依赖声明](05_实现原型/studio_web/THIRD-PARTY-NOTICES.txt)。请按各部分的许可使用。
