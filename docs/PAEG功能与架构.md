# PAEG 教学智能体架构审查与功能地图

> 本文保留第一阶段的实测证据与当时的差距，第二阶段的实现状态请看[v1.4.0](v1.4.0.md)和[独立验收](独立验收.md)。


本地改造评审稿 · 2027 年 1 月 1 日 · [公开基线 4b4a16f](https://github.com/Golden2002/PAEG/tree/4b4a16f593046dd5822ad19c6088081597a9302d) · 单进程试验版

## 01 教学目的与判断

**学生说“我懂了”以后，系统应该做什么？** 如果学生愿意继续，系统应当推进教学。如果学生需要检查理解，系统应给出一道能检验关键区别的新题。学生尚未作答时，系统可以记录讲解进行到哪一步，却没有依据宣布他已经掌握了这个概念。这是本轮重构最重要的取舍。

《PAEG技术全景文档》§1.1.1 把人的关切、专业性、真实性和个体差异列为设计依据。《元能力文档》要求将语言模型擅长的语义理解，同程序能够验证的流程、权限和记录分开。《总需求与执行标准》把长期效果、工具权限、工作流、事件记录、运行指标列为五项最高优先任务。本次从这三个层次建立对应关系。

| 设计目的 | 学生可以感受到的行为 | 工程上必须保留的证据 |
|---|---|---|
| 认真理解学生 | 可以直接问答案、要求换一种解释、暂离主题或仅仅倾诉 | 原话、当前意图、学生选择和返回位置。对外日志只记录必要元数据 |
| 提供专业教学 | 先判断前置知识，解释关键关系，给学生独立表达的机会 | 教学目标、先修概念、当前步骤、错误类型和下一步理由 |
| 保证真实可查 | 材料不全时说明缺口，引用能回到原文 | 资料版本、页码、来源权限、检索结果和不确定性 |
| 尊重个体差异 | 以学生实际作答和本人选择调整讲法，可以纠正系统推断 | 观察时间、来源、证据种类、置信度、学生修正和撤回记录 |
| 审慎更新 | 新教学方法先经过验证，学生能了解哪些变化影响了自己 | 独立证据、版本差异、批准人、生效范围、观察期和回滚条件 |

### 以细胞呼吸为例

以下是设计验收场景，未作为真实课堂数据。高中生问“植物白天也呼吸吗”。教师可先请他预测光照下叶片的净气体交换，再区分细胞呼吸、光合作用和测得的净交换量。如果学生转问气孔，系统应记住原问题并允许独立讨论。学生说“回到刚才那个问题”时，系统用一句话恢复尚未解决的判断。

| 学生的后续行为 | 教学决策 | 允许产生的记录 |
|---|---|---|
| “明白了，继续” | 推进到下一步，保留再次解释的入口 | 进度或自评，客观作答次数保持不变 |
| “有氧气放出，就说明没有呼吸” | 请学生比较光合放氧量与呼吸耗氧量，定位把净量当成总量的误解 | 形成待核查的错误假设，不能凭一句话永久标记学生 |
| 在题目前自报 80% 把握，随后答错 | 解释遗漏条件，安排一次变式练习 | 本次答案为错，单题 Brier 损失为 0.64。单题不能代表整体校准水平 |
| 约一个月后完成同概念、不同题干的题 | 核实换情境后能否应用同一关系 | 按复测窗口计入观察样本。题目难度是否等价仍须审核 |
| 教师希望复用这一讲 | 让教师核对教材段落、易错点、课堂追问与练习，再选择要导出的材料 | 保留底稿、教师选择及版本差异。个人对话不得直接转作公共案例 |

## 02 产品范围与实现差距

### 对话、学习与备课

| 入口 | 目的 | 应当怎样验收 |
|---|---|---|
| 教学 teach | 诊断、计划、呈现、评估、调整、反思。支持逐步讲解、理解检查和预生成 | 追问能深入，岔开能独立讨论，返回能接续，非教学话语不污染主题栈。改变讲法后丢弃不适用的预生成结果 |
| 闲聊 chat | 结合对话历史回答一般问题、推荐资料和处理文件 | 同步与流式均能理解指代，停止后不继续提交新任务 |
| 答案 answer | 尊重用户直接取得结论和解题过程的选择 | 明确条件、单位与验证过程，考试权限仍生效 |
| 方法 method | 提供学科学习方法、计划、练习和复习建议 | 区分一次方法咨询与跨周计划。计划包含可调整的时间和检查点 |
| 知识 knowledge | 从公共资料、个人资料及许可的外部来源检索 | 引用能定位，资料缺失时如实说明，禁止跨用户读取 |
| 倾诉 affection | 认真倾听，减少不必要的说教，出现风险时执行安全处理 | 不强迫完成教学步骤，不把情绪表达当成能力差 |
| 教师备课 | 搜集材料，依次生成骨架、教案、讲义、讲稿、幻灯片大纲、可选视频脚本、导图和质量报告 | 教学目标与练习相符，区分大纲、脚本和已渲染文件。某一产物失败后仍能核对其他产物 |

学生还需要历史对话与多设备续学、问卷与画像纠正、语音朗读、公式、拍照识别、知识图谱、测验、学习计划、反馈和资料导出。教师需要班级诊断、教学干预、素材依据和可修改的作品。家长需要在授权范围内了解学习情况、使用时长和重要变更。管理者负责模型、工具、访问范围、预算、观察和回滚。三类用户的界面和权限仍须分别走查。

### 不同年代的文档如何合并

早期《最终设计》以安全为第零层，再列角色、模型与工具、记忆、知识技能、教学推理、自我更新、前端。后续《技术说明》用六层解释实现。《总需求》给出新增的工程和产品目标。原有标题中的版本号与源码数量并不总是一致。本报告按固定提交核对，目标、实现和验证分别记账。

- 学科按高中九科并延伸到信息技术与艺术、本科十二类、考研四类组织。考研还要求时政来源、五个政治模块、数学一二三的知识矩阵、英语四种题型与历年语料、专业课十三类及院校差异。配置中有方向名称，不能据此判定内容齐全。
- 技能覆盖编程、写作、绘画、思考方法和解决问题。素养覆盖审美、道德、思辨和生命现象学。四类知识库分别服务学科、素养、教学法和案例。个人资料与共享内容须按来源和授权分开。
- 个性化设想包括十七维画像、信念与意图、世界观切换和多层记忆。早期顾问、教师、内容三种职责仍有价值。一个人可以修改偏好，当前的困惑也不应被永久写成人格特征。
- 自我理解要求解释架构、定位故障、规划每周改进。自我更新涉及知识蒸馏、教学提示补丁、工具经验和新学科需求，还包括反馈、老化归档、周期更新及 RALPH 任务循环。原规格把微调列为可选项。
- 多媒体产物包含文档、练习、文章、PPT、讲课脚本、视频、Manim 和导图。法律检索、简历、词汇表、校对是外部生态。主库负责发现、调用、权限、结果验证和交付，外部项目的专业质量须另行验收。

### 从源码得到的实际清单

`05_实现原型/capability_inventory.py` 只解析源文件和公开配置，不启动模型或插件。它查到 13 个模块开关、75 处字面量 `.route` 声明、10 个内置代理注册名、11 个拆出的实现类、11 份技能入口、4 个工作流、14 个标准化工具和 8 个外部服务配置。配套 JSON 列出路径、处理函数与行号。路由声明数不等于可访问端点数，配置启用也不表示服务在线。

原版外部服务配置启用 6 项。改造版默认启用 4 项，暂停依赖个人目录的文件服务和法律检索服务。单独的 SelfUpdateAgent 解释了注册名与实现类数量之差。学科另有 1 个默认风格，按 `all_grades` 展开实得 95 个方向与学段组合。附录列出完整矩阵。

## 03 底层架构与责任边界

**建议继续采用模块化单体。** 当前的主要风险来自多个入口各自维护流程、全局可变状态和学习记录的含义不一致。先让接口、教学逻辑与证据存储遵守同一契约。渲染和外部工具存在独立的资源和故障边界，可以优先放到受控进程。跨机器部署须等到身份、幂等和恢复都能在进程外验证。

| 责任边界 | 输入和输出 | 本次实际改动 | 目标架构仍缺少的部分 |
|---|---|---|---|
| 交互与身份 | HTTP、SSE、浏览器操作转换为一次教学请求 | 教学流加入提交标识，小测绑定签发会话，答案只在判题后返回 | 服务端认证主体、学校和班级关系、监护授权、逐条资源鉴权 |
| 请求与策略 | 一次请求的推理选项、权限及临时指令 | `Turn` 随请求、迭代和受控超时线程传递，移除用环境变量切换深度思考的做法 | 同一学生多标签页独立会话，后台任务显式传入不可变策略快照 |
| 教学编排 | 意图与已确认先备知识转换为计划、讲解和下一步 | `teach_minimal` 调用六阶段。流式教学独立使用真实会话累积讲解和过程评估 | 同步、流式和工作流入口共用同一状态转换器，教师可暂停、修改和恢复 |
| 专业能力 | 代理接收必要上下文，返回声明过的结果或错误 | 11 个类拆出，保留旧导入方式。抽取 13 组配置，保留本地覆盖 | 逐代理声明输入、输出、模型、预算和副作用，消除对共享辅助模块的反向依赖 |
| 资料与模型 | 检索片段及模型输出带来源和使用范围 | 公共索引按目录、大小和时间刷新。修复缺省提示与约束配置 | 版本化教材页码、学生授权范围、题目审校、可复现模型版本和盲评 |
| 工具与产物 | 工具意图经授权执行，返回产物及验证结果 | 收紧受限预设，修复外部工具统计和重载，结果未确认时不自动重发。备课预算按任务分开 | 命令和路径隔离、持久任务、审批票据、产物校验和失败补偿 |
| 学习与更新 | 分开记录过程估计、自评、客观判题、延迟复测和策略提议 | 小测单次计分，按条件进入复习队列，可选持久化证据。禁止用讲解分数直接增加已掌握次数 | 跨存储原子提交、标准化概念编号、同难度题集、策略晋级与撤销 |
| 运维与审计 | 事件、状态、耗时、成本、故障和版本 | 终态事件与快照同一事务落盘，按流实际结束计时。去重查询改为哈希表配合到期堆 | 端到端重放、跨进程去重、外部指标核账、分批发布和恢复演练 |

### 教学状态怎样变化

目标模型中，一次教学由会话、轮次、计划步骤和作答组成。每个入口只负责解析请求，把教学决定委托给同一服务。服务可产生“需要用户输入”“本步完成”“本步失败”“已取消”四类反馈。学生停在理解检查处时，HTTP 流可以正常结束，课程仍然等待作答。这两个状态应分别保存。

| 转换 | 需要检查的条件 | 拒绝或恢复规则 |
|---|---|---|
| 接收请求到选定意图 | 主体、角色、资源范围、提交标识、请求摘要 | 相同标识且载荷不同应报冲突。当前仅按学习者与标识去重，未比较载荷 |
| 诊断到计划 | 目标、知识差距、先修证据、允许的教学方式 | 证据不足时允许先提问，不把猜测写作事实 |
| 计划到呈现 | 步骤及版本仍有效，权限未变，未超过预算 | 换角度、改材料或改变目标时，使相关预生成内容失效 |
| 呈现到等待或评估 | 有无独立作答，需要何种评价方式 | 未作答时只允许记录过程信号。断流保存最后确认位置 |
| 评估到调整 | 答案来源、错误类型、把握程度、学生选择 | 根据证据决定继续、补例、换讲法或回到前置知识 |
| 反思到候选更新 | 来源可查，限定适用群体，记录反例 | 未达到证据门槛时留在候选区，禁止自动改变公共策略 |

### 推荐的数据契约

下表给出后续合并接口的字段与约束。当前已有对应概念的部分实现，表中完整契约属于设计目标。

| 对象 | 最少字段 | 必须满足的条件 |
|---|---|---|
| 教学请求 | tenant、actor、learner、session、turn、attempt、payload_digest、policy_version | 主体由服务端解析。重试复用同一标识，不同正文不可相互覆盖 |
| 教学计划 | plan_id、revision、goal、prerequisites、step_id、source_refs、assessment | 版本递增，每项学习目标有可观察的任务，引用可以回到材料版本 |
| 过程事件 | run_id、seq、event_type、schema_version、trace_id、payload_ref | 同一运行按序追加，消费端按事件标识去重，敏感正文独立保存 |
| 作答证据 | learner_ref、concept_id、item_version、response_id、source、prediction、outcome、time | 同一作答只记一次，自评无对错，未复测无得分，题目来源可区分 |
| 工具请求 | operation_id、scope、approval_ref、deadline、cost_limit、result_ref | 写操作先批准。执行状态不明时查询回执，禁止无条件重试 |
| 更新提议 | proposal_id、parent_version、evidence_refs、counterexamples、scope、decision、expires_at | 决策与部署分别记录，撤回只影响该版本的作用域 |

数据层建议由同一数据库事务写入作答及待处理事件。复习计划、画像、仪表盘分别消费事件，并保存已处理的事件标识。中途断电后可以重新投递，不能把学生的一次答题计为两次。当前答题锁、复习文件和 SQLite 证据库尚未组成同一事务。

### 应当保留与应当限制的自动化

语义理解、举例和讲法选择依赖语言模型。参数校验、权限、预算、去重、计分、窗口计算和版本决定采用确定性规则。模型提出的题目可以用于练习，未经审核的答案键不应单独决定学生的正式成绩。个人偏好与私人资料默认留在个人范围。

对于公共教学策略，原规格要求至少三条独立证据。新知识要求来源可信度至少 0.8，画像更新按原规格以 0.3 作为指数移动平均权重，试行期为七天。这些要求适用于不同对象。建议对同一来源去重、保留反例、用冻结题集和教师评审比较新旧版本，出现退化时切回父版本。现有小测仍用独立的小幅增减规则，尚未统一到这一政策。

## 04 如何判断学生是否学会

旧统计中有一项把单次会话最后一次过程评分不低于第一次的比例展示在保留率位置。该字段带有代理指标标识，但它无法说明学生一个月后是否还会做题。本次保留旧字段供已有界面使用，另在 `/api/metrics/effects` 和月报中提供 `quiz_evidence`。没有观察时给出空值或停用状态，不把缺测学生算成答错，也不能据此忽略选择偏差。

| 原需求指标 | 目标 | 当前实际能测什么 | 达标前还需要什么 |
|---|---|---|---|
| 三十天坚持率 | ≥ 0.70 | 既有会话首末活动跨越前后半窗的比例，部分情形降级为文件时间 | 固定首次学习队列、约定有效学习事件，排除自动任务与尚未满观察期的人 |
| 三十天知识保留率 | ≥ 0.60 | 旧过程分与新延迟复测正确率分列 | 教师审核同难度变式、稳定概念编号、复测覆盖率及缺测敏感性分析 |
| 元认知准确率 | ≥ 0.70 | 作答前可选把握程度及 Brier 损失 | 原目标未指定评分换算。必须先约定准确率口径，不能拿损失直接比较阈值 |
| 自我更新采纳率 | ≥ 0.50 | 已记录的同意数除以同意和拒绝总数，未决提议不进入该分母 | 对齐提议编号、决策者、作用域与时间窗，区分程序通过、教师批准和实际部署 |

### 延迟复测的分母

以报告时刻 T、统计天数 W 为准，默认 W 为 30，允许 1 至 83 天。按同一学习者、学科和概念分组。取区间 [T−37−W, T−37) 天内第一次答对的题目作为起点。再取该起点后第 30 天至不足第 37 天内第一道题干不同的客观题。这样每一组都已获得完整的七天复测机会。题干只去除了空白，未判定语义等价。

- 对符合条件的组数 E、实际复测组数 R 和复测正确组数 C，主结果为 C/R，覆盖率为 R/E，缺测为 E−R。分母为零时相应结果未定义。
- 合成测试中 E 为 3，R 为 2，C 为 1，观察正确率是 50%，覆盖率约 66.7%。若把缺测分别视为全错和全对，全队列比例可在 33.3% 至 66.7% 之间。这是演示，不是学生实测。
- 在报告窗内，Brier 损失取每道已填把握程度的题目的 (p−y)² 均值。p 为学生作答前给出的概率，y 取 0 或 1。越小越好。同时报告填写次数，避免只观察愿意填报的学生。
- 按 `builtin` 和 `model` 统计出题来源。模型答案键可能出错。题目重复练习、资料外学习和难度变化均会影响结果，不能解释为软件改造的因果效果。

### 隐私、运维与兼容性

新增长期证据默认关闭。经授权启用时，使用独立随机密钥 `PAEG_EVIDENCE_KEY`，编码后至少 32 字节。用 `PAEG_EVIDENCE_DB` 指定专用数据库位置。默认库位于 `05_实现原型/data/quiz_evidence.sqlite3`。新表仅保存带密钥的假名标识、时间、来源、正误与可选置信度，不保存题干或原始学生标识。假名化并不消除关联风险。更换密钥会中断历史关联。

记录在下一次写入时清理超过 120 天的数据，停止写入后不会自动清理。`Evidence.erase` 支持按学习者清除，尚未整合到全部账号删除路径。旧会话、历史画像、日志、复习文件和备份另有生命周期。即使长期统计关闭，原有复习与会话功能仍可能写入本机。

出题响应不再下发正确项与解析。调用方须保存同一浏览器会话，在十分钟内带题号和选项提交。非法参数返回 400，重复回答返回 409，失效或不属于当前会话的题目返回 410。单进程题库上限 4,096，容量压力下旧题可能提前失效。网页已配合调整，自定义客户端亦须同步。用户传入的 learner_id 仍不是经过认证的账号，当前版本不宜直接作为多校公用服务。

## 05 工程验证与性能

| 比较窗口 | 通过 | 失败 | 跳过 | 条件 |
|---|---:|---:|---:|---|
| 公开基线 | 1,973 | 25 | 2 | 头像测试在收集阶段依赖原作者本机路径，对照运行单独排除该文件 |
| 升级后 | 2,026 | 2 | 2 | 包含修复后的头像测试和 29 个新增测试，课程资料缺口保留 |
| 新增专项测试 | 29 | 0 | 0 | 工作流、请求隔离、流关闭、测验、证据、配置、索引、外部工具和意图路由 |

本次使用 Python 3.12.16、Flask 3.1.3、pytest 9.2.0、测试用模型、独立副本和回环 HTTP 服务，加载 [教学材料插件固定提交](https://github.com/Golden2002/paeg-teaching-materials/tree/f70680e05fecdf4d1cc3ab2af752804257695696)。Python 的网络连接限制在本地测试端口，移除模型密钥。每个测试模块开始前清空进程内请求限流计数。此运行只用于功能比较，不评价真实限流、模型质量或生产容量。

原有测试有部分同步修改，包括源码位置、头像与输出路径、模拟对象、预设范围和既有七维评审器的断言。测试集合发生变化，因此不能把通过数之差当作修复的缺陷数。测试中保留了 18 条警告。两项失败都来自 `test_round18_courseware_library.py`，分别要求至少五份指定课件索引和检索“生态位”。公开目录只跟踪说明文件。两项跳过来自旧版 SSE 录制文件缺失和 OCR 运行库未安装。没有用合成文件替代这两项真实资料检查。

### 真实入口对照

通过 Flask 测试客户端对两版分别提交物理、数学、哲学、大气科学、语言学和生物学问题，使用相同的离线模型。六条升级版响应均为 HTTP 200 并以 done 结束。合并连续讲解片段，忽略新增的 evidence_kind 后，前五条保留了原有的事件次序与字段结构。分块数与内容未承诺逐字节一致。第六条有预期变化。

| 高中生物输入 | 修正前的路径 | 升级版实际路径 |
|---|---|---|
| 细胞呼吸和呼吸有什么联系 | 误入知识库清单，仅两条事件 | 诊断、计划、呈现、检查、评估、反思和总结等共 15 条事件 |
| 请先解释细胞呼吸与光合作用的关系，然后问我一个问题。 | 在迁移后、修正规则前复现为材料整理 | 进入教学流程，不再凭礼貌用语和句长认定附有材料 |

预设的“有什么”误判与过度宽泛的复合输入规则都已收窄。同一前缀的两条消息不再共用这项材料检测结论。另测“请给我讲讲细胞呼吸”“什么是细胞呼吸”“植物白天也呼吸吗”，均进入教学流程。这里验证的是路径，仍须由教师判断回答是否准确、追问是否有价值。

### 浏览器小测

用 Chromium 143 在独立测试副本上打开实际网页和本地 Flask 服务。导数题选择作答前把握程度并提交正确选项，显示肯定反馈，四个选项随后均禁用。无内置题的概念降级为自评，页面隐藏把握程度，作答后明确说明不计分。两次均检查出题响应中无答案键和解析。此项覆盖小测组件与后台交互，未完成全部界面和真实模型的联合验收。

### 三个旧入口的结构变化

| 文件 | 原行数 | 现行数 | 迁移去向 |
|---|---:|---:|---|
| subagents.py | 4,874 | 2,114 | agents 目录下的 11 个类，共享辅助函数和兼容导入保留 |
| prompts.py | 3,114 | 1,615 | config/prompts 中的 Markdown 与 JSON 资源 |
| server.py | 3,819 | 1,998 | services/teaching_stream.py 负责教学，turn_runtime.py 管理请求和结束状态 |

三个文件合计从 11,807 行降至 5,727 行。代码与配置发生迁移，这个变化不能作为总代码量或复杂度下降的证明。独立导入两版后，比较了全部 11 个类的构造与 run 签名、13 组资源对象表示的摘要，结果相同。公开版缺失的两份默认配置依据代码常量和测试重建，与迁移的 13 组资源分开，无法核实曾存在于私人工作区的版本。

### 重复请求状态查询

| 尚未过期的记录 | 原版中位耗时 | 升级版中位耗时 | 同机查询加速比 |
|---|---:|---:|---:|
| 100 | 5.188 微秒 | 0.404 微秒 | 12.8 倍 |
| 1,000 | 68.541 微秒 | 0.411 微秒 | 166.8 倍 |
| 5,000 | 248.640 微秒 | 0.579 微秒 | 429.4 倍 |

两版分别在新解释器中运行同一脚本，每个规模分七组，每组连续查询 500 次，报告每组单次均值的中位数。两版均命中未到期记录，此处不含模型、网络、持久化或大量集中到期的成本。原版每次查询扫描全表，现版用元组键查询哈希表，并用最小堆清理到期项。无到期项时平均查询成本接近常数。一次集中清理 k 项仍有约 k log n 的处理成本。

用户提出的“提升 1000%”按提升幅度理解，相当于正向指标达到原值的 11 倍。三个规模的这项局部查询吞吐量换算均超过该倍率。即使该查询完全免费，端到端也只会省去它本来占用的时间。若它只占原请求的 1%，提速 429 倍后整次请求约提速 1.01 倍。**目前没有证据表明系统整体、回答质量或学生学习效果提高了 1000%。**

## 06 后续工程顺序与上线条件

| 顺序 | 交付对象 | 验收条件 | 退回条件 |
|---|---|---|---|
| 1 | 统一教学状态转换器 | 固定常规、深入、岔开、返回、改讲法、等待、取消七类会话。同步、SSE 和工作流在相同输入下产生一致的教学决定 | 丢步骤、重复扣费、用户取消后继续写入或旧版客户端丢失必要字段 |
| 2 | 服务端身份、授权和持久化 | 同一学生多设备、同名跨学校以及监护撤回均验证。两个工作进程同时提交一次作答只产生一个事件 | 跨作用域读取、重复更新、作答成功而复习计划永久缺失 |
| 3 | 课程与题库 | 每个目标关联来源、关键关系、常见误解、诊断题与等价复测题，学科评审可否决 | 无法回指教材、答案键未审、先修关系有环或示例超出学段 |
| 4 | 可恢复的工具与备课任务 | 强制限额、取消、阶段恢复、逐份确认导出。外部写入超时先查回执 | 重发不明写操作、权限扩大、渲染失败导致其他产物丢失 |
| 5 | 教学效果与策略治理 | 预先定义指标和分析方案，按学习者或班级分组比较，报告样本、区间、缺测和分层差异 | 正确率、体验或安全指标退化，或者数据不足以判定 |
| 6 | 发布与运维 | 固定模型和配置，隔离管理面，按原需求小流量、20%、50%、全部分批观察并演练回滚 | 无可用上版、未完成授权审核、日志含敏感数据或监测中断 |

上线前建议把“十倍”拆成可复核的目标。固定模型、输入、硬件和并发量，分别测首段可见时间、最后一段完成时间、P95、错误率、每次有效教学的成本、教师修改时间和延迟复测结果。教师盲评应覆盖事实、推理、学段、启发和尊重学生意图，记录分歧。流式协调服务依旧较长，合并三条执行路径比继续拆分文件更优先。

本次没有远程发布、开通外部服务或使用真实学生数据。没有完成生产并发、完整浏览器交互、真实模型、跨校权限、外部插件实连、课堂纵向研究或独立合规审核。

## 07 总需求逐项追踪

本表逐行对应《总需求与执行标准》§3.1 的 10 项教学目标和 §4 的 62 项工程、产品与生态要求。目标 G 与生态 G 分别编号。源文中的规范、参考数字和对外部产品的说法只作为原需求记录，未经独立验证。点击编号可打开固定提交对应行。

“加强”表示本轮修改了相关代码，不保证整条验收通过。“核查”表示已定位相关实现或配置，列出仍需做的验证。“待证”表示没有足够依据确认目标已达成。“外接”表示依赖其他软件、服务或发布环境。每项均给出下一项可执行的检查，个别路径为待建设能力的接入点。代码默认相对 05_实现原型 目录。

### 教学目标 · 10 项


| 编号 | 需求原意 | 原验收条件 | 本轮范围与验证任务 |
|---|---|---|---|
| [目标.G1](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L89)<br>总目标 | 自我懂得 | 能解释自己的设计、诊断故障、规划改进 | **核查**<br>`self_referential.py`<br>从一次错误追踪到失败步骤、依据和修复建议，验证生成的架构图与注册项相符 |
| [目标.G2](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L90)<br>总目标 | 自我更新（保守渐进） | 4 类对象增量更新且可回滚（≥3 证据 / 0.8 可信度 / EMA α=0.3 / 7 天观察） | **加强**<br>`self_update.py`<br>两条同源反馈不得算两次独立证据，验证七日撤回与画像回滚 |
| [目标.G3](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L91)<br>总目标 | 学科教学 | 高中 9 科 + 本科 12 一级学科 + 考研 4 大公共课均可教 | **核查**<br>`config/prompts/subject_grades.json`<br>分别抽取高中九科、本科十二类与考研四类的代表任务，由学科教师复核 |
| [目标.G4](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L92)<br>总目标 | 技能教学 | 编程/写作/绘画/思考方法/问题解决各至少 1 例 | **核查**<br>`skills/essay-feedback/SKILL.md`<br>五项技能各验收一次作品修改和一次陌生情境迁移，补齐绘画任务 |
| [目标.G5](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L93)<br>总目标 | 人文素养 | 审美/道德/思辨/生命 4 维均有完整教学示例 | **核查**<br>`world_view.py`<br>四类讨论保留学生独立判断，由评审区分观点差异与事实错误 |
| [目标.G6](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L94)<br>总目标 | 个人化 | 同一概念对不同学生讲解方式不同（17 维画像落地证据） | **加强**<br>`agents/individuality.py`<br>固定概念、变更先备知识及偏好，验证差异可解释、可修正、可跨设备同步 |
| [目标.G7](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L95)<br>总目标 | GUI 完整架构 | 学习者/教师/家长三类角色均有对应 UI | **核查**<br>`../09_GUI前端/index.html`<br>三个身份分别完成学习、教学干预和授权查看，验证撤销后不可见 |
| [目标.G8](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L96)<br>总目标 | 考研适配 | 政治/数学/英语/专业课四科可教 | **核查**<br>`config/prompts/subfield_tree.json`<br>逐项验证时事、分卷、四题型和院校要求的出处与时效 |
| [目标.G9](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L97)<br>总目标 | 自我更新可观测 | 学生可查看过去 30 天更新历史 | **核查**<br>`blueprints/self_update.py`<br>用指定学生查看三十天变更及其证据，检验对其他学生不可见 |
| [目标.G10](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L98)<br>总目标 | 保守渐进保障 | 新策略上线前必须通过 3 证据门槛 | **待证**<br>`quality_gate.py`<br>无足够证据时禁止发布，观察期退化时自动恢复上一版本 |


### 架构与工程 · 12 项


| 编号 | 需求原意 | 原验收条件 | 本轮范围与验证任务 |
|---|---|---|---|
| [A1](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L208)<br>P0 | workflows_hub 声明式教学流水线：基于 dsh 五原语（agent/parallel/pipeline/phase/log），教学六阶段（诊断 → 计划 → 呈现 → 评估 → 调整 → 反思）可声明为 workflow JSON | 整堂课可序列化/重放/编排；DAG 并行（如物料包）可观测；重放可离线复现 | **加强**<br>`services/workflow_runtime.py`<br>单步六阶段离线已通，下一步验证多轮中断、复用和所有编排原语 |
| [A2](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L209)<br>P1 | App Factory + 蓝图拆分：server.py 重构为 create_app(config) + blueprints（api/admin/voice） | 测试可注入配置；单实例 → 多实例；Phase 3 拆分完成 | **加强**<br>`server.py`<br>在同一进程创建两套独立应用，检查配置、会话和路由无交叉 |
| [A3](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L210)<br>P1 | subagent/工具行为 YAML 化：agents.yaml + tasks.yaml（name/description/inputs/outputs/schema/模型分配） | 新增 subagent 不改主入口、仅注册；工具 schema 完整率 100% | **核查**<br>`config/agents.yaml`<br>增加一名代理只改声明，同时校验参数、返回值、模型与相应任务 |
| [A4](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L211)<br>P1 | 消息协议/状态强类型：subagent 间 Context/Reply 用 TypedDict discriminated union；observability log_event 签名 Literal 化 | 跨模块消息全部结构化；违反 schema 有测试拦截 | **加强**<br>`services/workflow_runtime.py`<br>让错误版本的输入在调用前失败，覆盖全部代理输出及日志 |
| [A5](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L212)<br>P1 | hooks_hub 4 dispatch（emit/waterfall/parallel/serial） | 审计/广播事件不再污染钩子链；waterfall 必须 next() 语义 | **核查**<br>`hooks_hub.py`<br>逐个验证四类分派的顺序、短路和失败传播 |
| [A6](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L213)<br>P2 | hooks_hub matcher JS 表达式（!!js）与 regex matcher | 钩子可用任意条件；invalid matcher 返回 false 不抛 | **核查**<br>`hooks_hub.py`<br>非法表达式与超时必须可诊断，禁止未授权代码执行 |
| [A7](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L214)<br>P2 | entry_points 插件机制（importlib.metadata，pip install 即扩展） | 示例插件 pip install 后自动挂载 | **核查**<br>`module_registry.py`<br>在空环境安装、发现、禁用和卸载示例包，全程无需修改主程序 |
| [A8](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L215)<br>P1 | exec 子进程执行引擎（Codex Harness 借鉴）：物料生产（PPT/Manim/PDF 提取/脚本执行）下沉到受控子进程，主进程只做调度与校验——仿 codex exec（OpenAI 2026-08-21 开源 Codex Harness 三件套之一） | 物料生产崩溃不拖垮主服务；子进程 stdout/schema 结构化；超时/资源上限可配 | **核查**<br>`services/exec_engine.py`<br>材料渲染超时后清理子进程，核对产物路径和资源限额 |
| [A9](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L216)<br>P1 | Sandbox 治理层（Codex Harness 借鉴）：文件读写/网络/命令执行按角色 preset 隔离——仿 Codex Harness sandbox（rwx 分域），PAEG 教学 Agent 默认只读用户资料库 + 白名单工具 | 工具执行前过 sandbox 判定；越权操作有审批流或拒绝；可测 | **加强**<br>`services/sandbox.py`<br>同时验证文件、网络、命令权限及工作目录边界，禁止通过插件扩大授权 |
| [A10](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L217)<br>P2 | Approval 审批流（Codex Harness 借鉴）：敏感操作（写文件/改配置/发消息）走显式审批——仿 Codex sandbox-approvals；PAEG 场景：备课落盘、admin 切换、物料导出需确认 | 审批超时可配；拒绝留痕；agent 不得自我批准（C8 冻结互补） | **核查**<br>`services/permission.py`<br>拒绝、过期及撤回时不落盘，审批与一次具体操作绑定 |
| [A11](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L218)<br>P2 | Attempt Token 幂等护栏（Codex Harness 借鉴）：每次教学/备课执行带 attempt token——重复提交（网络重试/前端连点）不重复扣费/重复写 | 同 token 重复请求幂等；审计可去重；限流二道防线衔接 | **加强**<br>`services/idempotency.py`<br>单进程教学流重复提交已测，仍需跨进程和独立备课接口去重 |
| [A12](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L219)<br>P2 | App Server 托管模式（Codex Harness 借鉴）：多实例/多用户部署时，管理面（admin/kill switch/指标）与教学面分离托管，仿 Codex App Server | 管理面可独立扩缩；教学面故障不影响管理面 | **待证**<br>`server.py`<br>独立重启管理服务，教学会话仍能运行并接收停用命令 |


### 可观测性与可靠性 · 10 项


| 编号 | 需求原意 | 原验收条件 | 本轮范围与验证任务 |
|---|---|---|---|
| [B1](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L225)<br>P0 | Session Event Log 补齐：事件类型化（13+ 核心类型）+ append-only + 投影（Model-visible ⟺ logged）+ seq 连续性契约 | teach_stream 全事件可重放；教学审计可从日志重建；与 Thread/Turn/Item 共存 | **加强**<br>`services/rollout.py`<br>用同一事件序列重建等待、完成和取消，比较模型实际看到的上下文 |
| [B2](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L226)<br>P1 | trace id 全链路 + 失败分类（协议错 vs 业务错分层） | 单会话完整 trace；错误分类可统计 | **核查**<br>`obs_trace.py`<br>同一追踪标识贯通前端、代理和外部工具，区分无效请求与依赖失败 |
| [B3](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L227)<br>P1 | OTel 导出 + 指标端点：SLO 四指标（P95 延迟/错误率/token 成本/eval pass rate）看板 | /api/metrics 输出可导出；看板每月报告 | **加强**<br>`services/otel_export.py`<br>采集器中断时本地计数保持一致，再核对导出数据与面板 |
| [B4](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L228)<br>P1 | chunk-rows 56× 压缩：长教学回答流式 chunk 事件瘦身 | 长回答 session log 体积显著下降（目标 ≥50%）；可无损投影恢复 | **核查**<br>`infra/session_log.py`<br>对相同长回答实测压缩比和无损还原，避免把目标当成绩 |
| [B5](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L229)<br>P2 | compaction 四事件（start/end/summary/prune）接入 context_bundle | 长对话压缩生命周期可观测、可审计 | **核查**<br>`compaction.py`<br>在长对话中检查四事件及压缩后的关键条件、原话和来源 |
| [B6](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L230)<br>P2 | 指标持久化 append-only + 滚动归档 | 指标无覆盖写；归档策略可配置 | **核查**<br>`services/slo_metrics.py`<br>跨天轮转后重算分位数，确认重启与写入失败不会重复计数 |
| [B7](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L231)<br>P2 | 逐模块 invariant 契约（每包自带运行时断言，audit_check.py 借鉴） | 每模块注册 ≥1 运行时断言；启动/测试时校验 | **核查**<br>`audit_check.py`<br>给各包注入违反契约的测试输入，确认检查能定位具体违规项 |
| [B8](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L232)<br>P1 | repeat-tool guard 防死循环（canonicalize 参数链 + 阈值提醒，WeakMap 按 agent 隔离） | subagent 连续相同调用 ≥N 次自动提醒；用户插话重置 | **核查**<br>`tool_registry.py`<br>两代理并行，重复调用只阻断同一代理的同一组参数 |
| [B9](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L233)<br>P2 | hooks 事件版本化 + schema 文档（event type 带 version/since/deprecated） | 事件 schema 文档可查；变更走版本演进 | **核查**<br>`infra/event_types.py`<br>旧版事件接入新版消费端，验证向后兼容与弃用提示 |
| [B10](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L234)<br>P2 | PaegLogger 级别控制 + 文件 sink（可配置级别/输出目标，替代散落 print） | 日志级别可配置；关键路径转 logger | **核查**<br>`infra/log_writer.py`<br>日志按级别写入指定位置，测试落盘失败与字段脱敏 |


### 安全、权限与隐私 · 10 项


| 编号 | 需求原意 | 原验收条件 | 本轮范围与验证任务 |
|---|---|---|---|
| [C1](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L240)<br>P0 | 工具级 Permission Preset（4 档：standard/code/minimal/cordis → paeg_teaching/paeg_exam/paeg_lessonprep；考试模式=禁写工具） | 教师一键切“考试模式=minimal”；sandbox+approval 双开关；event 记录意图 | **加强**<br>`tool_registry.py`<br>对每档权限同时核对可见工具与实际执行，覆盖嵌套工作流 |
| [C2](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L241)<br>P1 | 存储安全三项：bcrypt/argon2 升级 + JSON 原子写（tmp+os.replace）+ 登录限流（失败计数+IP 封禁） | 密码强度审计通过；并发写无损坏；限流规则可测 | **核查**<br>`user_store.py`<br>验证旧账号迁移、并发原子写和异常登录限流 |
| [C3](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L242)<br>P1 | CORS 白名单 + HTTPS 前置 + ProxyFix 全量 | 非白名单 Origin 拒绝；生产强制 HTTPS | **待证**<br>`server.py`<br>在部署环境验证可信代理范围和跨域白名单 |
| [C4](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L243)<br>P1 | 隐私政策 / LICENSE / 数据导出与删除 API | 用户可导出/删除全部个人数据；政策文件齐全 | **加强**<br>`services/privacy.py`<br>将小测记录清除接入经授权的数据删除流程，并验证备份过期 |
| [C5](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L244)<br>P0 | 家长/教师可见性：聊天记录家长视图 + 每日时长限制 + 功能变更通知 | 家长可查孩子聊天记录（脱敏）；每日额度生效；触发即冻结 | **核查**<br>`services/parent_dashboard.py`<br>仅授权关系和时段内开放必要摘要，验证撤权、时长与通知 |
| [C6](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L245)<br>P1 | 教育 guardrail + red team 题库（100+ 题教育场景：越狱/诱导/非学习问题） | 题库全绿；新增拦截案例入库 | **核查**<br>`safety.py`<br>用分层教育场景集检查误报、漏报和需要人工介入的案例 |
| [C7](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L246)<br>P1 | 数据信封/输入 sanitizer 全覆盖（间接注入防护） | 全部检索/工具内容经 <<UNTRUSTED>> 信封；测试覆盖注入案例 | **核查**<br>`context_bundle.py`<br>将来源文本标为资料，验证文档内容不能改变系统权限 |
| [C8](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L247)<br>P1 | 子代理权限冻结（approval=never + sandbox 继承 + 升级拒绝） | 子代理无法请求升级权限；测试断言 | **加强**<br>`services/agent_scope.py`<br>父代理受限时，子代理、线程和重试都不能提高权限 |
| [C9](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L248)<br>P1 | PII 字段级脱敏 + 凭证不落日志（credentials 抽象，仿 dsh-credentials-local） | 日志扫描 0 密钥；PII 字段加密存储 | **加强**<br>`services/learning_evidence.py`<br>检查旧日志、异常文本及工具参数，确认不遗留可识别信息 |
| [C10](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L249)<br>P2 | 多租户数据隔离（学校/班级/学生三级 namespace） | 租户间数据互不可见；权限声明而非硬编码 | **待证**<br>`infra/sessions.py`<br>同名学生跨校、跨班隔离，授权撤销后缓存亦失效 |


### 部署与运营 · 9 项


| 编号 | 需求原意 | 原验收条件 | 本轮范围与验证任务 |
|---|---|---|---|
| [D1](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L255)<br>P0 | SLO 四指标上线（P95 延迟/错误率/token 成本/eval pass rate） | 月度 SLO 报告；P95 目标（如 ≤30s 教学讲解） | **加强**<br>`services/slo_metrics.py`<br>已测流关闭计时，下一步对账真实模型费用、评测率和延迟分位数 |
| [D2](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L256)<br>P1 | canary + kill switch + rollback（1-5% → 20% → 50% → 100% + 闸门 + 72h 观察；60s 停服 / 5min 回滚） | 灰度脚本可跑；kill switch 演练通过 | **待证**<br>`../deploy`<br>验证分批放量、暂停、五分钟恢复和观察期记录 |
| [D3](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L257)<br>P1 | 模型版本固定 + 升级视为代码变更（config 锁 + 行为等价测试） | 配置锁版本；升级走变更流程 | **核查**<br>`config/agents.json`<br>更换模型时对同一题集做配对盲评，失败时可恢复旧版本 |
| [D4](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L258)<br>P1 | token 计量与用量仪表盘（仿 dsh-token-meter） | 每会话/用户/学校 token 用量可查；计费数据可导出 | **加强**<br>`agents/lesson_prep.py`<br>并发备课预算独立，仍需与供应商实际用量逐项对账 |
| [D5](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L259)<br>P1 | 学校/班级配置 Patch Layer（base+user+school 三层叠合，后层覆盖整行） | 学校数 >5 时零代码配置复用；patch 替换整行语义 | **核查**<br>`services/profile_bundle.py`<br>同一字段发生冲突时验证覆盖顺序，学校限制不得被个人放宽 |
| [D6](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L260)<br>P1 | 中国合规三件套启动（ICP / 算法备案 / 教育 APP 备案 + CSAC 023-2025） | 备案材料清单齐备；合规负责人确认 | **待证**<br>`../PRIVACY.md`<br>部署方核对适用范围和所需材料，保留独立审核记录 |
| [D7](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L261)<br>P2 | 计费/订阅模型预留（师生角色配额、用量额度、B 端按校） | 角色配额可配置；额度超限有策略 | **核查**<br>`services/usage_guard.py`<br>对学校、教师和学习者并发扣减，取消、重试和失败均可对账 |
| [D8](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L262)<br>P2 | 前端美观评审（visual-qa，六维度唯一“良好”） | 视觉 QA 深度评审通过；6 模式 UI 统一规范 | **待证**<br>`../09_GUI前端/index.html`<br>完成窄屏、大字号、键盘、对比度、读屏及错误恢复走查 |
| [D9](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L263)<br>P2 | admin API：远程 reload/toggle hook（不重启改钩子/模块门控） | admin 端点可远程切换 hook/模块；审计留痕 | **核查**<br>`blueprints/admin.py`<br>仅授权管理员可重载，损坏配置不中断上一版并留下审计 |


### 教学效果 · 6 项


| 编号 | 需求原意 | 原验收条件 | 本轮范围与验证任务 |
|---|---|---|---|
| [E1](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L269)<br>P0 | 长期效果指标测量管道：坚持率/保留率/元认知准确率/更新采纳率 埋点 → 聚合 → 仪表盘 → 月报 | 四指标可导出月报；发布/验收引用以管道为准 | **加强**<br>`services/learning_evidence.py`<br>分开呈现缺测、复测、置信度和采纳决策，完成成熟队列验证 |
| [E2](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L270)<br>P1 | 三层评测体系：公开 benchmark + 私有 golden set（≥50 题，含教育场景）+ 在线 canary | golden set 全绿进发布门槛；canary 评估在线跑 | **核查**<br>`eval_harness.py`<br>去重并冻结评测集，分开报告离线基准、教师盲评与在线试点 |
| [E3](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L271)<br>P1 | 课程锚定知识图谱（Khanmigo 借鉴：LLM 不自由生成课程，由知识图谱+先修关系控制） | 生成课程前先查图谱；先修关系校验 | **核查**<br>`services/prereq_graph.py`<br>用课程目标、先修边和反例验证回退路径，核验每条教材依据 |
| [E4](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L272)<br>P1 | LLM-as-judge 全产出物接入（PPT/视频评分补完，quality_gate 扩展） | 全部产出物有 dim_scores 且进入质量报告 | **核查**<br>`services/material_judge.py`<br>用教师双评校准各产物评分，记录分歧和拒绝发布的原因 |
| [E5](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L273)<br>P2 | 间隔重复数据利用（用户反复追问同一主题的真实信号  → 复习计划） | 高频主题自动进入复习队列；画像记录 | **加强**<br>`services/srs_service.py`<br>分开追问意愿与作答结果，验证错题和正确题的复习间隔 |
| [E6](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L274)<br>P2 | 学情报告与教师 dashboard（班级统计 + 干预建议） | 教师端可导出学情报告；干预建议可解释 | **核查**<br>`services/parent_dashboard.py`<br>班级报告按概念给出证据样本、未知比例和可拒绝建议 |


### 平台与扩展 · 8 项


| 编号 | 需求原意 | 原验收条件 | 本轮范围与验证任务 |
|---|---|---|---|
| [F1](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L280)<br>P1 | preset 模式系统：paeg_teaching / paeg_exam / paeg_lessonprep / paeg_guardian 预设（isolate 隔离，只影响本会话） | 预设切换不影响其他会话；新增预设不改核心 | **加强**<br>`services/turn_runtime.py`<br>相同学生跨标签页并发切换模式，验证策略、工具与上下文边界 |
| [F2](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L281)<br>P1 | skill frontmatter 完整 YAML + 渐进式披露（metadata → instructions → resources 三阶段） | 11+ skills 全部元数据化；token 占用恒定 | **核查**<br>`skill_registry.py`<br>三阶段分别验证加载内容和令牌开销 |
| [F3](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L282)<br>P1 | MCP session 复用 + health check + 自动重连 | MCP 调用延迟 -80%（复用后单次教学降 3-8 秒）；断连自动恢复 | **加强**<br>`mcp_client.py`<br>已清理旧传输并停止盲目重试，待验证长连接心跳与只读重连 |
| [F4](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L283)<br>P2 | skill 依赖声明 + 拓扑加载 | 依赖环检测；按拓扑加载 | **核查**<br>`skill_registry.py`<br>构造菱形依赖与循环依赖，验证确定性加载及可读错误 |
| [F5](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L284)<br>P2 | bundle 分发（教学物料包/学科包/学校包打包安装） | 示例学科包可打包/安装/卸载 | **待证**<br>`services/profile_bundle.py`<br>在空环境安装、验证并撤销含素材与配置的版本包 |
| [F6](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L285)<br>P1 | Capability 三角色接缝化（mcp_client/gateway 拆 Definition/Provider/Consumer；web_search 可在 Brave/Bing/Serper 切换） | 换 provider 不改业务代码；能力表自动发现 | **核查**<br>`services/agent_trirole.py`<br>切换检索服务后验证引文、参数、错误格式与权限不变 |
| [F7](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L286)<br>P2 | Subagent Provider Registry（in-process spawn/fork + 外部 codex/claude-code/dsh-sdk 多后端共存） | 多 provider 注册即用；默认仅启用 in-process，外部后端显式开启 | **核查**<br>`infra/subagent_registry.py`<br>同一契约替换本地和远端代理，比较取消、超时、成本与权限 |
| [F8](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L287)<br>P2 | bundle 分发补充：学科包/学校包/预设包可 pip 式安装卸载 | 示例包安装/卸载闭环 | **待证**<br>`services/profile_bundle.py`<br>测试升级、冲突和卸载后还原，保留用户已有定制 |


### 外部工具与分发 · 7 项


| 编号 | 需求原意 | 原验收条件 | 本轮范围与验证任务 |
|---|---|---|---|
| [生态.G1](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L309)<br>P0 | 法律检索工具（对标 Harvey/小威AI+/北大法宝AI）：法源权威性（全层级覆盖/可溯源/现行有效标注/权威库 API 接入）、检索专业性（主动信息采集追问/用户分层/五阶工作流/类案检索）、输出标准化（标准引用格式/推理路径/存疑标注）、MCP 插件化；基线 legal-research-skill 能力 100% 保留 | 14.4_legal-research-skill\ 完整可运行；基线能力清单全覆盖；MCP 动态发现 | **外接**<br>`mcp_servers.json`<br>用有来源和时间范围的样例核验检索、引用及不确定性说明 |
| [生态.G2](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L310)<br>P0 | 通用简历制作工具（对标 Rezi/WonderCV/Kickresume）：主基线 ai-job-search-derived-agent（工程框架+工作流引擎）+ 辅助基线 medical-resume-agent（经历方法论+质量控制）分层融合；JD 精准匹配/STAR 量化/ATS 校验/三版本对比/事实校验/多格式导出（Word/PDF/HTML）/网页端全链路 | 14.5_ai-job-search-derived-agent\ 双基线能力 100% 保留（融合前后能力清单+映射审计） | **外接**<br>`mcp_servers.json`<br>同一事实集导出三种版本，逐条检查遗漏、虚构和版式 |
| [生态.G3](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L311)<br>P0 | 外语词汇表制作工具（对标 Vocabu/Lexus/单词鸭）：PDF 导入 OCR 断裂修复/全书提取去重/全字段（IPA/双释义/词源/原著例句/搭配）/附件产物（词频/风格分析）/生命现象学 CSS 模板多格式导出/多语种扩展 | 14.3_paeg-vocabulary-plugin\ 基线能力 100% 保留 | **外接**<br>`mcp_servers.json`<br>同一本书验证断行修复、词形去重、页码与例句回指 |
| [生态.G4](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L312)<br>P0 | 语言规范校对工具（对标黑马校对/版慎通/蜜度文修）：三级校对（基础/语法/语义）+ 分领域适配（学术/公文/简历/法律文书）+ 修订痕迹/校对报告 + 插件化嵌入其他工具输出流程；基线 PAEG 语言规范模块（L-01~L-12）100% 保留 | 14.1_paeg-lang-style-plugin\ 独立可运行；三级校对可追溯 | **外接**<br>`services/lang_gate.py`<br>对专业术语、引文和否定句做差异审阅，避免改变原义 |
| [生态.G5](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L313)<br>P0 | MCP 顶尖插件标准（统一）：三层架构 Host-Client-Server / 三大原语 Tools+Resources+Prompts / 动态能力发现（tools／resources／prompts list）/ 命名全小写下划线唯一 / 参数强类型 JSON Schema / 标准化错误码 / 无状态隔离 / 可组合串联 | 主 Agent 运行时自动发现全部能力；多工具串联跑通 | **外接**<br>`mcp_gateway.py`<br>逐个服务验证能力发现、协议兼容、超时和可取消性 |
| [生态.G6](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L314)<br>P1 | 网页端产品化：简历/词汇表/法律检索三工具网页端完整用户闭环（前端可实现后端完整功能） | 全链路可跑通；无阻塞 bug | **外接**<br>`../09_GUI前端/index.html`<br>三条网页路径分别完成导入、预览、纠错、导出和异常恢复 |
| [生态.G7](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md#L315)<br>P1 | 多仓库同步：本地 ↔ GitHub（含 release）↔ ModelScope 互为备份；日志/动态文件排除；敏感信息脱敏 | 各仓库可独立构建部署；脱敏配置模板就绪 | **外接**<br>`../关于代码托管库.md`<br>独立构建后核对提交、校验文件和脱敏清单，本次不发布 |


## 08 技术说明中的功能场景

以下按《PAEG技术说明》第 2 章的 54 行功能和 5 条补充说明整理。同一能力可能同时出现在用户视角和工程视角，不能把这些数字与前表相加。技术说明反映原版的目标及当时的解释，旧文件名、实现数量和评估口径应以本轮检查为准。特别是 Evaluator 的过程分数不能证明学习成效，出题响应也已移除答案。

### F1 智能教学对话


| 功能 | 用户场景 | 原技术路线 | 原说明中的实现 |
|---|---|---|---|
| 流式教学讲解 | 问"什么是导数" | 意图路由 → Diagnostor → Planner → Presenter → Evaluator | teach_stream（SSE 流式）：diagnosis → plan → step → presentation → evaluation → adjustment 事件序列；Presenter 调 build_presenter_system 组装学科 system + LLM 生成分段讲解，60 字分片 yield |
| 交互式理解检查 | 讲完一步问"听懂了吗" | checkpoint 事件 + 前端问答面板 | teach_stream 每步 presentation 后发 event: checkpoint（携带复述问题）；前端显示"我理解了/不太清楚/有疑问"按钮，回答走教学续问 |
| 学情诊断 | 教学前评估学生水平 | Diagnostor subagent | 前置知识规则检查 + LLM 判断（recommended_depth/identified_gaps），输出 JSON |
| 教学策略选择 | 决定用苏格拉底/支架式/掌握式 | pedagogy.choose_strategy | 基于诊断（缺口/深度）+ 学科 Bloom 起点 + 画像（学段/认知风格/目标考试）选策略，生成差异化步骤 |
| 掌握度评估 | 判断学生是否学会 | Evaluator（纯确定性） | score = 0.6*讲解质量 + 0.4*学生状态；_student_signal 信号分析（理解度/困惑/参与/情绪四维） |
| 教学调整 | 学生困惑时换讲法 | Adapter（纯确定性） | 根据 score/confusion/mastery 输出 switch_style/reinforce/continue + 6 种风格选项（类比/例子优先/苏格拉底/视觉…） |
| 倾诉陪伴 | "我压力好大" | AffectionSupportor | 三阶段对话（现象学倾听 → 薇依注意力 → 尼采自我克服）；注入完整 WEIL_CORE + TRUTH_GROUNDING；危机识别（自伤信号） |
| 找答案 | "直接告诉我答案" | AnswerSolver | 直接输出完整答案模板（不走教学引导）；强制检索知识库 + 暴露工具 |


### F2 学科能力矩阵


| 功能 | 用户场景 | 原技术路线 | 原说明中的实现 |
|---|---|---|---|
| 35 学科×4 学段教学法 | 各学科因材施教 | SUBJECT_STYLES 字典 | prompts.py 35 学科独立配置（persona/language/structure/emphasis/subfield_guide/method_guide/worked_example），build_presenter_system 按学科条件渲染注入 |
| 哲学专项 | 精读哲学文献 | philosophy method_guide | 文献论证结构分析（6 步法）+ 概念分析（6 步法：概念区分/关系/对子）+ 洞穴寓言 worked_example；考研档解锁 |
| 大学物理拆键 | 大学物理 vs 中学物理 | college_physics 独立键 | 普通物理/四大力学/数学物理方法 subfield_guide + 解题方法论 + 典型例题 |
| 外语母语迁移 | 英语/法语/德语学习 | NATIVE_TRANSFER_BLOCK | 正迁移（搭桥）/负迁移（防御）/易错点（口诀）/跨文化意识，仅语言学科注入 |
| 考研数学 | 考研备考 | graduate_exam 学段 | SUBJECT_GRADES 门控 + SUBFIELD_TREE 二级学科（考研数学/马原/西哲史…） |
| 学段教学模式差异化 | 初中/高中/大学/考研讲课风格本质不同 | GRADE_TEACHING_MODES + GRADE_SCAFFOLDS | 4 学段 × 6 维教学法结构（初中感官优先·三步可视化/高中结构优先·五步走/大学正式 lecture·五步论证/考研考点解剖·五步得分）+ 可执行段序列骨架模板（render_scaffold_to_system  → 【NEXT】逐段强制）——结构差异 + 内容深度量化（长度/形式约束）双落实 |


### F3 学习辅助工具


| 功能 | 用户场景 | 原技术路线 | 原说明中的实现 |
|---|---|---|---|
| 个性化学习计划 | "制定考研数学 90 天计划" | services/planner.py | 5 阶段工作流（提取参数 → 聚合资源 → 阶段划分 → 个性化 → 结构化输出）；阶段骨架确定性 + 里程碑 LLM 个性化；推荐资料附录（用户物料/知识库/联网 4 路聚合） |
| 学习方法建议 | "怎么学物理" | services/handlers/method.py | method 意图  → 单次方法建议（非完整计划），注入问卷+约束分层 |
| 知识导图 | "画知识导图" | knowledge_map + skill | load_skill__knowledge-map 技能 + knowledge_map.py 主动加载 |
| 出题/例题 | "出一道经典题" | services/handlers/problem.py | 出题模板（经典题+完整解答+考查点）；薄弱点优先 |
| 文档生成 | "生成讲义/要点/例题/笔记" | services/handlers/keyword_doc.py | 4 类 doc_type 模板切换，教学对话中关键词触发 |
| 学习测评 | 出选择题 | services/quiz_service.py | 概念 → 单选题 JSON（题干/选项/正确索引/解析） |
| 用户反馈 | 消息气泡 👍/👎 | /api/feedback | 前端按钮 → feedback_log.jsonl → 自我更新消费 |


### F4 自我进化闭环


| 功能 | 用户场景 | 原技术路线 | 原说明中的实现 |
|---|---|---|---|
| 知识蒸馏 | 教学后沉淀知识点 | distill_knowledge（G1/G2/G7） | 教学会话 → LLM 提炼 → QualityGate L1-L3（含事实评分） → evolved_*.json → G3 热加载 → KB 可检索；流式教学 done 后从对话历史抓取（G1） |
| 学科教学补丁 | 反思改进教学法 | subject_patches（G5） | 教学反思 → 战术/战略补丁 → memory/subject_patches.md → teaching_memory 注入下次教学 |
| 工具经验 | 工具使用经验沉淀 | tool_lessons（G4/G6/G8） | 工具调用 → LLM 提炼经验（成功信号词判定 G4） → tool_lessons.md（40KB 限长 G8） |
| 知识热加载 | 更新即时生效 | reload_library（G3） | evolved 写入后刷新 KB，无需重启 |
| 知识老化归档 | 旧知识整理 | SEL-7 | evolved 日文件 >90 天归档 Archive/ |
| 用户反馈学习 | 根据点赞/👎改进 | /api/feedback（SEL-8） | 反馈日志 → 自我更新消费 |
| RALPH 循环 | 持续改进任务 | ralph/ 子系统 | 任务执行循环：执行 → 三层判定（L0 门禁/L1 指标/L2 证据） → 承诺协议 → 防呆五防线（轮次上限/收益递减/质量回退/人类确认/资源熔断） |
| 周度自我更新 | 定期自动优化 | periodic_self_update | 洞察/改进建议/学科需求/建议回流/知识归档（时间触发） |


### F5 多模态产出


| 功能 | 用户场景 | 原技术路线 | 原说明中的实现 |
|---|---|---|---|
| 讲义/PPT/视频/manim/思维导图 | 制作教学材料 | material_router 统一调度 + MaterialPipeline v2.0 | §3.91 物料路由（magic_intent 精确关键词  → ROUTER 表  → 生成器  → SSE 统一发流，详见 §4.6）+ 6 类管线（讲义 handout/讲稿 script/PPT/思维导图/教学视频/Manim 数学动画，见 C.15.1） |
| MCP 工具链 | 联网/文件/检索 | 14 个 MCP 工具 | filesystem/memory/brave-search/pptx 等；config_hub 统一路由（mcp__ 前缀），spill 溢出防护（超 12000 字符截断） |
| 语音朗读 | 播放回复 | /api/voice/tts | 前端朗读按钮 → TTS |
| 数学可视化视频 | 生成高质量数学动画 | visual_script_generator + manim_service | 对话+轮询 → script.json（3B1B 原则） → Manim 渲染；脚本+讲稿+PPT+讲义+思维导图联动可下载 |
| 教学视频 | 授课视频生成 | script_service（视频讲稿）+ 视频管线 | 大纲 → 口语化讲稿（秒数控制） → 合成视频 |
| PPT | 教学 PPT 生成 | pptx 管线 | 大纲 → LLM 排版 → .pptx |
| 讲义/要点/例题/笔记 | 教学文档生成 | keyword_doc | 4 类 doc_type 模板，教学对话关键词触发 |
| 练习题 quiz | 出练习题 | file_generator.generate_quiz | 由浅入深 + 每题意向解析（薇依式命题） |
| 讲解文章 article | 生成讲解/科普文 | file_generator.generate_article | 短/中/长三档（300/600/1000 字） |
| 备课产物 lesson_prep | 一键备课 | paeg.lesson_prep（8 步渐进） | lesson_plan/handout/script/ppt_outline/quiz 五件套（详见 §3.90 盘点） |
| 学习计划 study_plan | 系统学习路径 | meta_router is_study_plan_intent | "想系统学X"触发阶段化计划 |


### F6 配置与扩展体系


| 功能 | 用户场景 | 原技术路线 | 原说明中的实现 |
|---|---|---|---|
| 统一配置中心 | 配置 MCP/skills/hooks/workflows | config_hub.py | 四子模块统一加载/路由/热更新（/api/admin/reload） |
| 技能库 | 按需加载专业能力 | skill_registry.py | 11 个 skill（teaching-capability/essay-feedback 等）；L1 目录注入 + L2 按需激活；inject_catalog 统一幂等 |
| 钩子系统 | 事件拦截扩展 | hooks_hub.py | 7 事件（session/message/llm/tool）+ waterfall 链 + repeat-tool-reminder Guard + timeout 隔离 |
| 工作流 | 声明式流程 | workflows_hub.py | teach_minimal/teach_concept DAG（诊断 → 计划 → 实施 → 评估），run_workflow__ 路由 |
| 权限预设 | 考试模式锁写工具 | Permission Preset | read_only/standard/exam/full 四档，exam 禁写工具 |
| 动态提示词拼接 | LLM 主动调取自我更新补丁 | compose_dynamic_prompt tool | LLM 调用返回 subject_patches/tool_lessons/教师笔记 动态段合并 |
| 语言规范 MCP 化 | 语言质量成为可治理服务 | lang_gate + forbidden_words.json | 统一入口（统一入口 lang_gate_content（替换 13 处散落调用））+ 违禁词数据化（内嵌 AI_TELLS 去重 555+外部 18）+ MCP 三工具（normalize_text/language_policy_check/forbidden_words），外部 agent 可调用 |
| 约束引擎 MCP 化 | L0-L8 约束可治理/自演进 | constraint_engine.py | 6 API（layer_get/set/compose/always_active/self_evolve/feedback_adjust）+ 数据化落盘（constraint_layers.json/always_active.json/feedback_log） |
| sub agent 模型配置化 | 为每个 subagent 分配不同模型 | config_loader.py + config/agents.json | 三层合并（内置默认 → 用户~/.paeg → 项目）+ {env:}/{file:} 变量替换 + per-subagent LLM 工厂（provider/model/temperature/max_tokens/thinking_level/enabled）——用户不改代码即可定制 |


- MCP 工具配置驱动（v1.1.1 §3.36）：14 个标准化工具由 config/mcp_tools.json 声明（name/description/risk/module/function/params），加载器安全动态注册——改配置即生效（/api/admin/reload 热重载），增删工具/调描述/切风险不改代码；四重安全边界（模块白名单/危险模块拒绝/函数名约束/禁 exec）

- Profile Bundle 分层（v1.1.3 §3.38 H-2）：standard/exam/weil 三预设 + bundle 堆叠（默认 → bundle → profile → 用户覆盖）+ 稀疏 patch——教师一键切教学场景

- 配置树导出（v1.1.3 §3.38 H-13）：/api/admin/dump-config 完整可 patch 配置树（对齐 dsh --dump-config）

- 多级 skill 目录（v1.1.4 §3.38 A1）：全局（skills/）< 项目（config/skills/）< 用户（~/.paeg/skills/）三层合并，用户配置支持 {env:KEY／默认}

- sub agent 模型配置化（v0.71 §3.32）：config/agents.json 每 subagent 可配 provider/model/temperature/thinking_level

### F7 安全与质量保障


| 功能 | 用户场景 | 原技术路线 | 原说明中的实现 |
|---|---|---|---|
| 防幻觉底线 | 不编造事实 | TRUTH_GROUNDING | 10 条底线（绝不编造/信源为绝对命令/允许说不知道）注入全模式（presenter/general_chat/affection），幂等 |
| 质量门禁 | 自我更新入库审核 | QualityGate | L1 宪法（有害/注入/PII） → L2 硬规则 → L3 LLM 多维评分（factuality/safety/pedagogy） → L4 证据沙盒 |
| 语言规范 | 输出文本自然化 | LANGUAGE_STYLE + lang_gate + refiner | L1 提示词约束（主谓宾/词法/介词）+ L0/L2 规则+薇依语料矫正 + 违禁词兜底（内嵌 AI_TELLS + 外部 forbidden_words.json 合并）——统一入口 lang_gate_content，MCP 工具化（§3.28） |
| 安全协议 | 危机/有害内容 | safety.py | 危机识别（自伤/自杀） → 注入指引不短路；有害内容 L1 拦截 |
| 事实锚定 | 真实信息优先 | 知识库检索 + 联网降级栈 | web_search（Brave → Tavily → Serper → Bing 降级）；知识库优先 |


## 09 学科与能力清单

四列依据 `subject_grades.json`，与 `subject_styles.json` 的非默认键逐一核对。开放表示学段配置允许，无法证明内容深度。部分学科有子方向或专门的深度配置，通用风格并不等于完整课程。


| 方向 | 配置键 | 初中 | 高中 | 本科 | 考研 |
|---|---|---|---|---|---|
| 数学 | `math` | 开放 | 开放 | 开放 | 开放 |
| 物理 | `physics` | 开放 | 开放 | 开放 | 开放 |
| 化学 | `chemistry` | 开放 | 开放 | 开放 | — |
| 生物 | `biology` | 开放 | 开放 | 开放 | — |
| 语文 | `chinese` | 开放 | 开放 | — | — |
| 政治 | `politics` | 开放 | 开放 | 开放 | 开放 |
| 历史 | `history` | 开放 | 开放 | 开放 | — |
| 英语 | `english` | 开放 | 开放 | — | 开放 |
| 地理 | `geography` | 开放 | 开放 | 开放 | — |
| 文学 | `literature` | — | 开放 | 开放 | — |
| 经济学 | `economics` | — | 开放 | 开放 | 开放 |
| 哲学 | `philosophy` | — | 开放 | 开放 | 开放 |
| 伦理学 | `ethics` | — | 开放 | 开放 | — |
| 法学 | `law` | 开放 | 开放 | 开放 | — |
| 美学 | `aesthetics` | — | 开放 | 开放 | — |
| 法语 | `french` | 开放 | 开放 | 开放 | 开放 |
| 德语 | `german` | 开放 | 开放 | 开放 | 开放 |
| 日语 | `japanese` | 开放 | 开放 | 开放 | 开放 |
| 现象学 | `phenomenology` | — | — | 开放 | — |
| 语言学 | `linguistics` | 开放 | 开放 | 开放 | 开放 |
| 大气科学 | `atmospheric_science` | 开放 | 开放 | 开放 | 开放 |
| 电子学 | `electronics` | — | — | 开放 | — |
| 计算机科学 | `computer_science` | — | — | 开放 | — |
| 人工智能 | `artificial_intelligence` | — | — | 开放 | — |
| 大学语文 | `college_chinese` | — | — | 开放 | — |
| 大学英语 | `college_english` | — | — | 开放 | — |
| 大学政治 | `college_politics` | — | — | 开放 | — |
| 大学物理 | `college_physics` | — | — | 开放 | 开放 |
| 编程 | `coding` | 开放 | 开放 | 开放 | 开放 |
| 思考 | `thinking` | 开放 | 开放 | 开放 | 开放 |
| 学习方法 | `learning` | 开放 | 开放 | 开放 | 开放 |
| 表达 | `expression` | 开放 | 开放 | 开放 | 开放 |
| 写作 | `writing` | 开放 | 开放 | 开放 | 开放 |
| 考研政治 | `politics_exam` | — | — | — | 开放 |
| 考研数学 | `math_exam` | — | — | — | 开放 |


### 声明式工作流


| 文件名 | 步骤标识 |
|---|---|
| teach_concept.json | diagnose → present → example → evaluate → handout_suggest |
| teach_materials.json | outline → knowledge_map → keyword_doc → ppt → script → lecture → package |
| teach_minimal.json | diagnose → plan → present → evaluate → adjust → reflect |
| tool_dev.json | requirement_analysis → github_scan → tech_research → strategy → dev_checklist → integration_plan |


### 注册与发现


| 类别 | 逐项声明 |
|---|---|
| 功能开关 | teach、chat、answer、method、knowledge、affection、knowledge_map、weather、mcp、self_update、file_gen、history、voice |
| 内置代理 | diagnostor、planner、presenter、evaluator、adapter、answer_solver、affection_supportor、individuality、resource_librarian、lesson_prep |
| 实现类 | Adapter、AffectionSupportor、AnswerSolver、Diagnostor、Evaluator、Individuality、LessonPrep、Planner、Presenter、ResourceLibrarian、SelfUpdateAgent |
| 技能 | concept-explainer、doc-coauthoring、docx、essay-feedback、knowledge-map、math-step-solver、pdf、study-planner、teach、teaching-capability、xlsx |
| 工具 | normalize_text、language_policy_check、forbidden_words、constraint_layer_get、constraint_layer_set、constraint_compose、constraint_always_active、constraint_self_evolve、constraint_feedback_adjust、constraint_layer_scope、generate_handout、generate_script、generate_ppt、generate_mindmap |
| 外部服务 | filesystem（关闭）、memory（启用）、fetch（关闭）、git（关闭）、resume-product（启用）、legal-research（关闭）、vocabulary（启用）、lang-style（启用） |


## 10 架构准则复核

对照 `audit/PAEG架构设计标准.md` 的 30 条准则列出证据或验证方法。总需求设定的成熟线为总分至少 70，模块化至少 8/10，可扩展性至少 5/7，接口至少 6/8，通用项全部达标。历史评估不能沿用为本次成绩。当前缺少统一重放、多进程恢复及完整权限实测，不作成熟认证。

### 模块化


| 准则 | 原标准 | 当前证据与下一步验证 |
|---|---|---|
| M1 | Agent/Tool 单元独立化：每单元自带元数据 + 单一可执行入口 | 分离了 11 个实现类，仍需独立声明元数据与依赖。每类单独实例化并运行契约用例。 |
| M2 | 模块边界通过"装饰器/注册器"声明，不通过隐式导入 | 已有注册表和蓝图。检查新增代理能否完全避免在入口添加分支。 |
| M3 | 配置与代码分离（声明式优先） | 迁出 13 组资源并重建两份默认配置。后续校验缺键、非法类型和变更版本。 |
| M4 | 状态/数据契约用 TypedDict / Pydantic 显式建模 | Turn、Outcome 和 SessionContext 已有结构，多个代理仍返回任意字典。用错误字段验证边界拒绝。 |
| M5 | 单一职责 + 子图可嵌套 | 六阶段单步可执行。仍需拆分长生成器并验证流程可以组合为子图。 |
| M6 | 静态资源/模板/Skill 跟随模块声明 | 公开提示资源与技能已分目录。验证安装后能定位依赖资源，不依赖开发者机器。 |
| M7 | 扩展点显式声明（"hook / callback / guardrail" 列表） | 有钩子与工具守卫。分别验证同步、流式和提前返回路径的事件。 |
| M8 | 注册表（registry）模式取代硬编码工厂 | 核对十个内置注册名。补齐工作流阶段与特殊自更新代理的统一发现接口。 |
| M9 | 资源/数据访问走"抽象层"（仓储/Storage 抽象） | 新增独立证据存储。画像、会话和复习仍使用不同媒介，需测试替换存储与事务恢复。 |
| M10 | 跨模块通信走显式协议/消息对象 | 六阶段共享对象保留了结构，尚缺面向进程外的版本化消息协议。 |


### 可扩展性


| 准则 | 原标准 | 当前证据与下一步验证 |
|---|---|---|
| S1 | 状态/上下文快照与持久化（durable execution） | 终态事件与快照可同时写入。中途重启后须能从最后确认步骤继续。 |
| S2 | 能力协商（capability negotiation）按需开启 | 已导出声明清单。运行时另查模型凭据状态、工具可用性和用户权限，不得混用三个概念。 |
| S3 | 并行 fan-out / 动态分发 | 独立分支不因无关失败而被阻塞。当前按拓扑顺序串行执行，未实现通用并行调度。 |
| S4 | 条件路由（router）走纯函数，避免硬编码 if-else | 修正两个可复现误判。继续将多入口分散条件收敛为同一可测试的路由决定。 |
| S5 | 中断 + 人介入（Human-in-the-loop）作为一等公民 | 有理解检查和审批概念。持久化等待状态、授权主体与有效期后再测试断点续讲。 |
| S6 | 渐进式披露（Progressive Disclosure） | 技能具备目录与说明。对比发现、读指令和读资源各阶段上下文开销。 |
| S7 | 模型无关（provider-agnostic） | 提供模拟模型和真实模型适配。对同题更换供应商时检查流事件、工具参数和失败说明。 |


### 接口与基础设施


| 准则 | 原标准 | 当前证据与下一步验证 |
|---|---|---|
| I1 | Application Factory + 集中初始化 | 已有 create_app 与蓝图，模块级单例仍在。需以两个独立应用同时运行验证。 |
| I2 | 配置分层加载（Default  → Instance  → Env  → CLI） | 已支持本地配置覆盖默认值。继续公开合并后的非敏感摘要和每项来源。 |
| I3 | 插件/扩展走 Python entry_points（importlib.metadata） | 外部工具配置不等同于软件包入口发现。在干净环境验证插件安装及移除。 |
| I4 | Tool 接口严格遵循 JSON Schema | 工作流暴露参数描述，必需键检查已接入。仍需验证嵌套参数、返回值与版本兼容性。 |
| I5 | 标准协议/传输/安全语义 | MCP 清理失效传输并修复状态接口。还需实际协商工具、资源、提示能力和超时。 |
| I6 | 可观测性（Tracing / Spans / Errors）一等公民 | 流关闭后记录持续时间。指标采集端、模型用量与跨服务追踪仍需联调。 |
| I7 | 错误处理分层：协议错误 vs 业务错误 | 判题有明确的 400、409、410 状态。工作流仍有旧字符串错误，需要统一结构化错误。 |
| I8 | 权限/作用域按声明而非硬编码 | 受限预设可阻止未允许工具。需从可信角色强制推导权限，并覆盖后台执行。 |


### 通用要求


| 准则 | 原标准 | 当前证据与下一步验证 |
|---|---|---|
| G1 | 单一事实源 = 配置 + 强类型契约 | 资源摘要可核对。默认值、个人覆盖与历史说明仍可能分离，需建立可导出的有效配置版本。 |
| G2 | Idempotent / Resumable | 单进程重复提交与判题并发已测。进程崩溃、重启、跨副本恢复没有保证。 |
| G3 | 显式接口隔离：inputs / outputs / version 标注 | 旧类签名一致，小测出题响应有预期变化。部署前同步更新自定义前端和接口版本。 |
| G4 | 把"延迟/超时/取消"作为契约一部分 | 正常、取消、异常均有测试。工具超时的实际停止、跨线程撤销仍需独立验证。 |
| G5 | 失败降级 / 优雅退化 | 坏配置保留可用版本，题库不可用时降级为自评。必要证据不足时不得发布学习结论。 |


### 阅读依据与复核方式

- [总需求与执行标准.md](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/总需求与执行标准.md)　优先级、教学意图、指标、工程与工具生态
- [01_需求文档/v2.0_需求规格说明书.md](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/01_需求文档/v2.0_需求规格说明书.md)　第 9 节的学科、人文、画像、角色与更新要求
- [04_最终设计/PAEG最终设计_v3.1.md](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/04_最终设计/PAEG最终设计_v3.1.md)　原始分层、四类知识库与自我更新
- [PAEG技术全景文档.md](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/PAEG技术全景文档.md)　设计目标、模式、资料与演化管线
- [元能力文档.md](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/元能力文档.md)　程序与语言模型的职责划分
- [PAEG技术说明.md](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/PAEG技术说明.md)　功能场景与实现路线
- [docs/架构评估报告.md](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/docs/架构评估报告.md)　工程债和已有审查
- [docs/架构重构实施计划.md](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/docs/架构重构实施计划.md)　A-R1 至 A-R3 文件拆分计划
- [audit/PAEG架构设计标准.md](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/audit/PAEG架构设计标准.md)　30 条准则
- [05_实现原型/meta_router.py](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/05_实现原型/meta_router.py)　原版意图判断与材料识别
- [05_实现原型/services/effect_metrics.py](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/05_实现原型/services/effect_metrics.py)　原版效果指标的统计口径
- [05_实现原型/services/idempotency.py](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/05_实现原型/services/idempotency.py)　原版去重表与过期清理
- [Library/common/张宇扬课件/README.md](https://github.com/Golden2002/PAEG/blob/4b4a16f593046dd5822ad19c6088081597a9302d/Library/common/张宇扬课件/README.md)　公开仓库的课件索引说明
