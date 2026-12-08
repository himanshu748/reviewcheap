# ReviewCheap — AI PR Review Agent

[![CI](https://github.com/himanshu748/reviewcheap/actions/workflows/ci.yml/badge.svg)](https://github.com/himanshu748/reviewcheap/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](requirements.txt)
[![good first issues](https://img.shields.io/github/issues/himanshu748/reviewcheap/good%20first%20issue?label=good%20first%20issues)](https://github.com/himanshu748/reviewcheap/labels/good%20first%20issue)

Senior-grade, metrics-driven PR reviews powered by **GPT-5.6**. Built with FastAPI and OpenAI's Responses API; every review displays token usage and standard list cost, while eligible data-sharing traffic can use complimentary daily tokens.

## Review pipeline (process-first)

1. **Read CONTRIBUTING.md first** — located via the community-profile API (including org-level `.github` repos) and fed to the model; the PR is graded against the project's own rules.
2. **Verify issue linkage** — parses `Fixes/Closes #N` refs, resolves them via the GitHub API, and checks whether the **PR author is assigned** to the linked issue.
3. **Measure the diff** — objective signals, no LLM.
4. **Score 8 weighted dimensions** — composite Health Score computed deterministically in Python with severity hard-caps.

## What it does

For any GitHub PR URL, the agent produces a full review dashboard:

- **PR Health Score (0–100) + letter grade** — a weighted composite of eight quality dimensions, computed deterministically in Python (not asserted by the model), and **hard-capped by open issues** so a good-looking diff can't outscore a blocker.
- **Dimension Scorecard** — each dimension scored 0–100 by the LLM with its weight shown:

  | Dimension | Weight |
  |---|---|
  | Correctness & Logic | 20% |
  | Security | 15% |
  | Testing | 15% |
  | Reliability & Errors | 12% |
  | Maintainability | 12% |
  | Guideline Compliance (CONTRIBUTING.md) | 12% |
  | Performance | 8% |
  | Documentation | 6% |

  Dimensions that don't apply return `N/A` and their weight is redistributed.
- **Contribution-guideline grounding** — the repo's CONTRIBUTING.md is located first (community-profile API, org-level `.github` repos, and conventional paths), fed to the model, and violations are listed explicitly.
- **Objective signals** (measured, no LLM): lines +/-, churn, languages, test-to-code ratio, new dependencies parsed from manifests, blast radius (modules touched), CI/migration changes, and risk flags.
- **Unified severity scale** — `blocker / critical / major / minor / info`, each capping the health score (blocker → ≤39, critical → ≤59, major → ≤84).
- **Four-tier verdict** — `APPROVE`, `APPROVE_WITH_NITS`, `REQUEST_CHANGES`, `BLOCK`, derived from health score + severity gates.
- **Issues with fixes** — every issue carries severity, category, file:line, explanation, a concrete suggestion, and the **relevant diff hunk inline**.
- **Copy review as Markdown** — one click produces a formatted review (verdict, scorecard table, process checks, issues) ready to paste as a GitHub PR comment.
- **Model picker** — choose among whitelisted GPT-5.6 models: Terra for the best quality/cost balance, Luna for high-volume reviews, or Sol for the hardest reviews. Arbitrary model ids are rejected server-side.
- **Resilient parsing** — one automatic retry when the model returns malformed JSON.
- **Review history** — your recent reviews (repo, PR, score) are kept locally for one-click re-runs.

## Prerequisites

- Python 3.10+
- An OpenAI API account and API key
- A GitHub token (optional — for private repos and higher rate limits)

## Setup & Installation

1. **Clone the repository:**
   ```bash
   git clone https://github.com/himanshu748/reviewcheap.git
   cd reviewcheap
   ```

2. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure environment variables** in a `.env` file:
   ```env
   OPENAI_API_KEY=your_openai_api_key_here
   GITHUB_TOKEN=your_github_token_here_optional
   OPENAI_MODEL=gpt-5.6-terra   # optional: terra, luna, or sol
   OPENAI_BASE_URL=             # optional: OpenAI-compatible provider base URL
   EXTRA_MODELS=                # optional: extra models behind that base URL (comma-separated)
   ```

## Usage

1. **Start the server:**
   ```bash
   uvicorn main:app --reload --port 8000
   ```

2. **Open** `http://127.0.0.1:8000`, paste a PR URL (e.g. `https://github.com/fastapi/fastapi/pull/1`), and click **Review PR**.

## Deploy to Render

The included `render.yaml` provisions a free Docker web service in Render's Singapore region. Create a Blueprint from this repository, then provide `OPENAI_API_KEY` and optionally `GITHUB_TOKEN` when Render prompts for secret environment variables. Pushes to `master` deploy automatically.

## API

### `POST /review`
```json
{
  "pr_url": "https://github.com/owner/repo/pull/123",
  "github_token": "optional_token_string"
}
```

Response shape:
```json
{
  "metadata":  { "title": "...", "author": "...", "commits": 3, "...": "..." },
  "signals":   { "net_churn": 240, "test_to_code_ratio": 0.6, "new_dependencies": [], "blast_radius": 3, "risk_flags": [], "...": "..." },
  "review": {
    "health_score": 84, "health_grade": "B",
    "verdict": "REQUEST_CHANGES", "verdict_reason": "...",
    "scorecard": [ { "key": "correctness", "label": "Correctness & Logic", "weight": 0.2, "score": 90, "grade": "A" } ],
    "severity_counts": { "blocker": 0, "critical": 0, "major": 1, "minor": 1, "info": 0 },
    "issues": [ { "severity": "major", "category": "guidelines", "file": "x.py", "line": 30, "comment": "...", "suggestion": "..." } ],
    "guideline": { "found": true, "path": "CONTRIBUTING.md", "url": "...", "violations": ["..."] },
    "highlights": ["..."], "suggestions": ["..."]
  }
}
```

### `GET /healthz`
Liveness + whether an OpenAI API key is configured.

## MCP endpoint

`POST /mcp` exposes ReviewCheap as an MCP server over the Streamable HTTP transport (stateless JSON mode): `initialize`, `ping`, `tools/list`, and `tools/call` (`review_pr`, `list_models`) as JSON-RPC 2.0 messages. Notifications get an empty 202; there are no sessions or SSE.

### Error handling

Malformed requests are rejected with controlled JSON-RPC errors (HTTP 200, never a 500) before any GitHub or LLM work runs:

| Malformed input | JSON-RPC error | `id` |
|---|---|---|
| Non-dict payload or `jsonrpc != "2.0"` | `-32600` invalid request | `null` |
| Missing / non-string `method` | `-32600` invalid request | preserved |
| `params` not an object (e.g. `[]`, `"oops"`) | `-32602` invalid params | preserved |
| `tools/call` with missing / non-string `name` | `-32602` invalid params | preserved |
| `tools/call` with non-object `arguments` (e.g. `"bad"`) | `-32602` invalid params | preserved |
| `review_pr` without a `pr_url` string | `-32602` invalid params | preserved |
| Valid shape but unknown method | `-32601` method not found | preserved |

Notifications (no `id`) stay response-free (202) even when malformed. Tool-execution failures — unknown tool name, GitHub API errors, upstream review errors — remain MCP `isError` results rather than protocol errors.

## How the score is computed

1. The LLM scores each dimension 0–100 from the diff (guided by CONTRIBUTING.md and the objective signals) and reports issues on the unified severity scale.
2. Python computes `health = Σ(score × weight) / Σ(weights of applicable dimensions)`.
3. The worst open severity caps the result (`blocker`→39, `critical`→59, `major`→84).
4. The verdict follows from health + severity counts — so the model cannot "talk its way" into an APPROVE.

## Technology Stack

- **Backend:** FastAPI, Uvicorn, httpx
- **AI/LLM:** OpenAI Responses API (`gpt-5.6-terra` by default, override with `OPENAI_MODEL`)
- **Frontend:** Pure HTML/CSS/JavaScript (no external UI libraries)

## Contributing

Contributions are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md), then pick an issue labelled [`good first issue`](https://github.com/himanshu748/reviewcheap/labels/good%20first%20issue) or [`help wanted`](https://github.com/himanshu748/reviewcheap/labels/help%20wanted). Please read the [Code of Conduct](CODE_OF_CONDUCT.md) and report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE)
