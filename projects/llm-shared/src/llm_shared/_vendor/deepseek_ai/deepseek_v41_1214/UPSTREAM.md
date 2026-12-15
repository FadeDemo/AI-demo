# DeepSeek-V4.1-Flash-1214 编码器来源

2026 年 12 月 15 日从 [DeepSeek 官方仓库](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214)获取[编码器源码](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214/blob/1589ebaad349c28fa53ee02584ff0b48c1728522/encoding/encoding.py)和 [MIT 许可证](LICENSE)。

| 核对项                                 | 值                                                                 |
| -------------------------------------- | ------------------------------------------------------------------ |
| 固定 revision                          | `1589ebaad349c28fa53ee02584ff0b48c1728522`                         |
| 上游 `encoding/encoding.py` 的 SHA-256 | `bd194ea0bb5f65f0ceb16d9c7264edcc78e7abfee39b3722d943813626c5487f` |
| 上游 `tokenizer.json` 的 SHA-256       | `c90dfa01249db1be4245780a052ede752e1361c612ac6d08e2bdada7d599476b` |

本地文件名为 [encoding_dsv41_1214.py](encoding_dsv41_1214.py)。文件开头加了 `# ruff: noqa` 和 `# fmt: off` 两行，去掉这两行即可核对上游源码的哈希。许可证的换行符从 CRLF 统一为 LF。

`PromptFormat.DEEPSEEK_V41_1214` 选择这个版本的 `encode_messages` 和 `tokenize_prompt`。两者共用模板标记的位置信息，调用方法见[官方编码说明](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214/blob/1589ebaad349c28fa53ee02584ff0b48c1728522/encoding/README.md)。
