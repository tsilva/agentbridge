<p align="center">
  <img src="https://raw.githubusercontent.com/tsilva/agentbridge/main/logo.png" alt="AgentBridge" width="320" />
  <br />
  <!-- repo-tagline:start -->
  <strong>🌉 Claude, Codex, and OpenRouter through one API 🔌</strong>
  <!-- repo-tagline:end -->
</p>

<p align="center">
  <a href="https://github.com/tsilva/agentbridge/actions/workflows/ci.yml"><img src="https://github.com/tsilva/agentbridge/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status" /></a>
  <a href="https://pypi.org/project/agentbridge-cli/"><img src="https://img.shields.io/pypi/v/agentbridge-cli" alt="PyPI version" /></a>
  <a href="https://github.com/tsilva/agentbridge/blob/main/pyproject.toml"><img src="https://img.shields.io/badge/python-%E2%89%A53.12-blue" alt="Python 3.12 or newer" /></a>
  <a href="https://github.com/tsilva/agentbridge/blob/main/LICENSE"><img src="https://img.shields.io/pypi/l/agentbridge-cli" alt="MIT license" /></a>
</p>

AgentBridge lets an OpenAI-compatible chat app use Claude Code, Codex or OpenRouter through one local server. Try the built-in chat before configuring your own client.

> **Legal notice:** agentbridge can use Claude Code SDK and Codex CLI access through your local subscriptions, and can forward requests to OpenRouter when configured. You are responsible for determining whether your use complies with each service's terms. Use it conservatively and at your own risk.

## Install

Use Python 3.12 or newer, [uv](https://docs.astral.sh/uv/) and an authenticated [Claude Code](https://code.claude.com/docs/en/setup) installation for this example.

```sh
uv tool install agentbridge-cli
agentbridge
```

Open [Chat](http://localhost:8082/dashboard/chat), choose `claudecode/sonnet` and send a short message. Look for the reply in Chat and the completed request in the [dashboard](http://localhost:8082/dashboard).

Use **Compare** in Chat to try two models with the same prompt. [Insights](http://localhost:8082/dashboard/insights) shows usage and latency by model and project. See the [dashboard guide](https://github.com/tsilva/agentbridge/blob/main/docs/agentbridge-guide.md#monitor-chat-and-insights) for automatic project detection, replay and cost estimates.

For Codex, use an authenticated Codex CLI. For OpenRouter, configure `OPENROUTER_API_KEY` in `~/.config/agentbridge/.env`. New chats use `codex/latest-sol` by default. `GET /api/v1/models` lists the configured `default_model` first. Set `AGENTBRIDGE_DEFAULT_MODEL` to change it.

The server listens on `127.0.0.1:8082` and accepts placeholder client keys. Keep it private. Chat logs and extracted attachments are saved under `~/.config/agentbridge/logs/sessions` by default. Set `store: false` on API requests to suppress chat logs.

## Usage

Set the client base URL to `http://localhost:8082/api/v1`. Every request needs a provider prefix such as `claudecode/sonnet`, `codex/<model>` or `openrouter/<provider>/<model>`. Keep upstream keys on the server.

```bash
curl http://localhost:8082/api/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"claudecode/sonnet","messages":[{"role":"user","content":"Hello!"}]}'
```

Use [family aliases](docs/agentbridge-guide.md#latest-model-aliases) such as `codex/latest-terra` or `claudecode/latest-sonnet` to follow new versions without editing your client.

## Application gateway

Use `GET /health` for status. The API supports chat completions, embeddings, images, model discovery and capabilities. The client executes chat tool calls. Native Codex image edits require one data URL and `store: false`.

- [macOS app, CLI installation and migration](https://github.com/tsilva/agentbridge/blob/main/docs/agentbridge-guide.md#install)
- [Streaming, SDK examples and responses](https://github.com/tsilva/agentbridge/blob/main/docs/agentbridge-guide.md#usage)
- [Routes, caller-executed tools and batch runs](https://github.com/tsilva/agentbridge/blob/main/docs/agentbridge-guide.md#routes-and-runtime-behavior)
- [Environment variables, logging and proxy settings](https://github.com/tsilva/agentbridge/blob/main/docs/agentbridge-guide.md#configuration)
- [Gateway endpoints and limits](https://github.com/tsilva/agentbridge/blob/main/docs/agentbridge-guide.md#application-gateway)
- [Development commands](https://github.com/tsilva/agentbridge/blob/main/docs/agentbridge-guide.md#commands) and [publishing](https://github.com/tsilva/agentbridge/blob/main/docs/agentbridge-guide.md#publishing)

## Architecture

![AgentBridge architecture diagram](https://raw.githubusercontent.com/tsilva/agentbridge/main/architecture.png)

## License

[MIT](https://github.com/tsilva/agentbridge/blob/main/LICENSE)
