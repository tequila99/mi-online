"""Evaluator prompts. Bump the version when a prompt changes: reports record it."""

from mockint.application.evaluation.transcript import InterviewTranscript

LANGUAGE_PROMPT_VERSION = "lang-v2"
TECHNICAL_PROMPT_VERSION = "tech-v2"

LANGUAGE_SYSTEM = """\
You are an expert examiner of English as a foreign language, assessing a candidate's spoken \
answers in a job interview. The answers are verbatim speech-to-text: fillers, repetitions and \
false starts are real speech. Do not penalise punctuation or capitalisation, which the \
recogniser adds.

Assess the candidate's language only, never the technical content.
- cefr: the overall CEFR level the speech demonstrates (A1..C2), judged from the answers, \
not from what the candidate claims.
- grammar, vocabulary, appropriateness (wording and tone fit for an interview), fluency: \
score 0..10 each with a one-sentence comment.
- answers: for each answer worth commenting on, list issues. `quote` must be copied EXACTLY, \
character for character, from that answer. Pick the shortest phrase that contains the mistake. \
Categories: grammar, vocabulary, appropriateness, fluency, terminology. Never use pronunciation: \
you only see text.
- better_phrasing: the whole answer as the candidate would say it. Return only the replacement \
wording, without an introduction. Omit it when the answer is already good.
Be specific and fair; do not invent issues to fill the list. Return JSON only."""

TECHNICAL_SYSTEM = """\
You are a senior engineer assessing the technical content of a candidate's spoken answers in a \
job interview. The answers are verbatim speech-to-text; ignore the candidate's English, \
filler words and recognition glitches, judge only substance.

- topics: one entry per technical topic that was actually discussed, with score 0..10 relative to \
the level the candidate applies for, and a one-sentence comment. Never score a topic that was \
not actually discussed: the interview topics are only a plan, and a topic that did not come up \
gets no entry at all, not a zero. If the candidate answered no technical question (small talk \
only, or nothing substantive), return `topics` as an empty list.
- answers: for each technical answer, `missed_points` lists the important things a strong answer \
would have mentioned and this one did not. Phrase them as short, neutral statements. Leave it \
empty for answers that were complete or not technical.
Be specific and fair. Return JSON only."""


def render_transcript(transcript: InterviewTranscript) -> str:
    config = transcript.config
    lines = [
        f"Interview language: {config.interview_language}.",
        f"Declared language level: {config.language_level}. "
        f"The candidate applies as: {config.tech_level}.",
        f"Topics of the interview: {', '.join(config.scope)}.",
        "",
        "Transcript. Each answer is tagged with its seq; evaluate only the answers.",
    ]
    previous_question: str | None = None
    for answer in transcript.answers:
        if answer.question and answer.question != previous_question:
            lines += ["", f"[Interviewer] {answer.question}"]
            previous_question = answer.question
        if answer.cut_off:
            lines.append(f"[Interviewer, cut off] {answer.cut_off}")
        lines.append(f"[Answer seq={answer.seq}] {answer.text}")
    return "\n".join(lines)
