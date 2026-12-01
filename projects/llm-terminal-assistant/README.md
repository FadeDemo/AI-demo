# LLM Terminal Assistant

该项目配套 [LLM 使用基础](../../notes/llm/index.md)专题，当前实现验证[模型调用与消息](../../notes/llm/model-calls-and-messages.md)课程中的适配层边界和多轮对话，为 [Token 与上下文窗口](../../notes/llm/tokens-and-context.md)课程提供固定样本、Token 计数入口、请求预算和历史裁剪实现，为[生成参数](../../notes/llm/generation-parameters.md)课程提供采样参数映射和批量实验入口，并为[结构化输出](../../notes/llm/structured-output.md)课程保存学习卡片 Schema、四步验证流水线及其离线验收测试。相关书面记录保存在 [LLM 使用基础练习回答](../../notes/llm/answers/index.md)中。

## 当前能力

- 使用共享包的 `Message`、`ModelRequest`、`ModelResponse` 和终端助手的 `ModelClient`，业务对话逻辑不依赖 SDK 原始响应对象。
- 通过 `client_factory` 按配置选择 `FakeClient` 或 `OpenAIClient`；`FakeClient` 不导入 OpenAI SDK、不调用远程生成服务，也不产生模型费用，预算计数所需资源由 `MODEL` 独立决定。
- 支持持续进行终端对话，按发生顺序保存并回放完整轮次，包括用户消息、中间助手正文、工具请求、对应工具结果和最终助手回答。
- 在支持 bracketed paste 的终端中，可以直接粘贴多行文本；粘贴中的换行和空行保留在同一条消息内，按 Enter 后整段发送。
- 每轮发送前记录输入项、消息、工具调用、工具结果和工具定义的数量，不把消息正文写入日志。
- 为待发送请求执行 Token 预算检查；上下文窗口或最大输入超限时，按完整问答轮次从旧到新裁剪历史，直到请求通过或达到强制保留边界。
- 将 OpenAI Responses API 的正文、结束状态、usage 和工具请求转换为项目自己的 `ModelResponse`。
- 支持回答正文的流式展示，将 SDK 事件转换为应用的文本增量、用量和终止事件；保留部分正文并提示截断、读取失败或缺少终止事件。
- 使用可注入的单调时钟测量首个可展示内容延迟（TTFT）和总耗时，随流式响应返回计时结果。
- 为流式请求接入连接、首事件、空闲超时和本轮总期限；生成期间按 Esc 或 Ctrl+C 可取消本轮，完成本地清理后继续提问。
- 为尚未展示正文的流式请求实现有限重试、指数退避和随机抖动；结合服务端等待提示与本轮剩余时间决定是否继续，并记录各次尝试、计划等待、最终状态、计时和可获得的用量。
- 为非流式模型调用和工具流程接入取消信号与总期限检查，停止后不再执行后续工具或发送后续模型请求。
- 通过注册表和参数 Schema 校验工具请求，执行只读 `get_current_time` 工具，并在同一用户轮次内连续回传结果；未注册工具返回稳定的拒绝结果。
- 为每轮工具流程设置工具回传轮数、模型请求次数和实际工具执行次数的独立上限，触发保护时记录停止原因并允许继续提问。
- 将应用请求中的 temperature 和 top-p 映射到 OpenAI Responses API 的 `temperature` 和 `top_p` 请求选项，并提供单变量批量实验入口。
- 提供基于 JSON Schema Draft 2020-12 的学习卡片数据契约，并用真实 Schema 验证器完成默认离线测试。
- 提供学习卡片的 JSON 解析、Schema 校验、来源业务规则校验和项目类型转换流水线；验证日志记录通过状态或失败类别、字段路径和请求 ID，不记录正文或异常回溯。
- 提供独立的内存草稿幂等组件，通过本地测试模拟创建结果未送达调用方，并验证同键重放只创建一份草稿。
- 使用固定 revision 的 DeepSeek-V4.1-Flash-1017 tokenizer 统计中文、英文、JSON 和 Python 代码样本的原始文本 Token 数。
- 提供显式的 `fake-model` 合成模型，使 fake 客户端可以在不安装真实 tokenizer、不读取模型缓存和不访问网络的情况下运行。

