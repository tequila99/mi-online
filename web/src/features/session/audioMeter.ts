/** Seven frequency bands covering the main speech range, normalized to 0..1. */
export function speechBands(analyser: AnalyserNode, bins: Uint8Array<ArrayBuffer>): number[] {
  analyser.getByteFrequencyData(bins)
  const edges = [100, 200, 350, 600, 1000, 1700, 2800, 5000]
  const hzPerBin = analyser.context.sampleRate / analyser.fftSize
  return edges.slice(0, -1).map((low, index) => {
    const start = Math.max(0, Math.floor(low / hzPerBin))
    const end = Math.min(bins.length, Math.max(start + 1, Math.ceil(edges[index + 1]! / hzPerBin)))
    let sum = 0
    for (let bin = start; bin < end; bin++) sum += bins[bin] ?? 0
    return Math.sqrt(sum / Math.max(1, end - start) / 255)
  })
}
