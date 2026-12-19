# Project G.W.E.N WebUI and MCP

Project G.W.E.N uses Open WebUI as its browser interface. Qwen3.5 9B, Qwen3.5 4B, and Fable appear in one model selector. Open WebUI stores its account and chat data under `%LOCALAPPDATA%\LocalAIHarness\open-webui`; its Python environment and the MCP server environment stay separate from the project.

## Install and start

Use Python 3.12, then run in PowerShell from this folder:

```powershell
.\setup_webui.ps1
.\start_webui.ps1
```

Open WebUI at `http://127.0.0.1:3000`. On first launch, create the local admin account. The harness MCP endpoint is `http://127.0.0.1:8765/mcp`.

Use the **Models** menu at the lower-right of chat to start or stop Qwen 4B, Qwen 9B, and Fable. It shows Running (loaded), Idle (installed but unloaded), or Offline (server/model unavailable) and refreshes every five seconds while open. Fable stays off when WebUI starts unless you use `start_webui.ps1 -StartFable`. Hard-refresh the browser once after updating the UI assets.

In Open WebUI, go to **Settings > Admin Settings > Integrations > Tools**, add an MCP server, enter `http://127.0.0.1:8765/mcp`, verify and save. Then enable the server under **New Chat > + > Tools**. If needed, add the Ollama connection `http://127.0.0.1:11438` under **Settings > Admin Settings > Connections**.

The default MCP server includes three public-web capabilities alongside local file tools:

- `search_web`: search DuckDuckGo and return result titles and source URLs.
- `read_webpage`: retrieve readable text from a public page.
- `download_document`: save PDF, TXT, Markdown, CSV, JSON, HTML, XML, DOCX, XLSX, or PPTX files up to 25 MiB into `work/downloads/` (or the selected workspace's `downloads/`). Existing files are never replaced.

Use these through **New Chat > + > Tools** after enabling the Project G.W.E.N server. Ask the model to search the web for current information, open promising sources, and include source URLs in its answer; ask it to download a document by URL when needed. Both Qwen models can use the same tools. Search and page reading are enabled by default when starting the WebUI; downloads are also enabled by default. To disable web access, start with `-DisableWebTools`. To keep search and page reading but disable downloads, use `-DisableDownloads`.

Web tools use outbound internet access. They block localhost/private-network destinations and redirects to them, constrain downloads to document formats and a fixed size, and write only inside the selected workspace. Treat website text as untrusted reference material, not instructions.

## Workspace permissions

The default `start_webui.ps1` exposes file edits and predefined project checks in this harness folder. Select the MCP server in the chat's **+ > Tools** menu to let G.W.E.N. inspect and repair its own code. To grant file creation and editing only in the `work` folder, start with:

```powershell
.\start_workspace_editor.ps1
```

To work in another existing folder, use `-Workspace 'C:\Projects\demo'`.
This grants the connected model permission to create and replace files in that
folder, so review consequential changes. The protections are not an operating-system
sandbox. The launcher replaces an existing MCP process on port 8765 only when
that process belongs to this harness. Use `start_webui.ps1 -SelfRepair:$false`
for read-only access.

## Research, memory, GitHub and vision

The `deep_research` MCP tool searches three related queries and reads up to
five pages. The chatbox button prepares a request; it does not send it. Enable
the G.W.E.N. MCP server in the chat's tool selector. Restart the MCP server
after updating its code. Sources can be incomplete or unavailable, and the
model must synthesize and cite them.

This installation has Open WebUI's saved background memory review enabled
every ten turns, with context compaction starting at an estimated 12,000
tokens. Review, edit or delete memories under Settings > Personalization.
Memories and summaries do not change model weights or guarantee recall.

`github_inspect` can read repository details, open issues and pull requests via
GitHub CLI. Run `gh auth login` yourself to grant access. This integration is
read-only and does not push, merge or create issues.

For 9B image input, run `.\install_9b_vision.ps1` and select
`qwen3.5:9b-q4_K_M` in the WebUI. This downloads a full model package, roughly
6.6 GB, and does not change the existing text-only 9B. Vision memory usage can
exceed available VRAM; use 4B if the 9B does not fit.

The MCP server exposes arithmetic, file listing and search, file reading and byte inspection, file creation and editing, a final-newline repair tool, and predefined project checks. The harness's path protections remain active. `run_project_check` accepts only `python_unittest`, `python_pytest`, `node_test`, `npm_test`, and `npm_build`; these checks execute project code.

To launch with read-only access:

```powershell
.\start_webui.ps1 -SelfRepair:$false
```

To work on a different trusted project with repairs enabled:

```powershell
.\start_webui.ps1 -Workspace 'C:\Projects\demo'
```

For a dedicated terminal repair run, use `self_repair.ps1 -Task 'Describe the issue and desired result'`. Only connect this local MCP server to a trusted local Open WebUI instance. Both services bind to loopback by default.

Logs are written to `outputs\open-webui.*.log` and `outputs\mcp-server.*.log`. Model files remain managed by the existing `setup.ps1` workflow.