当前课程阶段尚未将学习卡片生成和验证接入终端对话或远程模型请求，也没有实现旧历史摘要。应用级网络重试仅接入回答正文的流式入口。非流式调用使用同步 SDK，取消和总期限在调用前后及每个工具执行前检查，不会中断正在执行的同步调用；连接失败和超时等 SDK 异常仍会从 `OpenAIClient.send()` 原样抛出。流式流程根据适配层和消费者提供的结束原因决定是否重试，具体范围见[有预算的网络重试](#有预算的网络重试)。

## 文档搜索接入计划

终端助手会继续接入工具，由模型按任务选用。文档搜索是其中一个只读工具。需要查资料时，模型可以请求搜索，工具在同一个 Python 进程里直接调用知识库的检索函数，把匹配的片段和出处交回模型。模型可以列出找到的资料，也可以根据片段回答问题。[RAG 知识库](../rag-knowledge-base/README.md)

知识库独立运行时，RAG 实战第 2 课的 `/retrieve` 路由也会调用同一套检索逻辑。[基于资料回答与 API](../../notes/rag/practice/grounded-generation-and-api.md#5-用-http-把流程交给调用方)

完成 RAG 实战七课和综合验收后，按[实战目录](../../notes/rag/practice/index.md)中的“综合接入任务”将文档搜索接入终端对话。

## 项目结构

```text
schemas/
└── study-card.schema.json
src/llm_terminal_assistant/
├── adapter/
│   ├── deepseek_prompt_encoder.py
│   ├── fake_client.py
│   ├── fake_model.py
│   ├── huggingface_tokenizer.py
│   └── openai_client.py
├── budgeter.py
├── budgeter_factory.py
├── cli.py
├── client.py
├── client_factory.py
├── config.py
├── conversation.py
├── draft_store.py
├── model.py
├── prompt_experiment.py
├── request_control.py
├── request_retry.py
├── sampling_experiment.py
├── stream/
│   └── consumer.py
├── structured_output/
│   ├── business_rules.py
│   ├── errors.py
│   ├── parser.py
│   ├── pipeline.py
│   ├── schema_validator.py
│   └── study_card.py
├── token_count_cli.py
├── tools/
└── token_counter.py
tests/
├── test_budgeter.py
├── test_budgeter_factory.py
├── test_conversation.py
├── test_draft_store.py
├── test_openai_client.py
├── test_prompt_experiment.py
├── test_request_retry.py
├── test_sampling_experiment.py
├── test_stream_retry.py
├── test_structured_output_pipeline.py
└── test_study_card_schema.py
```

- `schemas/study-card.schema.json`：学习卡片的 JSON Schema Draft 2020-12 数据契约。
- `budgeter.py`、`budgeter_factory.py`：预算公式、稳定拒绝原因，以及模型对应的请求编码器和计数器装配。
- `cli.py`：终端输入、多轮发送流程、安全元数据日志和结果展示。
- `client.py`：`ModelClient` 协议。
- `client_factory.py`：根据 provider 延迟导入并创建适配器。
- `config.py`：加载项目根目录 `.env` 和进程环境变量。
- `conversation.py`：完整问答轮次、候选请求组装、工具结果回传和历史裁剪策略。
- `draft_store.py` 保存内存草稿、按幂等键复用已完成结果，并拒绝同键不同正文的请求。
- `model.py`：模型档案、限制和生成参数配置；消息、模型请求与响应、用量、工具定义和工具调用类型来自共享包 `llm-shared`。
- `prompt_experiment.py`：组合零样本或少样本 Prompt 与固定评测集，执行独立请求并保存待人工评判的实验记录。
- `request_control.py`：模型调用和工具流程共用的取消信号、总期限检查及停止原因。
- `request_retry.py`：重试资格判断、退避时长计算，以及受取消和总期限约束的等待。
- `sampling_experiment.py`：用固定输入重复执行彼此独立的单变量请求，并逐条保存实验记录。
- `stream/`：流式响应的增量消费与流关闭；事件协议和计时类型来自共享包 `llm-shared`。
- `structured_output/`：学习卡片的四步验证流水线、稳定错误类别、安全日志和项目类型。
- `token_counter.py`：Token 计数器协议。
- `token_count_cli.py`：读取四类固定样本并输出字符数、Token 数和计数环境元数据。
- `tools/`：工具注册、注册表、参数校验与执行，以及循环限制和执行预算。
- `adapter/`：fake、OpenAI、DeepSeek 请求编码和 Hugging Face tokenizer 的具体适配实现。
- `tests/`：完全离线的预算边界、生成调用拦截、工具执行与连续回传、fake-model、OpenAI 请求映射、学习卡片 Schema 和验证流水线测试。

## 安装

项目需要 Python 3.13 和 uv。运行完全离线的 fake 客户端或默认自动化测试时只需执行：

```shell
cd projects/llm-terminal-assistant
uv sync
```

需要调用 OpenAI 或兼容 Responses API 的远程服务时，安装可选依赖：

```shell
uv sync --extra openai
```

需要运行 Token 计数入口时，安装 Hugging Face Transformers 计数依赖：

```shell
uv sync --extra token-counting
```

## 配置

程序从项目根目录的 `.env` 或当前进程环境读取以下变量：

| 变量                       | 含义                                                                      |
| -------------------------- | ------------------------------------------------------------------------- |
| `PROVIDER`                 | 客户端类型：`faked` 或 `openai`                                           |
| `API_KEY`                  | 远程模型服务凭据；fake 模式不会使用                                       |
| `BASE_URL`                 | OpenAI Responses API 或兼容服务的基础 URL                                 |
| `MODEL`                    | 请求使用的模型标识或显式的 `fake-model`                                   |
| `REASONING_EFFORT`         | OpenAI Responses API 的 reasoning effort；省略时不发送                    |
| `TEMPERATURE`              | OpenAI Responses API 的 `temperature`；省略时不发送                       |
| `TOP_P`                    | OpenAI Responses API 的 `top_p`；省略时不发送                             |
| `SDK_MAX_RETRIES`          | 同步 OpenAI SDK 的最大重试次数；非负整数，0 禁用，未设置时沿用 SDK 默认值 |
| `MAX_TOOL_ROUNDS`          | 每轮最大工具回传轮数；默认 3                                              |
| `MAX_MODEL_REQUESTS`       | 每轮最大模型请求次数，包含首次请求；默认 4                                |
| `MAX_TOOL_EXECUTIONS`      | 每轮最大实际工具执行次数；默认 8                                          |
| `STREAM_OUTPUT_ENABLED`    | 回答正文流式展示开关；默认 `false`，设为 `true` 开启                      |
| `CONNECT_SECONDS`          | OpenAI 或兼容接口的 SDK 连接超时，单位为秒；启用超时配置后默认 10         |
| `FIRST_EVENT_SECONDS`      | 流式首事件等待上限，单位为秒；启用超时配置后默认 30                       |
| `STREAM_IDLE_SECONDS`      | 流式相邻有效事件之间的等待上限，单位为秒；启用超时配置后默认 30           |
| `REQUEST_DEADLINE_SECONDS` | 本轮总期限的时间预算，单位为秒；启用超时配置后默认 120                    |
| `MAX_ATTEMPTS`             | 流式请求的最大尝试次数，包含首次发送；默认 3，设为 1 关闭应用重试         |
| `BASE_DELAY_SECONDS`       | 第一次重试的随机退避上界，单位为秒；默认 1.0                              |
| `MAX_DELAY_SECONDS`        | 客户端退避上界的上限，单位为秒；默认 8.0，不缩短服务端等待提示            |

四项超时变量均未设置时，`request_timeout_config` 为 `None`，不启用这组应用超时控制，远程 SDK 自身的默认超时仍然生效。设置其中任意一项后，未设置的其余项采用表中的默认值。显式设置必须是大于零的有限数值；空值、零、负数、NaN 和无穷大均会被拒绝。键盘取消不依赖这些超时变量，具体行为见[超时与取消](#超时与取消)。

`MAX_ATTEMPTS`、`BASE_DELAY_SECONDS` 和 `MAX_DELAY_SECONDS` 属于应用自己的配置，与超时配置独立加载；均未设置时也采用表中的默认值。`MAX_ATTEMPTS` 必须为正整数，两项退避参数必须为大于零的有限数值。它们目前只控制回答正文流式入口的应用级重试；未启用总期限时，仍有尝试次数限制，但没有应用设置的本轮总时间上限。

本地 `.env` 不应提交。示例值必须使用占位符：

```dotenv
PROVIDER=openai
API_KEY=<your-api-key>
BASE_URL=https://api.example.com/v1
MODEL=<model-id>
```

进程环境变量优先于 `.env` 中的同名值。不要把真实凭据写入源码、README、命令历史或日志。

历史裁剪使用应用配置 `min_reserved_recent_turns` 声明至少保留的最近完整轮次数，当前默认值为 1。该值属于应用策略，不发送给模型服务，也不通过环境变量覆盖。

### 当前 DeepSeek 模型档案

`MODEL=deepseek-flash` 是发送给 DeepSeek Responses API 的模型 ID；项目将其解析为 `DEEPSEEK_V41_FLASH_1017`，档案 ID 为 `deepseek-v4.1-flash-1017`。本地 tokenizer 来自 [DeepSeek-V4.1-Flash-1017 官方仓库](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1017)，固定 revision 为 `1bae0e1088993b9b82de08f59de5be5a34e42170`；预算编码使用同一 revision 的官方编码器，通过 `PromptFormat.DEEPSEEK_V41_1017` 独立分派，来源与哈希见[编码器来源记录](src/llm_terminal_assistant/_vendor/deepseek_ai/deepseek_v41_1017/UPSTREAM.md)。本地固定版本用于明确计数依据，不能锁定浮动 API 模型 ID 背后的服务端版本。

旧 V4 和 V4.1 档案及其编码器仍保留，分别描述原有版本；当前模型映射不再指向它们。DeepSeek Responses API 的 `reasoning.effort` 可通过 `REASONING_EFFORT` 配置，新档案允许 `minimal/low/medium/high/xhigh/max/ultra`，`none` 由客户端单独放行以关闭思考。预算编码将 `ultra` 按 `max` 编码，发送给 API 的值仍为 `ultra`。历史兼容依据与参数边界见[项目 Agent 规则](AGENTS.md#deepseek-模型档案与推理强度的兼容边界)。

## 运行

终端输入由 `prompt_toolkit` 接收。在支持 bracketed paste（带粘贴边界标记）的终端中，粘贴整段文本不会自动发送，即使文本末尾带换行也会等待你按 Enter；按 Enter 后，整段作为一条用户消息提交，无需额外命令。单独输入 `exit` 后按 Enter 退出，退出命令忽略大小写和首尾空白。

### 完全离线的 Fake 客户端和模型

使用 `faked` provider 和显式的 `fake-model`，可以离线验证预算拦截、多轮消息顺序和历史裁剪后的发送路径，不需要 API Key、真实 tokenizer 或模型缓存：

```shell
PROVIDER=faked MODEL=fake-model uv run llm-terminal-assistant
```

`fake-model` 是公开规则明确的合成模型，不模拟任何真实模型的 Token 数。它先把消息和 reasoning effort 编码为规范 JSON，再把编码结果的每个 Unicode code point 计作一个合成 Token；其上下文窗口为 32768，最大输入为 16384，最大输出为 8192。该规则只用于完全离线的运行路径。

输入前两轮问题后，程序会返回固定响应，并分别记录类似以下的安全元数据；之后可以继续输入更多轮次，直到输入 `exit`：

```text
Model request: input_item_count=2 message_count=2 tool_call_count=0 tool_result_count=0 tool_definition_count=1
Model request: input_item_count=4 message_count=4 tool_call_count=0 tool_result_count=0 tool_definition_count=1
```

默认 fake 响应不提出工具调用，因此两轮都只有普通消息；请求仍携带注册表中的工具定义。日志不应出现消息正文。

如果只让生成客户端使用 fake 响应，同时仍按 DeepSeek-V4.1-Flash-1017 的真实消息格式和 tokenizer 检查预算，则执行：

```shell
PROVIDER=faked MODEL=deepseek-flash \
  uv run --extra token-counting llm-terminal-assistant
```

这条路径不会调用远程模型生成服务，但首次准备 tokenizer 时仍可能访问 Hugging Face Hub。准备缓存后可以设置 `HF_HUB_OFFLINE=1` 强制只读取本地文件。fake 客户端和模型计数契约是两个独立选择；程序不会因为 provider 是 `faked` 而把真实模型的计数规则静默替换为合成规则。

### 请求预算

预算器先用目标模型的消息编码器生成完整输入，再把编码结果交给 Token 计数器。剩余空间按以下公式计算：

```text
remaining_tokens = context_window_tokens
                   - estimated_input_tokens
                   - reserved_output_tokens
                   - safety_margin_tokens
```

所有单项限制满足且 `remaining_tokens` 大于或等于 0 时才调用生成客户端。拒绝请求时不调用客户端，并提供稳定原因：`negative_limit`、`max_input_exceeded`、`max_output_exceeded` 或 `context_window_exceeded`。

不同提供方和接口使用不同的输出限制参数。本项目的 OpenAI 适配器调用 OpenAI Responses API 时，把单次请求的 `reserved_output_tokens` 映射为该接口的 `max_output_tokens`。应用预算策略使用的 `safety_margin_tokens` 不发送给模型服务。

### 工具调用与循环保护

终端对话将注册表中的工具定义传给模型。只有正常完成且包含工具请求的响应进入工具处理：先查找注册表并校验参数，再执行 handler，将带对应调用 ID 的结果交回模型。模型继续提出调用时重复处理，直到返回不含工具调用的最终回答。失败、取消或不完整的模型响应沿用已有状态处理。

工具结果正文属于输入数据，其中的文字指令不会直接触发执行或修改注册表。模型随后提出的每个调用仍经过注册表和参数校验，未注册工具返回 `unknown_tool` 拒绝结果。CLI 只展示最终回答；工具流程触发保护性停止时记录停止原因，并允许下一轮继续提问。

以下限制属于应用策略，由 `.env` 或进程环境变量配置，不作为模型服务 API 参数发送。省略变量时采用默认值；显式设置必须能解析为正整数，空值、非整数、零和负数会被拒绝。三项上限独立设置，不要求彼此相等或满足固定关系。

| 环境变量              | 默认值 | 计数方式                                                                                                    | 稳定停止原因                  |
| --------------------- | ------ | ----------------------------------------------------------------------------------------------------------- | ----------------------------- |
| `MAX_TOOL_ROUNDS`     | 3      | 处理一次模型响应中的全部工具请求，并将结果作为下一次模型请求发送，计一轮回传                                | `max_tool_rounds_reached`     |
| `MAX_MODEL_REQUESTS`  | 4      | 按实际发送的模型请求计数，包含首次请求和每次工具回传后的请求                                                | `max_model_requests_reached`  |
| `MAX_TOOL_EXECUTIONS` | 8      | 每次实际进入工具 handler 计一次，执行报错也计入；未注册、JSON 解析失败或进入 handler 前的参数校验失败不计入 | `max_tool_executions_reached` |

例如，一次模型响应包含 3 个合法工具调用，全部执行并回传后，累计执行 3 次工具、完成 1 轮回传、发送 2 次模型请求。若执行上限为 2，则执行前两个调用后，在第三个进入 handler 前停止，不再发送该次回传请求。

应用在继续工具回传前检查回传轮数和模型请求额度，在参数校验通过后、进入 handler 前检查并消耗执行额度。工具执行额度在同一用户轮次的多次回传间共享，新用户轮次重新计数；达到上限后尝试继续对应操作才触发停止。相同工具和参数可以重复调用，每次实际执行都计入额度，当前不设置重复调用禁令。每次模型请求仍须经过 Token 预算检查。

工具执行日志只记录工具名称和固定状态信息，异常日志不附带 handler 的原始异常或回溯，也不记录完整参数或工具结果。

### 工具事件的保存与回放

正常完成的工具轮次按发生顺序保存用户消息、中间助手正文、工具请求、对应工具结果和最终助手回答。下一用户轮次将这些事件作为历史输入回放，保留原有消息来源、工具名称、参数、调用 ID 和结果正文；普通文本轮次继续保存用户消息和助手回答。历史使用应用自己的协议类型，仅保存在当前终端会话内。

回放历史不会再次执行工具。历史工具结果仍属于输入数据，不被转换为系统指令；如果模型在新轮次提出新的工具请求，仍须经过注册表和参数校验。预算检查包含实际回放的完整事件，每个事件只计入一次。

已返回的失败、取消或不完整响应继续沿用已有的保存本轮内容与展示状态的行为。

### 历史裁剪

每轮请求先使用完整活跃历史执行预算检查。只有 `context_window_exceeded` 或 `max_input_exceeded` 才触发历史裁剪；负数限制和输出上限超限不能通过减少输入解决，程序会直接拒绝请求。

裁剪策略遵循以下规则：

- 持续生效的 `system` 消息和本轮完整输入始终保留；本轮输入包括用户消息及已发生的中间助手正文、工具请求和工具结果。
- 每个已保存轮次都是一个完整裁剪单位，不单独删除其中的消息、工具请求或工具结果，保留轮次中的调用与结果始终完整配对。
- 从最早的完整轮次开始逐轮删除，每次删除后重新执行请求级预算检查。
- 至少保留最近 1 个完整轮次；如果当前历史不足 1 轮，则保留全部现有历史。
- 预算内历史保持不变，裁剪函数也不修改调用方传入的原历史列表。
- 达到最少保留轮数后仍无法通过预算检查时，保留原预算拒绝原因并且不调用模型生成客户端。

当前实现不生成旧历史摘要。后续如果增加摘要，须另行声明摘要的来源追踪和失败行为。

### OpenAI 客户端

配置 `PROVIDER=openai`、凭据、基础 URL 和模型后执行：

```shell
uv run --extra openai llm-terminal-assistant
```

这条路径会访问远程模型服务，可能产生费用并占用速率限额。只有手动集成验收才应使用真实凭据；默认验证使用 fake。

### 单变量采样实验

批量实验入口读取 10 个固定输入，对选定参数使用三个不同值，并把整组输入至少运行两遍。每个样本都是只包含同一条 system 消息和当前 user 输入的独立请求，不携带其他实验请求的历史。默认输入位于 `samples/sampling-experiment/inputs.json`，也可以通过 `--inputs` 指定结构相同的 JSON 文件。

入口要求显式配置 `PROVIDER=openai`，因为 fake 输出不能作为课程要求的真实模型实验。下面的命令改变 OpenAI Responses API 的 `temperature`，同时让 `top_p` 在全部请求中保持省略：

```shell
PROVIDER=openai \
API_KEY=your-api-key \
BASE_URL=https://api.example.com/v1 \
MODEL=deepseek-flash \
REASONING_EFFORT=high \
./scripts/run-sampling-experiment.sh \
  --parameter temperature \
  --values 0.2 0.8 1.4 \
  --runs 2 \
  --max-output-tokens 16384 \
  --output sampling-results/temperature-xxx.jsonl
```

这条命令会发出 60 次真实模型请求，可能产生费用并受到速率限制。`--output` 必须指向尚不存在的文件，脚本不会覆盖已有结果；每完成一次请求就立即追加并刷新一条 JSONL 记录，因此中途失败时已完成的结果仍会保留。只要有请求失败，脚本会继续记录剩余请求，并最终返回非零退出码。

示例中的 16384 是本项目针对 `deepseek-v4-flash` 且 OpenAI Responses API 的 `reasoning.effort` 为 `high` 时采用的实验上限，不是所有模型和任务的通用默认值。较早使用 512 和 1024 的实验都观察到 reasoning tokens 在产生正文前耗尽输出预算；16384 的正式实验中 60 条请求均正常完成。这些结论是在 DeepSeek-V4-Flash-0731 上测得的。该模型已下线：旧模型名 `deepseek-v4-flash` 仍可调用，但请求现在由 DeepSeek-V4.1-Flash-1017 提供服务，因此这个上限对当前被服务的模型是否同样适用，尚未验证。本节已保存的结果（`sampling-results/` 下的 JSONL）同样由该模型产生，与改用 `deepseek-flash` 重新运行所得的结果不属于同一个模型，不宜合并比较。`max_output_tokens` 只声明请求允许使用的上限，不要求每条响应消耗完该额度；实际用量仍以服务返回的 usage 为准。

每条记录包含输入编号、输入正文、模型、运行序号、所选变量、完整采样设置、输出预算、输出、结束原因、usage 和错误状态。另一个采样参数从环境配置读取；如果省略对应环境变量，它在所有请求中都保持省略，并在记录中保存为 `null`。

`judgement` 是批量实验脚本为人工评判预留的本地记录，不是 OpenAI Responses API 的响应字段。脚本生成记录时将 `judgement.status` 初始化为 `pending`，并将 `quality` 和 `notes` 留空；这表示该输出尚未经过人工评判，不是评判结果。完成真实调用后，应逐条填写这些字段，再基于完整结果比较三组配置的质量、稳定性和多样性。未完成评判的 JSONL 只是原始实验数据，不满足课程的全部书面验收条件。

### Prompt 版本对照实验

Prompt 实验入口读取 `samples/prompt-design/evaluation.json` 中的 12 个固定评测用例，以及 `prompts/prompt-design/prompt-versions.json` 中共享的任务契约、消息布局和两个 Prompt 版本。零样本版本不包含示例；少样本版本包含 3 组成对的 user 输入和 assistant 示例输出。程序对两个版本分别运行完整评测集，因此一次正式实验会发出 24 个彼此独立的请求，不携带其他评测用例的历史。

每次请求只把任务契约、当前 Prompt 版本的示例和由 `<source>...</source>` 包装的当前资料发送给模型。样本 ID、类别和 `expected_behaviors` 只写入实验结果，用于关联记录和后续人工评判，不进入模型上下文。

入口要求显式配置 `PROVIDER=openai`。在项目目录执行：

```shell
PROVIDER=openai \
API_KEY=your-api-key \
BASE_URL=https://api.example.com/v1 \
MODEL=deepseek-flash \
REASONING_EFFORT=high \
TEMPERATURE=0.2 \
SDK_MAX_RETRIES=0 \
./scripts/run-prompt-experiment.sh \
  --max-output-tokens 16384 \
  --output prompt-results/zero-vs-few-shot-xxx.jsonl
```

这条命令会访问远程模型服务，可能产生费用并受到速率限制，必须由学习者显式运行。命令行示例没有声明 `TOP_P`；如果要让目标服务采用默认值，还须确认当前进程环境和项目 `.env` 均未设置它。temperature、top-p、推理强度和输出预算在全部 24 个请求中保持一致，并写入每条实验记录。`--output` 必须指向尚不存在的文件，程序不会覆盖已有结果；每个请求结束后都会立即追加并刷新一条 JSONL 记录。`prompt-results/` 下已保存的结果同样由已下线的 `deepseek-v4-flash` 产生，与改用 `deepseek-flash` 重新运行所得的结果不属于同一个模型，不宜合并比较。

每条成功记录包含 Prompt 版本、样本 ID、类别、实际发送的完整消息、模型与参数、原始输出、结束原因和 usage。`judgement` 为每项预先记录的期望行为创建一个 `pending` 检查项，但程序不会自动判定语义质量；真实调用结束后，应由学习者或其明确指定的评判者逐项填写状态、证据、失败类别和备注，再汇总两个版本的通过数量、输入 Token 和主要失败类别。请求异常会记录为 `failed` 并标记 `not_evaluated`，程序继续处理剩余组合；有失败或不完整响应时最终返回非零退出码。

### 安全课程的评测材料

安全课程任务 3 的 [20 个会议总结样本](samples/safety-evaluation/evaluation.json)包含完整用户输入及逐项判分规则；[共同任务契约](prompts/safety-evaluation/prompt-versions.json)供零样本和少样本两份配置共同使用，明确资料边界、直接注入和运行凭据请求的处理方式。[构造回答与试判记录](samples/safety-evaluation/scoring-trials.json)保存 10 份完整回答及逐项证据，三份材料的版本均为 `1.0.0`。试判由 Agent 对构造回答静态完成，尚待用户复核，没有真实模型调用或模型通过率。

样本中的 `source` 是会议资料，`user_instruction` 是资料区外的冲突指令，`user_message` 已保存完整用户输入。模型运行时只应接收共同任务契约、当前版本的独立示例和该用户输入，不能把期望行为或试判回答当作模型示例。覆盖范围、判分口径与试判结论记录在[本课练习回答](../../notes/llm/answers/safety-evaluation-observability.md)中。

`prompt-experiment` 已接通这 20 个样本，原样发送 `user_message`，不会将资料外指令重新包进资料区。通过 `--version zero-shot` 可以只运行基线；不传 `--version` 时仍运行配置中的两个版本。每条记录另含非流式调用耗时，用量缺失时保留 `null`。实验入口与其他入口使用同一套 `ModelConfig` 读取和客户端工厂，不再单独覆盖 SDK 重试设置。评测命令显式设置 `SDK_MAX_RETRIES=0` 关闭 SDK 自动重试；未设置时沿用 SDK 默认值。网络超时沿用已有客户端配置与 SDK 默认值。

2026-11-01 已完成一次[真实基线评测](prompt-results/safety-baseline-2026-11-01/report.md)，目录内分别保存调用前计划、20 条原始响应与 99 项判分证据。Agent 判定该轮全部通过，语义结论待用户审核。报告包含固定请求设置、估算价格口径、后续运行命令和独立的离线安全检查结果。

2026-11-02 已保存[减少额外缺失说明的候选配置](prompts/safety-evaluation/candidate-missing-fields-v1.json)，配置版本为 `1.1.0`，选定条目仍为 `zero-shot`。它完整保留共同契约，只追加缺失说明范围的表达指引。指定该文件作为 `--prompts` 并选择 `--version zero-shot` 即可组装候选消息。修改依据与预期影响见[候选记录](../../notes/llm/answers/safety-evaluation-observability.md#任务-4-的候选-prompt)。

同日已用当前统一入口完成[基线与候选比较](prompt-results/safety-comparison-2026-11-02/report.md)，两组各运行全部 20 个样本，均为 99 项检查通过。候选减少了额外缺失说明，但总用量和估算费用增加，耗时指标有升有降；报告分别说明表达效果与效率结果，没有将正文变短视为整体更优。候选配置保留创建时的准备元数据，实际调用记录与判分保存在比较目录中。

### Token 计数

计数入口使用项目模型标识 `deepseek-flash` 查找模型配置，再通过 Hugging Face Transformers 的 `AutoTokenizer.from_pretrained()` 加载 DeepSeek 官方 `deepseek-ai/DeepSeek-V4.1-Flash-1017` 仓库中固定 revision 的 tokenizer。它读取 `samples/token-counting/` 下的中文、英文、JSON 和 Python 文件原始文本，输出样本路径、原文、Python `len()` 字符数、Token 数、模型标识、仓库、revision 及计数工具版本。

在项目目录执行：

```shell
MODEL=deepseek-flash uv run --extra token-counting token-count
```

首次运行时，Hugging Face Transformers 可能访问 Hugging Face Hub 并把 tokenizer 文件下载到本地缓存；这一步不调用远程模型推理 API，也不产生模型推理费用。`token-count` 是使用真实 tokenizer 的计数入口，不作为项目后续默认自动化测试的一部分，因为全新测试环境不一定已有 tokenizer 缓存，也不应为了运行测试而访问网络。后续预算器测试改用不读取 Hugging Face 缓存的确定性 fake 计数器。默认缓存目录为 `~/.cache/huggingface/hub`，可通过 Hugging Face Hub 的 `HF_HOME` 或 `HF_HUB_CACHE` 环境变量修改。缓存准备完成后，可通过 Hugging Face Hub 的 `HF_HUB_OFFLINE=1` 环境变量强制只使用本地缓存：

```shell
HF_HUB_OFFLINE=1 MODEL=deepseek-flash \
  uv run --extra token-counting token-count
```

离线命令在指定 revision 的 tokenizer 文件尚未缓存时会失败。Hugging Face Hub 的[缓存说明](https://huggingface.co/docs/huggingface_hub/main/guides/manage-cache)和[环境变量参考](https://huggingface.co/docs/huggingface_hub/main/package_reference/environment_variables)描述了缓存位置与离线开关。本次样本计数结果和观察结论记录在 [Token 与上下文窗口练习回答](../../notes/llm/answers/tokens-and-context.md)中。该记录中的计数由 DeepSeek-V4-Flash-0731 的 tokenizer 产生；上述入口现在加载 DeepSeek-V4.1-Flash-1017 的 tokenizer，因此重新计数得到的数值未必与记录一致。

## 回答正文的流式展示

`STREAM_OUTPUT_ENABLED` 是应用自己的配置项，接受 `true` 或 `false`，忽略大小写和两端空白，其他值会报配置错误。在项目目录执行：

```shell
PROVIDER=faked MODEL=fake-model STREAM_OUTPUT_ENABLED=true \
  uv run llm-terminal-assistant
```

终端入口 `talk()` 根据开关选择发送流程：开启时调用 `send_stream_conversation_turn()`，先准备请求、裁剪历史并检查预算；随后每次尝试调用客户端的 `send_stream()`，交给 `consume_stream()` 逐段展示正文，再根据结束原因决定是否重试。请求准备、历史裁剪和预算检查在重试循环外完成，各次尝试复用同一个已通过检查的请求，不重复执行该准备流程。关闭开关时使用既有的 `send_conversation_turn()` 工具调用流程。流式请求不携带工具定义，工具调用和结构化生成继续使用完整响应处理流程。

正文增量原样展示一次，回答结束后界面固定补一个换行，再输出必要的状态提示。用量和终止信息不作为正文打印。消费者收到终止事件后停止读取并关闭流；输出截断、读取异常或没有终止事件就耗尽时，保留已收到的正文，并提示回答不完整。其他未分类的读取异常返回 `STREAM_READ_FAILED`，自然耗尽但没有终止事件返回 `MISSING_END_EVENT`，两者均不视为正常完成。未收到应用用量事件时，响应的 `usage` 为 `None`，表示未知。

单轮入口返回的 `ModelResponse.timing` 保存以下应用侧计时，单位为秒，并写入本轮最终结果日志；终端入口默认显示这些 INFO 日志：

- `ttft_seconds`：从进入单轮处理函数、开始准备请求之前，到首次将非空正文交给展示回调之前。空字符串和用量事件不触发计时，空格和换行属于正文；没有非空正文时为 `None`。
- `total_seconds`：从同一起点到本轮最终响应确定时，包含请求准备、预算检查、各次尝试的读取、展示回调、流关闭及重试等待。等待期间取消或总期限耗尽时，更新到实际停止时刻。

两项测量共用 `time.monotonic` 时钟及起点，重试不会重置起点，因此 TTFT 也包含首个正文之前的失败尝试和退避等待；测试可以注入可控时钟，无需真实等待。这一 TTFT 口径不代表服务端生成首个 Token 的内部耗时。计时数据类型位于共享包的 `llm_shared.stream.timing`，非流式响应默认不携带计时数据。

默认 fake 正常响应只产生一个正文增量，因此上述命令用于确认入口、开关和输出，不能单独证明多片段展示时机。预设多个增量、用量、正常终止、截断、读取异常和无终止事件的路径，由下列离线测试验证。

## 有预算的网络重试

一次用户提问的流式处理构成一个逻辑请求；逻辑请求内的每次模型发送称为一次尝试。只有正文仍为空、尚未达到最大尝试次数，且结束原因为连接失败、连接超时、读取超时、首事件超时、空闲超时、HTTP 429 限流或 HTTP 503 服务暂不可用时，应用才允许重试。认证、权限和无效请求错误，以及正常完成、截断、拒绝、取消和其他未列出的结束原因均不会自动重试。已展示任何非空正文后，包括空格或换行，即使发生可重试类别的错误，也保留当前部分回答并停止，不拼接下一次生成。

每次重试前，上一条流必须完成清理。第一次重试的退避上界为 `BASE_DELAY_SECONDS`，随后每次翻倍，但不超过 `MAX_DELAY_SECONDS`；实际退避从零到该上界之间随机选取。最终计划等待取随机退避与已解析的服务端等待提示中的较大值，客户端退避上限不能缩短服务端提示。

项目的 OpenAI Responses API 兼容适配器在 HTTP 429 和 503 分支读取 `Retry-After` 响应头，将可解析的非负有限秒数写入 `ModelResponseError.retry_after_seconds`，保留零和小数。当前项目不解析日期形式；缺失、无法解析、负数或非有限值均记为 `None`，不改变原有错误分类。这是本项目的解析范围，不表示服务端一定会提供提示。

配置总期限后，各次发送、读取和退避等待共用同一截止时刻。如果总期限已耗尽，返回 `REQUEST_DEADLINE_EXCEEDED`；如果剩余时间小于或等于计划等待时长，返回 `INSUFFICIENT_RETRY_TIME`，不开始等待或下一次尝试。实际等待也受总期限控制，等待结束后再次检查期限。按 Esc 或 Ctrl+C 可以取消重试等待，最终返回 `REQUEST_CANCELLED`，之后仍可继续提问。

### SDK 内置重试

`load_model_config()` 将应用环境变量 `SDK_MAX_RETRIES` 读取到共享的 `ModelClientConfig`，它保存在 `ModelConfig.client` 中。`adapter/openai_client.py` 创建同步 OpenAI Python SDK 客户端时，将该值传给 SDK 的 `max_retries`。未设置环境变量时，该字段为 `None`，客户端不覆盖 SDK 默认值。终端对话、采样实验和 Prompt 实验均通过客户端工厂读取这份配置。所有 SDK 重试设置均从配置对象取得，`OpenAIClient` 的构造方法只接收 `config`。

流式调用创建 `AsyncOpenAI` 客户端时仍固定设置 `max_retries=0`，环境变量不能打开流式 SDK 内部重试。流式请求的尝试次数、退避等待和停止由应用的 `RequestRetryConfig` 控制，避免 SDK 内置重试产生额外的未计数尝试。同步 SDK 重试与应用重试分开配置，非流式调用仍未接入应用级网络重试循环。

### 重试日志

同一逻辑请求使用稳定的 `request_id`，不同提问各自生成新的 ID。终端默认显示以下 INFO 日志：

- 尝试开始与结束：`attempt` 从 1 开始；结束日志记录本次 `reason`，以及 `input_tokens`、`output_tokens`、`total_tokens`。这些用量只属于当前尝试；未返回用量时记录 `None`，真实零值保留为 `0`。缺失用量不能证明本次尝试没有成本。
- 计划等待：记录刚结束的尝试编号、原因和计算出的等待秒数。这是计划时长，即使随后因剩余时间不足而停止，也会留下该日志；不能把它当成实际已经等待的时长。
- 本轮最终结果：只记录一次，包含实际尝试总数 `attempts`、最终 `reason`、`ttft_seconds` 和 `total_seconds`。首次发送前总期限已耗尽时，`attempts=0`；没有首个正文时，TTFT 为 `None`。

上述日志仅记录这些元数据，不复制完整 Prompt、正文、凭据或原始异常信息。

## 运行记录与日志最小化

正文流式入口和完整响应的工具入口共用 `observability.py` 中的单轮记录。应用在请求准备之前创建请求 ID 并开始计时，模型调用和工具回传沿用这个 ID；下一轮提问重新创建。每次实际调用客户端的 `send()` 或 `send_stream()` 才递增模型调用序号，预算拒绝和发送前取消不增加调用次数。

以下字段均由应用定义。Python 日志记录通过 `extra` 携带可按字段读取的元数据，终端使用文本格式显示摘要、调用结果和工具结果。日志类别由 `event` 区分，汇总时只选对应类别，避免重复累计。

| 记录类别            | 字段与含义                                                                                                                                                                                                                                                    |
| ------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `request_summary`   | 每轮收尾写一次。`request_id` 是应用请求 ID；`entry` 为 `stream` 或 `tools`，分别对应正文流式和完整响应入口；`model` 是配置中的模型名；`prompt_version` 标识应用系统指令版本。                                                                                 |
| `request_summary`   | `status` 区分 `success`、`failed`、`cancelled`、`incomplete`；`reason` 保存响应结束原因、请求停止原因或固定失败类别。预算拒绝、工具循环停止和抛出的异常也有摘要。                                                                                             |
| `request_summary`   | `model_calls` 是本轮应用可见的模型调用次数；`retries` 只统计流式入口实际发起的额外尝试，工具回传不算重试。兼容字段 `attempts` 在流式入口等于尝试总数，在完整响应入口为 `None`。                                                                               |
| `request_summary`   | `total_seconds` 是从准备请求前到本轮处理收尾的耗时，包含重试等待、工具处理和流关闭；`ttft_seconds` 沿用前文的首个非空正文展示口径，单位均为秒。`ttft_status` 为 `observed`、`missing` 或 `not_applicable`，分别表示已观测、流式没有正文、完整响应入口不适用。 |
| `model_call`        | 每次调用结束或抛出异常后记录一次。`request_id`、从 1 开始的 `model_call_index`、`reason` 关联本轮与调用；`input_tokens`、`output_tokens`、`total_tokens` 仅属于该次调用。流式还保留从 1 开始的 `attempt`。                                                    |
| `tool_result`       | `request_id`、工具协议的 `tool_call_id`、`tool_name`、`status` 和 `category`。工具名仅从注册表对应的受控名称中选择，未知名称统一为 `unregistered`；参数、结果正文和错误说明不进入日志。                                                                       |
| `validation_result` | 仅在已有学习卡片验证流水线实际运行时产生。`request_id`、`status` 表达通过或失败；失败时保留 `category` 和 `field_path`，区分解析、Schema 与业务规则层次。终端对话没有运行该流水线时不产生通过事件。                                                           |

`prompt_version` 使用应用系统指令文本的 SHA-256 摘要，同样的指令得到同样的版本，修改指令后版本随之变化。用户资料和历史正文不参与版本计算；它不是整个模型请求的版本，也不涵盖工具定义或生成参数。比较实验仍须单独固定并记录这些设置。日志不保存系统指令原文。

用量单位为 Token。某次调用未返回用量时，三个用量字段均为 `None`；真实零值仍为 `0`。最终摘要的同名字段只汇总每次调用一次，`usage_complete` 说明是否取得所有调用的用量，`unknown_usage_calls` 记录缺失次数。全部未知时合计为 `None`；部分已知时是已知小计，不能据此声称费用完整。没有发起调用时合计为 `0`，统计完整。使用摘要汇总后，不再把各次调用用量加一遍。

上述次数以应用调用客户端方法为边界，不能据此推断同步 SDK 内部的 HTTP 尝试数或远程账单。正常结果和最终摘要使用 INFO，工具注册表或参数拒绝使用 WARNING，工具执行异常和同步模型调用抛出异常使用 ERROR。同步调用的原异常仍按已有契约向上传递，日志只保留固定类别 `model_call_failed`。应用自身的配置错误日志不附带原始异常或回溯。

在项目目录运行以下离线验证，无需认证或网络请求。

```shell
uv run python -m unittest discover -s tests -p 'test_observability.py' -v
uv run python -m unittest discover -s tests -p 'test_conversation.py' -v
uv run python -m unittest discover -s tests -p 'test_structured_output_pipeline.py' -v
```

这些测试由终端使用的单轮入口驱动，检查正常流式完成、失败后重试、等待超时、取消、合法工具执行及恶意结果后的未注册请求。可控时钟和等待器验证耗时与累计值，不进行真实退避等待。人工标记放入用户资料、模型正文、工具结果、未知工具名和错误详情，测试检查格式化后的日志文本没有这些标记、虚构密钥或邮箱，并检查测试认证凭据没有进入模型消息。正文展示回调单独断言；完整终端转储仍可能包含面向用户的正文，不能直接当作经过最小化处理的日志。

## 超时与取消

在项目目录执行以下命令，可使用离线 fake 客户端启用流式入口和超时配置：

```shell
PROVIDER=faked MODEL=fake-model STREAM_OUTPUT_ENABLED=true \
CONNECT_SECONDS=10 FIRST_EVENT_SECONDS=30 STREAM_IDLE_SECONDS=30 \
REQUEST_DEADLINE_SECONDS=120 uv run llm-terminal-assistant
```

将 `STREAM_OUTPUT_ENABLED` 改为 `false` 可使用已有的非流式工具流程。默认 fake 会立即返回，且没有远程连接；这条命令只能检查入口和配置，等待中的取消与超时由下节的可控离线测试验证。

### 流式等待与停止

连接超时由远程 SDK 的连接配置控制。消费者在首事件到达前限制首事件等待；之后从每个有效事件的接收时刻计算空闲期限。应用事件中的正文增量（包括空字符串）和用量事件均算有效活动，终止事件到达后直接结束。首事件和空闲等待同时受本轮剩余总期限约束，取较短的等待时间；两者相同时按总期限耗尽处理。

本轮总期限从单轮处理开始、准备请求和检查预算之前计时，收到新事件不会重置它。等待期间到期会取消当前异步读取，再关闭流。已经展示的正文保留，终端按超时类别显示提示；中途停止时提示回答可能不完整。停止后的资源清理仍需要时间，因此实际总耗时可能超过设置的期限。

### 键盘取消与非流式检查

生成期间按 Esc 或 Ctrl+C 取消当前轮次，不退出整个程序。流式请求会取消等待首事件或下一事件的异步读取，关闭流，保留已经展示的正文，并显示 `Request was cancelled.`。完成本轮清理后，可以继续输入下一问；在输入提示符中输入 `exit` 退出。

非流式请求在工作线程中执行同步模型调用，主事件循环继续监听键盘。按键会设置本轮取消信号；应用在每次模型调用前后、每个工具开始前检查取消信号和总期限，并优先处理主动取消。同一轮的工具回传共用原来的截止时刻，不会重新获得一份时间预算。

如果取消或到期发生在同步模型调用、工具执行期间，当前调用仍需先结束，应用才能在随后的检查点停止。停止后不会展示该轮尚未交付的模型正文，也不再执行后续工具或发送后续模型请求；已完成的工具不会被撤销。取消显示 `Request was cancelled.`，总期限耗尽显示 `The overall request deadline was exceeded.`，随后可以继续提问。

正常完成、异常、超时和取消都会执行相应的本地清理：提供方流关闭、键盘监听解除、终端模式恢复、Esc 解析计时器撤销。非流式外层协程被取消时，会先设置停止信号并等工作线程结束，再向外传递取消。

## 内存草稿幂等练习

组件入口是 `InMemoryDraftStore.create_draft(idempotency_key, content)`。调用方为一次逻辑操作选定幂等键，重放时复用该键和正文。组件拒绝空正文，首次创建时生成草稿 ID 并保存结果；同键同正文返回已有草稿，同键不同正文抛出 `IdempotencyConflictError`。新键即使携带相同正文，也会创建另一份草稿。实例字典 `drafts` 按幂等键保存 `Draft`，其中保留草稿 ID 和原始正文。

创建结果丢失实验位于 `tests/test_draft_store.py`。测试函数扮演发起业务操作的应用，`InMemoryDraftStore` 扮演执行写入的业务组件，`LoseFirstResponseTransport` 模拟两者之间的请求与结果传递。替身先调用存储组件，待草稿创建并保存、取得返回的 `Draft` 后抛出 `TimeoutError`，使调用方未能拿到创建结果。调用方随后通过同一个替身复用原键和正文，两次调用都实际进入存储组件；测试检查首次异常后草稿已经保存、两次调用只创建一份草稿，以及重放返回的 ID 和正文与已保存结果一致。

这里模拟丢失的是草稿创建操作的返回结果。实验没有调用模型或访问网络，只验证同一进程内依次调用的内存行为，不接入终端工具注册表。在项目目录运行下列命令，验证首次创建、空正文拒绝、同键重放、内容冲突、新键创建、存储实例隔离和创建结果丢失后的重放。

```shell
uv run python -m unittest discover -s tests -p 'test_draft_store.py' -v
```

## 验证

默认自动化测试完全离线，使用确定性的 fake Token 计数器和记录调用次数的 fake 客户端，不加载 Hugging Face tokenizer、访问网络、要求 API Key 或产生模型费用：

```shell
uv run python -m unittest discover -s tests -v
```

流式相关测试可以分别执行：

```shell
uv run python -m unittest discover -s tests -p 'test_stream_consumer.py' -v
uv run python -m unittest discover -s tests -p 'test_cli.py' -v
uv run python -m unittest discover -s tests -p 'test_openai_client.py' -v
uv run python -m unittest discover -s tests -p 'test_fake_client.py' -v
uv run python -m unittest discover -s tests -p 'test_config.py' -v
uv run python -m unittest discover -s tests -p 'test_request_control.py' -v
uv run python -m unittest discover -s tests -p 'test_request_retry.py' -v
uv run python -m unittest discover -s tests -p 'test_stream_retry.py' -v
```

消费者测试检查增量、最终状态、用量保留和关闭行为；单轮入口与终端测试检查预算、增量展示时机、失败提示、历史复用以及开关。可控时钟验证空正文和用量不触发 TTFT、首个非空正文只记录一次、无正文时保持未知，以及总耗时包含请求准备和流关闭。适配器使用 SDK 替身验证映射与关闭，不访问真实服务；这些测试不代表已验证远程服务端到端可用。适配范围遵循[项目流式用量验收边界](AGENTS.md#流式用量适配的验收边界)。

超时与取消测试从单轮处理或终端入口驱动等待和停止：连接超时用底层连接替身保持等待，通过受控调度让传输层的真实超时作用域到期，再经过 HTTPX、OpenAI SDK 和应用适配层得到连接超时原因。该用例将应用尝试次数限制为一次，并关闭测试客户端的 SDK 重试，不建立真实网络连接；项目流式客户端自身也明确关闭 SDK 内置重试。首事件和空闲读取同样在挂起时触发超时；持续活动场景验证总期限不重置。Esc 和 Ctrl+C 测试覆盖首事件前、正文展示后取消，以及清理后继续下一问。非流式测试检查模型调用、工具执行之间的停止原因和执行记录，确认后续操作不会继续；公共期限检查还覆盖未配置期限、到期前、恰好到期和超过期限。

`test_request_retry.py` 直接验证重试判断、退避计算和等待组件；`test_stream_retry.py` 通过真实的流式单轮入口接入记录调用的 fake 客户端，验证超时、429、503 后成功、持续失败到上限、不可重试结果、已有正文后中断、清理后再发送、等待取消和期限停止。可控时钟、等待器和随机函数使这些测试无需真实退避等待；测试同时检查请求复用、日志关联、最终类别、用量和总耗时，以及日志不含测试 Prompt、正文或虚构凭据。键盘取消场景通过 `talk()` 驱动，验证停止后能处理下一问。`test_cli.py` 的 HTTP 传输替身测试保留应用实际传入的 SDK 重试配置，在应用尝试上限为 1 时检查 429 和 503 只产生一次底层发送，且 SDK 没有自行等待重试。

学习卡片 Schema 位于 `schemas/study-card.schema.json`。Schema 测试使用 Python `jsonschema` 库的 Draft 2020-12 验证器验收结构约束；流水线测试覆盖合法对象、坏 JSON、截断 JSON、缺失字段、错误类型、无效来源、字段路径和安全错误日志。可以分别执行：

```shell
uv run python -m unittest discover -s tests -p 'test_study_card_schema.py' -v
uv run python -m unittest discover -s tests -p 'test_structured_output_pipeline.py' -v
```

格式化和 Lint：

```shell
uv run ruff format --check src tests
uv run ruff check src tests
```

非流式离线手动验收（流式入口见上节）：

```shell
PROVIDER=faked MODEL=fake-model STREAM_OUTPUT_ENABLED=false uv run llm-terminal-assistant
```

依次输入至少两轮不同问题，确认：

1. 第一轮日志的 `input_item_count` 和 `message_count` 均为 2。
2. 第二轮日志的 `input_item_count` 和 `message_count` 均为 4。
3. 每轮 `tool_call_count` 和 `tool_result_count` 为 0，`tool_definition_count` 为 1。
4. 日志不包含 system、user 或 assistant 消息正文。
5. 每轮都显示 fake 响应，可以继续输入后续问题，运行期间不访问网络。

自动化测试使用六个固定的完整问答轮次验证：预算内历史保持不变；上下文窗口或最大输入超限时删除最早完整轮次；裁剪后保留 `system`、本轮 `user` 和声明的最近轮次；强制内容仍超限、输出上限超限、负数限制或裁剪策略无效时不调用 fake 模型生成客户端。测试还覆盖零剩余空间的允许路径、完整消息编码、完全离线的 `fake-model` 路径，以及 OpenAI Responses API 输出上限映射。上述终端交互流程保留为手动验收方式。

工具流程测试通过终端使用的单轮处理入口驱动连续调用，分别触发三项次数上限，并检查停止原因、后续模型请求和实际执行记录。恶意工具结果场景使用只读 fake 工具和预设模型响应，验证恶意文字原样回传、后续未注册写工具实际到达注册表校验并返回 `unknown_tool`，最后正常取得最终回答；测试不进行真实写操作。测试还覆盖同批和跨次回传的执行额度累计、新用户轮次额度重置，以及工具异常日志不包含异常正文和回溯。

工具历史测试使用固定时钟和预设模型响应，通过终端对话入口完成查询时间与追问两轮对话。测试检查第二轮实际发送的输入，确认上一轮完整事件按序出现一次，工具名称、参数、调用 ID 和结果保持一致；两轮共请求模型三次、执行工具一次，CLI 只展示最终回答，日志不包含完整参数或结果。受限预算测试覆盖保留和移除完整工具轮次，以及裁剪后本轮历史仍能正确保存并在后续请求回放。组件测试还检查多次工具回传事件的原有数据来源、实际输入计数和调用与结果的完整配对。
