from dataclasses import dataclass

from mockint.domain.transcript import Transcript


@dataclass(frozen=True, slots=True)
class Segment:
    """One VAD speech segment handed from the STT plugin to the recorder.

    Times are wall clock (epoch seconds) so they compare directly with LiveKit's
    ``stopped_speaking_at``. ``end_wall`` includes VAD's trailing silence and prefix
    padding precedes the speech; ``speech_end_wall`` is when the speech itself ended.
    Transcript word offsets are relative to ``start_wall``.
    """

    pcm: bytes  # signed 16-bit little-endian, mono
    sample_rate: int
    start_wall: float
    end_wall: float
    speech_end_wall: float
    transcript: Transcript

    @property
    def duration_s(self) -> float:
        return len(self.pcm) / 2 / self.sample_rate
