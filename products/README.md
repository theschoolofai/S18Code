# Products in this eval

The GitHub forks exist. The trees this eval inspects live as folders here.

| Named harness | Folder | Remote |
|---|---|---|
| **S18Code JSON loop** | `harnesses/s18_json.py` | this repo |
| **Qwen Code** | `products/qwen-code` | https://github.com/saitej123/qwen-code ← QwenLM/qwen-code |
| **OpenCode** | `products/opencode` | https://github.com/saitej123/opencode ← anomalyco/opencode |

The clones are large. They are gitignored. To refresh:

```bash
git clone --depth 1 https://github.com/saitej123/qwen-code products/qwen-code
git clone --depth 1 https://github.com/saitej123/opencode products/opencode
```

The live eval still launches the published CLIs (`qwen`, `opencode`) so the
journal records the product a user actually installs, not a private build.
