# Using the local LLM hub from downstream code

Audio endpoints, examples and limitations behind `global-CLAUDE.md`'s "`local-llm-hub` local LLM hub" entry, which keeps the endpoints and routing rule. Live model ids and ports: the `local-llm-hub` README + `docs/model-comparison.md`, or `GET /v1/models`.

**Audio:** POST to the hub on `127.0.0.1:8000` — `/v1/audio/transcriptions` and `/v1/audio/translations` (OpenAI-compatible). The hub places whisper on a host chain of fleet machines (its `config/models.yaml`) and proxies to whichever is up, so requests also land in the observability ring. A whisper-server port such as `:8090` is a host-local detail of whichever machine owns the model and may not listen on this PC at all; never use it as the default.

```python
from anthropic import Anthropic
client = Anthropic(api_key="local-dummy", base_url="http://127.0.0.1:8000")
client.messages.create(model="claude_haiku", ...)
```

```bash
curl -F file=@clip.wav http://127.0.0.1:8000/v1/audio/transcriptions
```

**Model names:** downstream code and config name the hub's version-free alias (`claude_haiku`, `claude_sonnet`, `gemini_flash`, or a role alias such as `agentic_light`), never a versioned id: the hub keeps the aliases stable across model bumps and swaps, and a pinned versioned id breaks when its row is retired. `GET /v1/models` lists what is live; keep versioned ids for diagnostic output only.

**Caller identity:** every request names its caller with `X-Client-Id: <repo>/<feature>` (for example `news-digest/summarise`), so the hub's request rows and Errors card say which app and feature made a failing call; an anonymous call cannot be traced. The main hub reads the header for attribution; the rule covers the main hub and its lite sibling alike.

```python
client = Anthropic(api_key="local-dummy", base_url="http://127.0.0.1:8000",
                   default_headers={"X-Client-Id": "news-digest/summarise"})
# OpenAI SDK: OpenAI(..., default_headers={...}) is the same form.
```

```python
requests.post("http://127.0.0.1:8000/v1/messages", json=body,
              headers={"X-Client-Id": "news-digest/summarise"}, timeout=60)
```

**Model availability:** a caller never hard-codes one model as if every hub serves it, because each hub serves its own set of models (a PC running only the lite hub may lack the one the code names) and a model the hub does not serve is a 400. Make the model a config value (an alias from **Model names**), or read `GET /v1/models` and pick from it; when the hub does not serve the chosen model, skip the call with one log line naming the feature (`news-digest/summarise: model 'x' not served by this hub`) rather than sending it and failing. The standing decision is in `project-scaffolding`'s `docs/architecture-decisions.md` ("Hub callers identify themselves and never assume a model"), where its `hub-client-id` conventions rule is described too.

**Limitations:** image/document content blocks work on the subscription paths, but only via the Anthropic `/v1/messages` shape (base64-decoded to a per-request temp dir, fed via `--add-dir`); llama-server backends are text-only and 400 on image input. Also: OpenAI-shape → claude silently drops `image_url` parts; URL image sources are passed as a text reference, not fetched; extended-thinking blocks are dropped at the shape boundary; no streaming on `/v1/messages`; Anthropic-shape tool-use to the open-weight backends is unimplemented (OpenAI-shape works via `--jinja`).
