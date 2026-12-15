# llm-shared

`llm-shared` 为 Python 应用提供模型客户端和请求预算检查。应用把多轮消息、工具定义和工具调用结果放进 `ModelRequest`，就可以先在本地估算输入会占多少 Token，再把同一份请求交给客户端发送。

## 安装

`llm-shared` 需要 Python 3.13 或更高版本。激活虚拟环境后，在 `llm-shared` 目录下用 uv 安装。

```shell
uv pip install -e .
```

基础包包含本地测试客户端和 [JSON Schema 校验](src/llm_shared/structured_output/schema_validator.py)。需要其他功能时，选用下表中对应的安装命令。

| 用途                               | 安装命令                                       |
| ---------------------------------- | ---------------------------------------------- |
| 在本地检查请求预算                 | `uv pip install -e '.[token-counting]'`        |
| 通过 OpenAI SDK 调用 Responses API | `uv pip install -e '.[openai]'`                |
| 同时使用两项功能                   | `uv pip install -e '.[token-counting,openai]'` |

## 用本地客户端测试请求

[FakeClient](src/llm_shared/adapter/fake_client.py) 会记录收到的请求并返回固定回答。这个示例不需要 API 密钥或模型文件。

```python
from llm_shared.adapter.fake_client import FakeClient
from llm_shared.config import ModelClientConfig
from llm_shared.message import Message
from llm_shared.model import ModelRequest

request = ModelRequest(
    input=[Message(role="user", content="请用一句话解释什么是上下文窗口。")],
    reserved_output_tokens=256,
)
client = FakeClient(ModelClientConfig(api_key="", base_url="", model="test"))
response = client.send(request)

print(response.text)  # This is a fake response
assert client.requests == [request]
```

## 发送前检查请求预算

安装 `token-counting` 后，可以检查上面的 `request` 是否超出模型的上下文窗口。下面以 DeepSeek 的 `deepseek-flash` 为例。预算器会加载[模型档案](src/llm_shared/model_profiles.py)指定的分词器。本地缺少分词器文件时，需要联网从 Hugging Face Hub 下载。检查预算不会向模型服务发送请求。

```python
from llm_shared.budgeter_factory import create_budgeter_for_profile
from llm_shared.model_profiles import resolve_model_profile

profile = resolve_model_profile("deepseek-flash")
budgeter = create_budgeter_for_profile(profile, safety_margin_tokens=128)
budget = budgeter.check(request)

print(budget.estimated_input_tokens)
print(budget.remaining_tokens)
```

`estimated_input_tokens` 是请求的预计输入量。预算器从上下文窗口中扣除这部分输入、预留的 256 个输出 Token 和 128 个 Token 的安全余量，得到剩余空间 `remaining_tokens`。

如果请求超出限制，`check()` 会抛出 [BudgetRejectedError](src/llm_shared/budgeter.py)。查看异常的 `reason` 可以区分输出预留过多、上下文窗口不足等原因。

## 调用 Responses API

安装 `openai` 后，可以用 [OpenAIClient](src/llm_shared/adapter/openai_client.py) 替换示例中的 `FakeClient`。下面的代码从环境变量读取密钥和服务地址，使用与预算检查相同的模型名。

```python
import os

from llm_shared.adapter.openai_client import OpenAIClient
from llm_shared.config import ModelClientConfig

config = ModelClientConfig(
    api_key=os.environ["API_KEY"],
    base_url=os.environ["BASE_URL"],
    model="deepseek-flash",
)
client = OpenAIClient(config)
```

调用 `client.send(request)` 会向远程服务发送请求，可能产生费用。返回的 [ModelResponse](src/llm_shared/model.py) 包含结束原因 `reason`、回答正文 `text` 和工具调用列表 `tool_calls`。

需要逐段接收回答时，用 `async for` 遍历 `client.send_stream(request)` 返回的[事件](src/llm_shared/stream/events.py)。用完客户端后，调用 `await client.aclose()` 释放连接。
