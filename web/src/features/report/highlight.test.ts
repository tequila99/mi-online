import { describe, expect, it } from 'vitest'

import { categoryLabel, segmentText } from './highlight'

describe('segmentText', () => {
  it('returns the text as one plain segment when there are no issues', () => {
    expect(segmentText('Hello there', [])).toEqual([{ text: 'Hello there', issues: [] }])
  })

  it('returns nothing for an empty text', () => {
    expect(segmentText('', [{ start: 0, end: 3 }])).toEqual([])
  })

  it('splits around one issue', () => {
    expect(segmentText('I am working since morning', [{ start: 2, end: 12 }])).toEqual([
      { text: 'I ', issues: [] },
      { text: 'am working', issues: [0] },
      { text: ' since morning', issues: [] },
    ])
  })

  it('handles an issue at the very start and at the very end', () => {
    expect(segmentText('abcdef', [{ start: 0, end: 2 }, { start: 4, end: 6 }])).toEqual([
      { text: 'ab', issues: [0] },
      { text: 'cd', issues: [] },
      { text: 'ef', issues: [1] },
    ])
  })

  it('keeps adjacent issues as separate segments', () => {
    expect(segmentText('abcd', [{ start: 0, end: 2 }, { start: 2, end: 4 }])).toEqual([
      { text: 'ab', issues: [0] },
      { text: 'cd', issues: [1] },
    ])
  })

  it('lists both issues on the overlapping part', () => {
    expect(segmentText('abcdefgh', [{ start: 1, end: 5 }, { start: 3, end: 7 }])).toEqual([
      { text: 'a', issues: [] },
      { text: 'bc', issues: [0] },
      { text: 'de', issues: [0, 1] },
      { text: 'fg', issues: [1] },
      { text: 'h', issues: [] },
    ])
  })

  it('counts code points, not UTF-16 units', () => {
    // "😀" is one code point but two UTF-16 units: a naive slice would cut it in half.
    const text = '😀 I go home'
    expect(segmentText(text, [{ start: 2, end: 6 }])).toEqual([
      { text: '😀 ', issues: [] },
      { text: 'I go', issues: [0] },
      { text: ' home', issues: [] },
    ])
  })

  it('clamps spans that run past the text and drops empty ones', () => {
    expect(
      segmentText('abc', [{ start: 1, end: 99 }, { start: 2, end: 2 }, { start: -4, end: 0 }]),
    ).toEqual([
      { text: 'a', issues: [] },
      { text: 'bc', issues: [0] },
    ])
  })

  it('joins back into the original text whatever the spans are', () => {
    const text = 'Uh, it\'s going good 😀 I am working since morning'
    const spans = [{ start: 14, end: 18 }, { start: 5, end: 9 }, { start: 16, end: 30 }]
    expect(
      segmentText(text, spans)
        .map((s) => s.text)
        .join(''),
    ).toBe(text)
  })
})

describe('categoryLabel', () => {
  it('translates known categories and passes unknown ones through', () => {
    expect(categoryLabel('grammar')).toBe('Грамматика')
    expect(categoryLabel('new-one')).toBe('new-one')
  })
})
