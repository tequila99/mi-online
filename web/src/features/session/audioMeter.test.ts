import { describe, expect, it } from 'vitest'
import { speechBands } from './audioMeter'

function analyserFor(fill: (bins: Uint8Array) => void): AnalyserNode {
  return {
    context: { sampleRate: 48000 }, fftSize: 512,
    getByteFrequencyData: fill,
  } as unknown as AnalyserNode
}

describe('speech spectrum', () => {
  it('stays quiet on silence and follows a signal in its frequency band', () => {
    const bins = new Uint8Array(256)
    expect(speechBands(analyserFor(data => data.fill(0)), bins)).toEqual(Array(7).fill(0))
    const low = speechBands(analyserFor(data => { data.fill(0); data[2] = 255 }), bins)
    const high = speechBands(analyserFor(data => { data.fill(0); data[40] = 255 }), bins)
    expect(low[0]).toBeGreaterThan(0)
    expect(low[6]).toBe(0)
    expect(high[0]).toBe(0)
    expect(high[6]).toBeGreaterThan(0)
    expect([...low, ...high].every(value => value >= 0 && value <= 1)).toBe(true)
  })
})
