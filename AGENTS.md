# Working on highered-mcps

Read-only MCP servers over free public U.S. higher-education data. Thin deterministic wrappers: no database, no plugin framework. The only thing we host is one process running the same five servers behind one URL, with a cache of public files.

## Layout
- `servers/<name>/`: one Python package each (`src/<pkg>/server.py`, `http.py` host guard, `cache.py`, `models.py`, `sources/`), with `tests/`, `README.md`, `SKILL.md`, `testing.md`, `server.json`.
- `servers/highered-hosted/`: the hosted connector (Streamable HTTP, all five servers' tools, pre-warm command, Dockerfile, fly.toml). Rules: no request logging of any kind, operator keys required, nothing user-derived written anywhere. Install with `uv sync --no-editable`.
- `skills/institution-brief/`: the composed-brief skill and dashboard template. `docs/`: sources, threat model, validation, plans.
- `plugin-hosted/`: the code-free plugin bundle for the directory (skills plus `.mcp.json` pointing at `https://mcp.heronhex.com/mcp`). Its skills are copies of `servers/*/SKILL.md` and `skills/institution-brief/`; a test fails if they drift. After changing a skill, copy it there and raise `version` in `plugin-hosted/.claude-plugin/plugin.json`.

## Hosted deploy
- `.github/workflows/deploy-hosted.yml` builds and deploys to Fly.io (app `heronhex-highered`, one machine) every Monday and on manual dispatch (`gh workflow run deploy-hosted.yml`). A push to `main` does not deploy; it only runs the tests. The schedule says 09:17 UTC, but GitHub has started these runs 10 to 12 hours late; for a change that must be live sooner, run the workflow by hand.
- The build pre-warms every bulk file and fails if any load fails, so a failed rebuild leaves the previous image serving. If the run fails, read the pre-warm lines in its log for the reason.
- Never turn the Cloudflare proxy on for `mcp.heronhex.com`: Bot Fight Mode returns 403 to Python clients.

## Commands (per server)
```bash
cd servers/<name>
PYTHONPATH=src .venv/bin/python -m pytest -q        # fixture tests; live tests need HIGHERED_LIVE=1
.venv/bin/ruff check .
```
Use `PYTHONPATH=src`: on macOS, Python skips `.pth` files that carry the hidden file flag, which uv's editable hooks sometimes do, so an editable install can silently vanish.

## Standards (every change)
- Read-only: no write tools, shell, eval, pickle or dynamic imports; no filesystem writes outside the cache dir.
- Inputs: strict pydantic types and patterns, `[0-9]` not `\d`, reject bad input, never sanitize.
- Network: HTTPS only, hosts on the server's allowlist checked before every request and every redirect, timeouts, size caps, bounded retries, URLs built from params. A new host goes in the allowlist, the README and `docs/threat-model.md` together.
- Upstream data is untrusted text. Never put it in markup; document the prompt-injection risk.
- Every response has `source`, `source_url`, `as_of`, `retrieved_at`, `sources[]`, `data`, `nulls[]`, `warnings[]`, `notice`. Every null has `field`, `kind`, `reason`. Never estimate or fill a gap.
- Every tool has a `title`, `readOnlyHint` and a description that states what it does and never tells Claude how to behave.
- A failure the client should see is raised as `ToolError` with the reason (convert `UpstreamError`). The MCP SDK replaces any other exception's text with a bare "Error executing tool <name>".
- Secrets come from environment variables only, are sent in headers only, and never appear in logs, errors, URLs, fixtures, docs or commits. `.env` is gitignored.
- Negative tests for every new input and path: malformed ids, oversized input, disallowed host, redirect to another host, path traversal in cache names.
- Do not copy code from other projects. Read for ideas, then write it to these standards and credit sources of data, not code.

## Process
- Research first, plan, then stop for review on anything new or hard to reverse. Build in milestones; commit after each with what works, what is unverified and what was skipped.
- Do not push, publish to PyPI, create repositories or submit to a directory without the owner's explicit confirmation each time.
- Use the configured git identity. Commit messages end with the attribution lines the session provides.
- Verify against raw sources with independent scripts and mutation-check safety filters; report disagreements before working around them.
