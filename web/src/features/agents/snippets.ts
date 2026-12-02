const shellQuote = (value: string): string => "'" + value.replaceAll("'", "'\\''") + "'"

export function snippets(url: string): Record<string, string> {
  const json = (value: unknown) => JSON.stringify(value, null, 2)
  return {
    'Claude Code': 'claude mcp add-json --scope user mockint ' + shellQuote(JSON.stringify({
      type: 'http', url, headers: { Authorization: 'Bearer ${MOCKINT_TOKEN}' },
    })),
    Cursor: json({ mcpServers: { mockint: { url, headers: { Authorization: 'Bearer ${env:MOCKINT_TOKEN}' } } } }),
    Codex: '[mcp_servers.mockint]\nurl = ' + json(url) + '\nbearer_token_env_var = "MOCKINT_TOKEN"',
    pi: json({ mcpServers: { mockint: { url, headers: { Authorization: 'Bearer <MOCKINT_TOKEN>' } } } }),
    opencode: json({ mcp: { mockint: { type: 'remote', url, oauth: false,
      headers: { Authorization: 'Bearer {env:MOCKINT_TOKEN}' } } } }),
  }
}
