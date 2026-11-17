/**
 * Turns a transcript plus the evaluator's issue spans into renderable segments.
 *
 * Span offsets are Unicode code points (ADR-001 R7), while JS strings are UTF-16, so an
 * emoji or a rare character shifts every later offset when sliced naively. Everything here
 * works on code point arrays.
 */

export interface SpanLike {
  start: number
  end: number
}

export interface Segment {
  text: string
  /** Indexes into the input issues that cover this piece; empty for plain text. */
  issues: number[]
}

export function segmentText(text: string, issues: readonly SpanLike[]): Segment[] {
  const chars = Array.from(text)
  const length = chars.length

  const clamped = issues.map((issue) => ({
    start: Math.min(Math.max(issue.start, 0), length),
    end: Math.min(Math.max(issue.end, 0), length),
  }))

  // Every place where a span starts or ends splits the text; overlaps fall out naturally.
  const cuts = new Set<number>([0, length])
  for (const span of clamped) {
    if (span.start < span.end) {
      cuts.add(span.start)
      cuts.add(span.end)
    }
  }
  const points = [...cuts].sort((a, b) => a - b)

  const segments: Segment[] = []
  for (let i = 0; i < points.length - 1; i++) {
    const from = points[i]!
    const to = points[i + 1]!
    if (from === to) {
      continue
    }
    const covering = clamped.flatMap((span, index) =>
      span.start < span.end && span.start <= from && span.end >= to ? [index] : [],
    )
    segments.push({ text: chars.slice(from, to).join(''), issues: covering })
  }
  return segments
}

export const CATEGORY_LABELS: Record<string, string> = {
  grammar: 'Грамматика',
  vocabulary: 'Лексика',
  appropriateness: 'Уместность',
  fluency: 'Беглость',
  terminology: 'Терминология',
  pronunciation: 'Произношение',
}

export function categoryLabel(category: string): string {
  return CATEGORY_LABELS[category] ?? category
}
