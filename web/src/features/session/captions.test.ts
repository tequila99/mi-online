import { describe, expect, it } from 'vitest'

import { requestPayload, upsertCaption, type Caption } from './captions'

const line = (id: string, text: string, final = false, who: Caption['who'] = 'interviewer'): Caption => ({
  id,
  who,
  text,
  final,
})

describe('upsertCaption', () => {
  it('appends new segments in arrival order', () => {
    const list = upsertCaption(upsertCaption([], line('a', 'Hello')), line('b', 'Hi', true, 'you'))
    expect(list.map((c) => c.id)).toEqual(['a', 'b'])
  })

  it('replaces the text of a segment that keeps streaming', () => {
    let list = upsertCaption([], line('a', 'Tell me'))
    list = upsertCaption(list, line('b', 'ok', true, 'you'))
    list = upsertCaption(list, line('a', 'Tell me about yourself', true))
    expect(list).toEqual([line('a', 'Tell me about yourself', true), line('b', 'ok', true, 'you')])
  })

  it('keeps only the latest lines', () => {
    let list: Caption[] = []
    for (const id of ['1', '2', '3', '4', '5']) {
      list = upsertCaption(list, line(id, id), 3)
    }
    expect(list.map((c) => c.id)).toEqual(['3', '4', '5'])
  })

  it('does not mutate the input', () => {
    const before = [line('a', 'x')]
    upsertCaption(before, line('a', 'y'))
    expect(before[0]?.text).toBe('x')
  })
})

describe('requestPayload', () => {
  it('serialises the kind the agent expects', () => {
    expect(JSON.parse(requestPayload('simplify'))).toEqual({ kind: 'simplify' })
  })
})
