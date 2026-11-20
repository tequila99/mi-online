"""Separate spoken text from a private hint in the same model stream."""

HINT_SEPARATOR = "[[HINT]]"

HINT_INSTRUCTIONS = (
    "Output your normal short spoken interviewer reply first, with no labels. "
    f"Then write {HINT_SEPARATOR} exactly once, followed by a short private sample answer "
    "to the question you just asked. After the separator, write from the candidate's point of "
    "view, at their CEFR level and in the interview language. Use facts from their CV or "
    "the conversation, or make clear the answer is hypothetical. If your spoken reply "
    "does not ask the candidate for a response, output the separator and nothing after it. "
    "The candidate can read the sample answer, but the interviewer never says it."
)


class ReplyStream:
    def __init__(self) -> None:
        self._tail = ""
        self._hint: list[str] = []
        self.separated = False

    def push(self, text: str) -> str:
        if self.separated:
            self._hint.append(text)
            return ""
        spoken, separator, hint = (self._tail + text).partition(HINT_SEPARATOR)
        if separator:
            self._hint.append(hint)
            self._tail = ""
            self.separated = True
            return spoken
        # Keep only a suffix that could still become the separator in the next chunk.
        keep = next(
            (
                size
                for size in range(min(len(spoken), len(HINT_SEPARATOR) - 1), 0, -1)
                if spoken.endswith(HINT_SEPARATOR[:size])
            ),
            0,
        )
        self._tail = spoken[-keep:] if keep else ""
        return spoken[:-keep] if keep else spoken

    def answer(self) -> str:
        return "".join(self._hint).strip()[:1400]
