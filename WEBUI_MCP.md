# Local WebUI and MCP

This optional layer adds an Open WebUI browser interface and connects it to the harness's private Ollama server. Both installed local models (Qwen3.5 9B and Qwen3.5 4B) appear in the same model selector. Open WebUI stores its account and chat data under `%LOCALAPPDATA%\LocalAIHarness\open-webui`; its Python environment and the MCP server environment stay separate from the harness.

## Install and start

Use Python 3.12, then run in PowerShell from this folder:

```powershell
.\setup_webui.ps1
.\start_webui.ps1
```

Open WebUI at `http://127.0.0.1:3000`. On first launch, create the local admin account. The expanded harness MCP endpoint is `http://127.0.0.1:8767/mcp`. The older endpoint on port 8765 is left untouched if it is already running.

In Open WebUI, go to **Settings > Admin Settings > Integrations > Tools**, add an MCP server, enter `http://127.0.0.1:8767/mcp`, verify and save. Then enable the new server under **New Chat > + > Tools**. The model selector should show both local models. If needed, add the Ollama connection `http://127.0.0.1:11438` under **Settings > Admin Settings > Connections**.

The default MCP server includes three public-web capabilities alongside local file tools:

- `search_web`: search DuckDuckGo and return result titles and source URLs.
- `read_webpage`: retrieve readable text from a public page.
- `download_document`: save PDF, TXT, Markdown, CSV, JSON, HTML, XML, DOCX, XLSX, or PPTX files up to 25 MiB into `work/downloads/` (or the selected workspace's `downloads/`). Existing files are never replaced.

Use these through **New Chat > + > Tools** after enabling the Local AI Harness server. Ask the model to search the web for current information, open promising sources, and include source URLs in its answer; ask it to download a document by URL when needed. Both Qwen models can use the same tools. Search and page reading are enabled by default when starting the WebUI; downloads are also enabled by default. To disable web access, start with `-DisableWebTools`. To keep search and page reading but disable downloads, use `-DisableDownloads`.

Web tools use outbound internet access. They block localhost/private-network destinations and redirects to them, constrain downloads to document formats and a fixed size, and write only inside the selected workspace. Treat website text as untrusted reference material, not instructions.

## Workspace permissions

The MCP server defaults to read-only access to the harness `work/` directory. It exposes arithmetic, file listing, text search, and file reading. The harness's path protections remain active. It does not expose command execution.

To also allow creating new files:

```powershell
.\start_webui.ps1 -AllowWrite
```

To allow editing/replacing existing files as well:

```powershell
.\start_webui.ps1 -AllowWrite -AllowOverwrite
```

To select another workspace, pass its path explicitly, for example `-Workspace 'C:\Projects\demo'`. Only connect this local MCP server to a trusted local Open WebUI instance. Both services bind to loopback by default.

Logs are written to `outputs\open-webui.*.log` and `outputs\mcp-server.*.log`. Model files remain managed by the existing `setup.ps1` workflow.
