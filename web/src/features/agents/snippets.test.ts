import { expect, it } from 'vitest'

import { snippets } from './snippets'

it('builds a Streamable HTTP configuration for each supported client', () => {
  const url = 'https://mockint.test/mcp'
  const configs = snippets(url)
  expect(Object.keys(configs)).toEqual(['Claude Code', 'Cursor', 'Codex', 'pi', 'opencode'])
  for (const config of Object.values(configs)) {
    expect(config).toContain(url)
    expect(config).toContain('MOCKINT_TOKEN')
    expect(config).not.toContain('mki_pat_')
  }
  expect(configs.Codex).toContain('bearer_token_env_var = "MOCKINT_TOKEN"')
  expect(configs.Cursor).toContain('Bearer ${env:MOCKINT_TOKEN}')
  expect(configs.pi).toContain('Bearer <MOCKINT_TOKEN>')
  expect(configs.opencode).toContain('Bearer {env:MOCKINT_TOKEN}')
})
