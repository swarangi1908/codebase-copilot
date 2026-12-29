# MCP server

Gives Claude or an IDE the tools the web app uses: `list_repos`, `search_code`, `get_symbol`,
`read_file`, `find_callers`, `list_dir` and `ask_repo`. They only read repos that are already
indexed. Start the stack first with `docker compose up -d`.

## Claude Desktop on Windows

Open **Settings > Developer > Edit Config**, add this, then quit Claude Desktop fully and reopen it:

```json
{
  "mcpServers": {
    "codebase-copilot": {
      "command": "wsl.exe",
      "args": [
        "-d", "Ubuntu", "--",
        "docker", "exec", "-i", "codebase-copilot-mcp-1", "python", "-m", "copilot_mcp"
      ]
    }
  }
}
```

On macOS or Linux, use `"command": "docker"` with the arguments from `exec` onwards.

## IDEs

Point the IDE at `http://localhost:8001/mcp`. For Claude Code:

```bash
claude mcp add --transport http codebase-copilot http://localhost:8001/mcp
```
