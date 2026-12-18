# AgentBridge API and operations guide

## Install

### Command line

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/):

```bash
uv tool install agentbridge-cli
agentbridge
```

If you installed an earlier release under the previous PyPI distribution name,
migrate once with:

```bash
uv tool uninstall agentbridge-py
uv tool install agentbridge-cli
```

The Python import and executable remain `agentbridge`.

Open the [dashboard](http://localhost:8082/dashboard), try the built-in [chat](http://localhost:8082/dashboard/chat), or use `http://localhost:8082/api/v1` as an OpenAI-compatible base URL.

Before sending requests, install [Claude Code](https://code.claude.com/docs/en/setup)
or [Codex CLI](https://learn.chatgpt.com/docs/codex/cli) for the backend you use.
Authenticate in another terminal if AgentBridge is already running:

```bash
claude auth login  # for claudecode/* models
codex login        # for codex/* models
```

For OpenRouter, start agentbridge once and add `OPENROUTER_API_KEY` to `~/.config/agentbridge/.env`.

### macOS menu-bar app

On an Apple silicon Mac running macOS 13+, download the arm64 DMG from the
[latest release](https://github.com/tsilva/agentbridge/releases/latest), drag
`AgentBridge.app` to Applications, and open it. The app is ad-hoc signed and
not Apple-notarized; macOS may require you to Control-click the app, choose
**Open**, and confirm on first launch. Intel Macs are not supported.

The menu-bar window starts and stops the server, shows health and activity,
opens the dashboard, and configures the port, worker count, and launch at login.
It bundles Python 3.12 and AgentBridge dependencies. Install and authenticate
provider tools separately as above; configuration and logs stay under
`~/.config/agentbridge/`.

### From source

```bash
git clone https://github.com/tsilva/agentbridge.git
cd agentbridge
uv sync --frozen --extra test
uv run agentbridge
```

To build the macOS app from the same checkout, install the Xcode Command Line
Tools and run:

```bash
scripts/build_macos_app.sh
open build/macos/arm64/AgentBridge-*.dmg
```

This requires an Apple silicon Mac running macOS 13+ and no Apple Developer
account. See [macOS development instructions](https://github.com/tsilva/agentbridge/blob/main/macos/README.md) for details.

## Usage

```bash
curl http://localhost:8082/api/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"claudecode/sonnet","messages":[{"role":"user","content":"Hello!"}]}'
```

Every request requires a model with one of these provider namespaces:

| Model format | Backend |
| --- | --- |
| `claudecode/<model>` | Claude Code: `fable`, `opus`, `sonnet`, `haiku`, or a Claude slug containing one of those names |
| `codex/<model>` | Codex model ID or a family alias |
| `openrouter/default` | User's OpenRouter default; DeepSeek V4.1 Flash 1017 unless overridden |
| `openrouter/<provider>/<model>` | Provider and model ID passed to the official OpenRouter Python SDK |

### Latest model aliases

New chats default to `codex/latest-sol`. Clients can follow another family by
sending an alias such as `codex/latest-terra`, or pin a concrete model ID.

| Provider | Family aliases |
| --- | --- |
| Codex | `codex/latest-astra`, `codex/latest-sol`, `codex/latest-terra`, `codex/latest-luna` |
| Claude Code | `claudecode/latest-fable`, `claudecode/latest-opus`, `claudecode/latest-sonnet`, `claudecode/latest-haiku` |

For each alias request, AgentBridge checks the configured Codex CLI's
`debug models` catalog and selects the highest numeric version listed for that
family. Hidden models and preview suffixes are excluded. Overlapping alias
requests and dashboard previews share an in-progress lookup for the same
CLI. Discovery gets up to 30 seconds per attempt and one retry on failure.
AgentBridge discards completed lookups, leaving catalog freshness to the CLI.
The selected ID stays fixed for the request, including all
batch turns. Responses and session logs use the concrete Codex ID. The model
limits endpoint also returns it in `resolved_model`. A missing family returns
404 and an unavailable catalog returns 503. Use an explicit Codex ID to pin
a release.

Claude Code aliases pass the native family name to the SDK, just like
`claudecode/sonnet` passes `sonnet`. The installed Claude Code runtime and its
configuration determine the version. Discovery in Chat and `GET /api/v1/models`
does not guarantee that the current account has access.

### Dashboard

See [Monitor, Chat and Insights](#monitor-chat-and-insights) for live activity,
automatic project detection and request history.

New chats default to `codex/latest-sol`. Set `AGENTBRIDGE_DEFAULT_MODEL`
in your user configuration to choose another default for new chats, such as
`openrouter/default`. That alias uses `deepseek/deepseek-v4.1-flash-1017` unless
`OPENROUTER_DEFAULT_MODEL` is set to another upstream model. An explicit model in
an API request always selects that provider and model. A previously selected model
is restored when returning to an existing chat. Monitor error cards use Refresh
to reload saved request details; chat error cards use Retry to resend the failed request,
including after navigating away or reloading. Chat drafts are preserved within the browser
session. Enter sends a message; Shift+Enter or Alt+Enter inserts a newline. Interrupted
streams are recorded as cancelled requests in Monitor, and Codex subprocesses are stopped.
Incomplete or malformed response streams show a retryable error and leave chat history unchanged.

### Reasoning effort

Codex chat defaults to low reasoning effort for `gpt-6-astra` and high for
`gpt-6.1-sol`, `gpt-5.6-sol`, and `gpt-5.5`; requests can override this. Astra image generation
also uses low reasoning effort.

With the OpenAI Python SDK installed, connect using any placeholder API key:

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost:8082/api/v1", api_key="not-needed")
response = client.chat.completions.create(
    model="codex/gpt-6-astra",
    reasoning_effort="high",
    messages=[{"role": "user", "content": "Hello from Codex!"}],
)
print(response.choices[0].message.content)
```

When Codex reports prompt-cache usage, chat completions and the final streaming
chunk include `usage.prompt_tokens_details.cached_tokens`. Saved session logs
include the same count as `usage.cached_input_tokens`. Cached tokens are already
included in the prompt total. A missing field means Codex did not report it.

Codex can also edit one PNG, JPEG, or WebP reference through the image route.
The request returns one base64-encoded image without saving session logs.
Run this example from a repository checkout using the included sample image:

```bash
PAGE_DATA="$(base64 < tests/fixtures/ocr_test_document.png | tr -d '\n')"
curl http://localhost:8082/api/v1/images \
  -H "Content-Type: application/json" \
  -d "{\"model\":\"codex/gpt-6-astra\",\"prompt\":\"Make this look like a scanner capture without changing any content.\",\"input_references\":[{\"type\":\"image_url\",\"image_url\":{\"url\":\"data:image/png;base64,$PAGE_DATA\"}}],\"n\":1,\"store\":false}"
```

`GET /api/v1/capabilities` reports whether the local Codex CLI is available,
authenticated, and supports the strict image and JSON-schema profiles.

`GET /api/v1/codex/model-limits?model=codex/gpt-6.2-sol` reports the
effective context window and auto-compaction threshold for the installed
Codex app-server route. It uses the runtime model catalog and resolved
configuration, including context overrides and catalog caps. Unknown or
unavailable native metadata returns an error. The public API model maximum
is a separate value.

## Commands

```bash
agentbridge                                             # start on 127.0.0.1:8082
agentbridge --port 8083                                  # choose another port
agentbridge --workers 3                                  # set Claude pool and Codex concurrency to 3
agentbridge --version                                    # print package and git version
pnpm --dir frontend install --frozen-lockfile              # install frontend build tools
pnpm --dir frontend check                               # validate Svelte components
pnpm --dir frontend test                                # test chat state and retries
pnpm --dir frontend build                               # rebuild packaged dashboard assets
uv run --frozen --extra test pytest -q                    # run tests
uv run --frozen --extra test ruff check agentbridge tests  # lint Python
swift test --package-path macos                          # test the macOS app
scripts/build_macos_app.sh                               # build a local signed app and DMG
uv lock --check                                         # verify the lockfile
uv build                                                # build wheel and source distribution
```

## Monitor, Chat and Insights

**Monitor** opens the last 24 hours. Use the time menu to change the range or
select **All** to browse retained history. Failed rows show the error where
a successful request would show its prompt preview. Select **Failed** for
just those requests. All statuses, including cancelled and completed requests,
are available under **Filters**.
Use ⌘K or Ctrl+K to search request IDs, prompt previews (up to 512 characters),
models, errors and labels. Filter settings live in the URL fragment. Review the
search terms before sharing a link. Under **Sort and group requests**, choose **Newest**. **Group repeats** collapses consecutive
matching previews with the same project, operation, model and status.
Pause freezes the list while capacity and live request details keep updating.

For direct IPv4 or IPv6 loopback requests, AgentBridge can match the TCP
connection to a same-user process with `lsof` on macOS and Linux. It looks
for the nearest Git checkout above the working directory. On macOS, it also
recognizes project-specific Runvault launchd jobs. A local Runvault broker
can identify a project from its access bundle. Concurrent lookups wait up to
four seconds for a slot. If a socket or directory command times out or exits
unsuccessfully, AgentBridge checks the connection again once. It leaves
ambiguous owners unresolved and continues processing the request.
Open **Technical details** to see how a request was identified. Labels are
informational and must never be used for authorization.

By default, detection uses no prompts, process arguments or environment
variables. For local projects that share a relay, an optional
`project-attribution.json` in the AgentBridge config directory can identify
a known system template. For example, set `shared_callers` to
`["my-relay"]` and `system_prefix_sha256` to an object mapping project
names to lists of lowercase SHA-256 digests. Use
`agentbridge.attribution.template_fingerprint(system)` to compute each digest
locally from a reviewed template. It takes the first 160 characters, requires
at least 128 after trimming, replaces standalone ISO dates with `YYYY-MM-DD`,
and hashes the untrimmed UTF-8 prefix. Store only digests and labels in the file.
Use distinct introductions and review the rules when templates change.

This fallback applies only to saved local chats with no detected caller or a
listed shared caller. It checks the leading system message's first text part.
It skips user messages, attachments, forwarded requests, private operations
and `store: false`. Conflicting matches preserve the detected caller, if any.
Removing the file disables the fallback on the next request.

Direct clients can override detection with optional HTTP headers.

```http
X-AgentBridge-Project: Docs
X-AgentBridge-Operation: Summarize
```

Use short, non-sensitive labels. AgentBridge keeps up to 100 characters per label
in local dashboard metadata. Requests without a project appear under **Unlabeled**.
Batch, embedding and image requests show their project only while active.
Their inputs are omitted from Monitor. Existing logs keep their original data. The metadata also records the original
model alias and provider-reported model when available.

The **Insights** chart groups request starts by time. Choose tokens, requests,
median latency or failures. Hover or focus a bar for its interval and measurements.
Select a bar or drag across bars to narrow the results. The chart keeps the full
range visible. The selected interval controls the summary, rankings, costs and
links to Monitor. Clear the selection to return to the whole range. When prior
data is available, changes compare equal consecutive periods. Success changes
use percentage points. Other changes use percentages and require a nonzero baseline.
Success is the share of finished requests that completed successfully.
Median latency uses finished requests with known durations. Token totals include
reported usage only. Retention follows `MAX_LOG_FILES`. Requests with `store: false`
leave no saved chat history. Recent agent runs have limited, in-memory metadata.

Open a row to inspect token usage, messages, response or JSON. Expand **Technical details**
for request IDs, model routing and the timeline. Use the left and right arrows to
move between rows. The **More request actions** menu includes **Copy ID** and,
when available, **Open Log** and **Copy as cURL**. The cURL command includes logged text
and selected generation parameters without authentication headers. Review
prompt content before pasting. **Open in Chat** creates a separate editable
draft using the saved conversation through the last user message. Reattach
binary files manually. Tools and custom request options are not reconstructed.

**Chat** lets you search models, star favorites, edit the system prompt and
set reasoning effort for Codex or supported OpenRouter models. Codex alias
previews use the CLI catalog. Actual selection happens at dispatch. **Compare**
sends two requests with the same messages, including attachments. Choose
**Use this reply** to change the response used for follow-ups. To regenerate,
select a model and choose **Retry** below the current reply. If you switch
models, the button names the new target. **Copy reply** copies the original
Markdown. Expand **Usage** for the requested and resolved model IDs, reported
token counts and a link to inspect the request. Cached input is included in
input tokens. Select the connection status to see worker and queue counts.

Switch between **Models** and **Projects** to rank groups by usage, volume,
failures, success rate, median latency or estimated cost. The arrow reverses the
order. Usage and volume shares refer to the current selection. Select a row
or the unlabeled request count to inspect those requests in Monitor.
Reported OpenRouter costs take priority. For other requests with usage,
**Set rates** or **Model rates** accepts local USD estimates per
million input, cached input and output tokens. Rates apply to retained history
in this browser. The priced count identifies coverage. Estimates exclude
unpriced requests and do not represent subscription invoices.

## Routes and runtime behavior

- The server listens on `127.0.0.1:8082` by default and accepts any placeholder client API key.
- Public routes include `POST /api/v1/chat/completions`, `POST /api/v1/images`, `POST /api/v1/embeddings`, `GET /api/v1/models`, `GET /api/v1/capabilities`, `GET /health`, `/dashboard`, `/dashboard/chat`, and `/dashboard/insights`.
- The web dashboard uses Svelte 5 with Vite. Source lives in `frontend/`; compiled assets in `agentbridge/static/dashboard/` ship with the Python package. Node 22.12+ and pnpm 10 are needed only to change the frontend. After frontend edits, run the frontend checks and build, and include the regenerated assets in the same change. The macOS companion remains a native SwiftUI app.
- Dashboard data comes from `GET /dashboard/config`, `GET /dashboard/aliases`, `GET /dashboard/pool`, and `GET /dashboard/request/{request_id}` as JSON. `/dashboard/history` sends a summary snapshot followed by changed rows and removals over SSE. `/dashboard/requests` and `/dashboard/pool/stream` send JSON SSE events. Log and attachment downloads keep their existing routes.
- Monitor live text uses `GET /dashboard/stream/{request_id}`. Its optional `offset` counts already-rendered Unicode code points; buffered text after that offset is replayed before new chunks.
- `GET /health` includes safe operator status used by the menu-bar app: version, start time, uptime, configured workers, active requests, and pool state when initialized.
- Claude clients are created lazily, reused by model, and capped by the worker count. Their launches explicitly exclude user/project/local settings, use strict empty MCP configuration, and disable built-in tools. Global, project and plugin MCP servers are unavailable inside the bridge; their normal configuration remains unchanged.
- Codex chat completions run one ephemeral `codex exec` process per request in a temporary directory with read-only sandboxing, no approvals, and user configuration and project rules ignored. Every chat request disables shell execution, web search, browser/computer access, apps, plugins, MCP servers and image generation. Function calls remain caller-executed through prompted JSON. Native image calls retain these restrictions and enable only the image-generation capability needed for the edit.
- Claude and Codex function calls are represented through prompted JSON; OpenRouter tool calls pass through its SDK. Session logs and extracted image or PDF attachments are saved under `~/.config/agentbridge/logs/sessions` by default.
- Each call's `tools` list is authoritative: omitted/empty tools produce no function calls, and named function responses must match a supplied definition. Codex chat rejects unexpected native tool activity on every request, including streams, regardless of structured-output mode. Unknown runtime tool types fail closed. The explicit native image endpoint permits image generation only; a chat tool with that name does not enable the built-in capability.
- Streaming provider failures emit an OpenAI-shaped `error` object as an SSE `data` event before `[DONE]`; they are not returned as assistant message text.
- Set `store: false` on chat requests to suppress session-log artifacts. The native image route requires `store: false`, accepts data URLs only, validates both rasters, locates the result from the structured Codex thread ID, and removes that thread's generated-image directory after the request.

### Experimental caller-executed tools

`POST /api/v1/agent/runs` runs one ephemeral Codex app-server thread and turn with
native dynamic tools. This opt-in endpoint is separate from chat completions;
existing prompted-JSON tool behavior remains compatible. It requires a Codex CLI
with the experimental `dynamicTools` / `item/tool/call` protocol (pilot tested with
0.159.2). Tool results can include actual images in the same agent context.

This endpoint disables configured MCP servers only in its child process and
checks the resolved configuration before starting a thread. If an inherited
server remains enabled, the run fails before model execution. Empty MCP tables
alone do not remove servers from merged Codex configuration. Caller-supplied
dynamic tools remain available; global tools, skills and plugins are not edited.
Every execution callback is checked against that run's exact supplied tool names
before forwarding. Namespaced, undeclared, built-in and unknown tool activity is
rejected at the bridge; no callback is sent for a rejected call.

Send `model` (a `codex/` model), `reasoning_effort`, `instructions`, `input`, an
OpenAI-style `tools` array, a final `output_schema`, and
`tool_executor: {"url": "http://127.0.0.1:PORT/tool-calls", "token": "RUN_TOKEN"}`.
The executor must use an explicit loopback IP and port. AgentBridge sends a bearer
token and `{run_id, call_id, tool, arguments}` to that URL for each native call.
The caller executes only the tools it supplied and returns:

```json
{
  "success": true,
  "contentItems": [
    {"type": "inputText", "text": "Image metadata or another tool result"},
    {"type": "inputImage", "imageUrl": "data:image/png;base64,..."}
  ]
}
```

Image results accept inline PNG or JPEG data URLs; redirects are not followed.
The response contains `id`, `model`, `reasoning_effort`, parsed final `output`,
tool-call metadata without image payloads, `usage`, and `elapsed_seconds`.
The caller owns resource persistence and resolves resource IDs in the final output.
Runs do not persist AgentBridge session logs or callback credentials. They share
the Codex worker limit, default to 30 tool calls and 1,200 seconds, and accept
`max_tool_calls` (1–100) and `timeout_seconds` (30–3,600). Timeout and cancellation
terminate the app-server process group; incomplete runs return an error. Shell,
image generation, apps, plugins, and agent delegation are disabled, and calls
outside the run's tool definitions are rejected. This pilot does not yet expose
streaming, reconnect, or durable resume; the caller should retain its own inputs,
tool artifacts, and response for review.

### Experimental Codex batch runs

`POST /api/v1/agent/batch-runs` is an opt-in text endpoint for independent prompts
that share a large source. Send a `codex/` model, explicit `reasoning_effort`,
`instructions`, `shared_context`, and 1–16 `batches` with unique `id` and `prompt`
fields. Optionally set `timeout_seconds` (30–1,200, default 600) and
`parallelism` (1–4, default 1). The gateway reserves up to that many configured
Codex worker slots for the job. It returns results in request order. A client
can supply `minimum_context_window` in tokens to verify the native model budget
on the single translation turn or on the warm-up before AgentBridge forks.

For one batch, AgentBridge sends the shared context followed by the batch prompt
in one model turn. For multiple batches, it sends the shared context in a warm-up
turn and asks for `READY`. It then runs independent prediction-mode forks in
overlapping waves. Each fork receives its own prompt and the shared context.
A supported Codex CLI needs an in-memory thread store and prediction-mode forks
(tested with 0.170.0). Runs are tool-free and share the Codex worker limit.
The parent exists only within the job process and AgentBridge saves no session
log. Timeout, cancellation, and client disconnect terminate that process group.

The response includes `warmup`, ordered `batches`, aggregate `usage`, and
`elapsed_seconds`. `warmup` is null for a single batch. Each stage reports text,
time, and its own input, cached input,
cache-write input, output, and reasoning-output token counts when available.
Cached and cache-write tokens are included in input. Missing counts are null.
An incomplete turn is marked failed. Job, timeout, and isolation errors
return an HTTP error. The fork preserves the shared context and cache-routing
identity, and the provider determines actual cache hits.

### Request timelines and OTLP export

Open a chat completion or caller-executed Codex run in Monitor to see its
timeline. The timeline shows provider capacity or startup waits where applicable,
provider execution, first streamed text, tool callback durations for Codex runs,
and the final outcome. Chat timelines follow session-log retention. Chat requests
with `store: false` are visible only while active and are excluded from export.
The last 20 completed Codex agent runs are held in memory with timeline metadata
only, including failed and cancelled runs.

OTLP export is off by default. To enable per-request LangSmith export, set the
flag and configure a JSON map from approved tracing project UUIDs to their full
OTLP/HTTP endpoints before starting AgentBridge. Each project has its own
endpoint and export queue.

```sh
export AGENTBRIDGE_OTLP_ENABLED=true
export AGENTBRIDGE_OTLP_PROJECTS='{"018fbe96-6f06-7c16-89c9-3680e8a3aef0":"http://127.0.0.1:4318/v1/traces"}'
```

Clients opt in by sending `X-LangSmith-Project-Id` on
`POST /api/v1/chat/completions` or `POST /api/v1/agent/runs`. For an OpenAI
SDK request, pass it in `extra_headers`.

```http
X-LangSmith-Project-Id: 018fbe96-6f06-7c16-89c9-3680e8a3aef0
```

Omitting the header keeps the request local. A malformed or unconfigured
project ID returns HTTP 400. Chat requests with `store: false` always skip
export, even with a project ID.

Configure a broker or OpenTelemetry Collector to attach the LangSmith
credential and routing headers for each endpoint. An agent-based workspace
uses the registered agent ID and environment. A project-based workspace uses
the project name in `Langsmith-Project`. The request header selects an approved
endpoint by its project UUID. See [LangSmith's OTLP routing instructions](https://docs.langchain.com/langsmith/trace-with-opentelemetry#trace-a-non-langchain-agent).
Use HTTPS for remote endpoints. Plain HTTP is accepted for loopback endpoints.
If migrating from single-endpoint export, replace `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`
with the project map and remove `OTEL_EXPORTER_OTLP_TRACES_HEADERS` and
`OTEL_EXPORTER_OTLP_HEADERS` from the AgentBridge environment.

Exported spans include the request ID, timings, outcomes, provider, model, and
token counts when the provider reports them. Prompts, completions, attachments,
tool names and payloads, and raw errors stay out of export. An incoming W3C
`traceparent` can join the caller's trace and honor its sampling decision.
Monitor shows a **Copy Trace ID** button when the SDK records a span. The
exporter batches spans in the background.

### Configuration

Configuration lives in `~/.config/agentbridge/.env`. Process environment
variables take precedence. CLI flags override the configured port and worker
count. The OpenRouter key, proxy and CA settings stay in the server, outside the
environment inherited by Claude and Codex subprocesses.

| Variable | Default or purpose |
| --- | --- |
| `PORT` | `8082` |
| `POOL_SIZE` | `1`; overridden by `--workers` |
| `CLAUDE_TIMEOUT` | `120` seconds |
| `CODEX_TIMEOUT`, `CODEX_IMAGE_TIMEOUT` | `600` seconds each |
| `OPENROUTER_TIMEOUT` | Falls back to `CLAUDE_TIMEOUT` (`120` seconds by default) |
| `MAX_IMAGE_INPUT_BYTES`, `MAX_IMAGE_OUTPUT_BYTES` | `67108864` (64 MiB) input, `33554432` (32 MiB) output |
| `MAX_IMAGE_PIXELS` | `40000000` (40 million pixels) |
| `AGENTBRIDGE_CONFIG_DIR` | Moves the configuration directory from `~/.config/agentbridge/` |
| `LOG_DIR` | Moves session logs from the configuration directory's `logs/sessions/` |
| `MAX_LOG_FILES` | Retains up to `1000` JSON session logs |
| `OPENROUTER_API_KEY` | Required for OpenRouter requests |
| `OPENROUTER_DEFAULT_MODEL` | Upstream model for `openrouter/default`; defaults to `deepseek/deepseek-v4.1-flash-1017` |
| `AGENTBRIDGE_DEFAULT_MODEL` | Shared default advertised first by `GET /api/v1/models` and selected for new dashboard chats. Defaults to `codex/latest-sol` |
| `OPENROUTER_PROXY_URL` | Optional HTTP/HTTPS forward proxy URL for OpenRouter only; supports proxy authentication in the URL |
| `OPENROUTER_CA_FILE` | Optional PEM CA certificate file to trust in addition to system certificates for OpenRouter only; supports `~` |
| `OPENROUTER_SITE_URL`, `OPENROUTER_APP_NAME` | Optional OpenRouter attribution; app name defaults to `agentbridge` |
| `AGENTBRIDGE_OTLP_ENABLED` | Off by default. Set to `true` to enable per-request metadata-only trace export |
| `AGENTBRIDGE_OTLP_PROJECTS` | JSON map from LangSmith project UUIDs to distinct full OTLP/HTTP traces endpoints |
| `OTEL_EXPORTER_OTLP_TRACES_TIMEOUT` | Optional OTLP/HTTP export timeout in seconds |

### OpenRouter through a proxy

Keep OpenRouter's normal API URL. Set the forward proxy separately in the process
environment or `~/.config/agentbridge/.env`, then restart AgentBridge. These
settings work with the CLI and the macOS app, for streaming and non-streaming
requests. Existing configuration files can add the optional settings manually.

```dotenv
OPENROUTER_API_KEY=agent-vault-placeholder
OPENROUTER_PROXY_URL=http://SESSION_PROXY_AUTH@127.0.0.1:PROXY_PORT
OPENROUTER_CA_FILE=/absolute/path/to/proxy-ca.pem
```

Replace the proxy URL with the authenticated URL supplied for your session.
Proxy authentication is separate from the placeholder OpenRouter API key. Keep
the proxy session credential private and out of Git. The proxy must allow
`POST /api/v1/chat/completions` on `openrouter.ai` and inject the real API key.
TLS verification stays enabled. A proxy or certificate failure returns an error;
AgentBridge does not retry through a direct connection.

Leave `OPENROUTER_PROXY_URL` and `OPENROUTER_CA_FILE` unset to use the launcher's
settings. Provider-specific settings override the corresponding standard settings
for OpenRouter. Standard proxy variables can also affect other network clients in
the process. Proxy configuration does not provide network isolation; enforced
egress restrictions belong in the execution environment.

## Publishing

Releases use the `Release` GitHub Actions workflow and PyPI Trusted Publishing
for the `agentbridge-cli` project. The publisher is scoped to owner `tsilva`,
repository `agentbridge`, workflow `release.yml`, and environment `pypi`; no
PyPI API token is required. GitHub Releases contain the Python distributions
plus an ad-hoc-signed arm64 macOS DMG and SHA-256 checksum. The DMG is not
Apple-notarized and requires no Apple Developer credentials. Release
and validation builds run in GitHub Actions, including Python package audits
and macOS application checks. `$agentbridge_build-release` prepares version metadata locally
and monitors Actions; it does not require a local application build. A manual
dispatch with `publish=false` and `attach_macos=false` builds both artifact sets
without publishing them. Releases
through `0.1.10` remain available under the previous `agentbridge-py`
distribution name.

## Architecture

![AgentBridge architecture diagram](https://raw.githubusercontent.com/tsilva/agentbridge/main/architecture.png)

## Application gateway

Applications use AgentBridge as their only model endpoint. Keep existing upstream
models by adding the `openrouter/` namespace, for example
`openrouter/google/gemini-3.8-flash`. Upstream credentials belong only to
AgentBridge; clients never need an OpenRouter API key.

- `POST /api/v1/chat/completions` preserves OpenRouter image-generation options,
  generated images, and usage/cost metadata in non-streaming responses.
- `POST /api/v1/embeddings` accepts `openrouter/*` embedding models and forwards
  input and embedding options to OpenRouter.
- `POST /api/v1/images` accepts `openrouter/*` image models as well as the bounded
  native `codex/*` image contract. Codex still requires exactly one data URL
  reference, one output, and `store=false`.
- `GET /api/v1/openrouter/{path}` exposes only `models`, `credits`, `key`,
  `endpoints/zdr`, and `models/{provider}/{model}/endpoints` metadata. These
  requests use the gateway account, rather than a caller's personal account.

Every upstream operation honors `OPENROUTER_PROXY_URL`, `OPENROUTER_CA_FILE`,
and the configured timeout. Forward proxies must authorize the added API paths.
Remote applications must configure a reachable AgentBridge deployment; loopback
URLs refer to the application host itself.


Agent Vault clients require the installed gateway to expose the metadata and
embedding routes above; source support alone does not update a running instance.
The macOS companion embeds its own Python backend. Updating the standalone CLI
does not update an already installed macOS app; verify the process serving the
configured port when a supported route unexpectedly returns 404.
Test proxy forwarding with synthetic credentials before bounded live metadata
checks. Missing routes or authentication failures must not trigger direct-provider
or raw-credential fallback. Existing configurations and provider isolation must
survive local maintenance. The dependency lock and security floors cover the
runtime and audit tooling; validate the installed environment as well as the
candidate, while preserving the 24-hour package-age policy.

## License

[MIT](https://github.com/tsilva/agentbridge/blob/main/LICENSE)
