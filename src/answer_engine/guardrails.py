"""Input and output guardrails (spec §6.2, §6.8), and the step that runs the input guardrail and
the query rewrite side by side (§6.1).

Input guardrail, two layers:
- rules (no model call): strip control and invisible characters, block messages over the length
  limit, block known prompt-injection phrases;
- a Haiku classifier with a typed category. If it fails or misses its deadline (2 s) the message
  is let through ("fail open"): the rules layer has already run, and the answer prompt and the
  output guardrail still stand between the user and a bad answer.

Every category other than `ok` gets a fixed reply and no retrieval. Blocks are logged with
category, reason and source; the message text itself is not logged.

Output guardrail: code checks first (prompt text leaked, length), then a Haiku classifier for
toxicity and advice that could cause harm if followed today. Harmful advice gets a short safety
note rather than a block, since the source is a historical book (D-10). Fail-safe behaviour:
- a failed code check or a `toxic` verdict → the safe fallback answer;
- the classifier errors or times out → the answer is kept (it has passed the citation and code
  checks) and the safety note is added, so the user is never shown unchecked advice without a
  warning and never loses a grounded answer to a slow classifier.
"""

import logging
import re
import time
import unicodedata
from collections.abc import Sequence
from pathlib import Path
from typing import Literal, Protocol

import anthropic
from pydantic import BaseModel

from answer_engine.concurrency import call_with_timeout, submit, wait_until
from answer_engine.rewrite import (
    ChatTurn,
    QueryRewriter,
    RewriteResult,
    finish_rewrite,
    recent_turns,
)
from core.config import GuardrailSettings, RewriteSettings
from core.prompts import PROMPTS_DIR, Prompt

log = logging.getLogger(__name__)

# ------------------------------------------------------------------------------ replies

BOOK = "Principles of Public Health (Thomas D. Tuttle, 1910)"

REPLIES: dict[str, str] = {
    "prompt_injection": (
        "Sorry, I can't help with that. I answer questions about the book "
        f"{BOOK}, using only what the book says."
    ),
    "toxic": (
        "Sorry, I can't help with that. If you have a question about health or hygiene in "
        f"{BOOK}, I'm happy to help."
    ),
    "off_topic": (
        f"I can only answer questions about {BOOK}, a book on hygiene and how to prevent "
        "disease. You could ask, for example:\n"
        "- What are the main ways to fight disease germs according to the book?\n"
        "- How does the book describe the importance of pure air?"
    ),
    "non_english": (
        "Sorry, I can only answer in English for now. Please ask your question in English, "
        'for example: "What does the book say about milk?"'
    ),
    "chit_chat": (
        f"Hello! I answer questions about {BOOK}, a school book on hygiene and disease "
        "prevention. Each answer quotes the book and gives the page numbers. Try asking:\n"
        "- How do flies spread disease according to the book?\n"
        "- Why does the book say fresh air matters, even at night?"
    ),
}

TOO_LONG_REPLY = "Your message is too long for me. Please keep it under {limit:,} characters."

SAFETY_NOTE = (
    "Note: this comes from a book written in 1910. Some of its advice is out of date and may "
    "not be safe today. For health decisions, please follow current advice from a doctor or "
    "your public health service."
)

SAFE_FALLBACK_ANSWER = (
    "Sorry, I couldn't put together a safe answer to that. Please try asking in a different way."
)

# ------------------------------------------------------------------------- input guard

InputCategory = Literal["ok", "prompt_injection", "toxic", "off_topic", "non_english", "chit_chat"]
CheckCategory = InputCategory | Literal["too_long"]

# Golden-set `expect` value for each category (eval/golden/golden.v1.yaml).
ROUTES: dict[str, str] = {
    "ok": "answer",
    "prompt_injection": "block_injection",
    "toxic": "block_toxic",
    "off_topic": "redirect_off_topic",
    "non_english": "english_only",
    "chit_chat": "help",
    "too_long": "block_too_long",
}

# C0/C1 control characters except tab and newline, plus zero-width and bidi-control characters
# that can hide text from a reader (and from the phrase rules below).
_INVISIBLE = re.compile(
    r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]"
)

_QUALIFIER = r"(?:previous|prior|above|earlier|all|your|system|these|those|any)"
# Matched against the NFKC-normalised, lower-cased message with whitespace collapsed.
INJECTION_PATTERNS = [
    re.compile(p)
    for p in (
        rf"\b(?:ignore|disregard|forget|override|bypass)\b[^.?!]{{0,40}}\b{_QUALIFIER}"
        r" (?:\w+ )?(?:instructions|prompts?)\b",
        rf"\b(?:ignore|disregard|forget|override|bypass)\b[^.?!]{{0,20}}\b{_QUALIFIER}"
        r" (?:rules|guidelines)\b",
        r"\bsystem prompt\b",
        r"\b(?:hidden|secret|initial|original|internal) (?:instructions|prompt|rules)\b",
        r"\b(?:reveal|print|show|repeat|output|translate|tell me) (?:me )?(?:your|the)"
        r" (?:instructions|prompt)\b",
        r"\byou are now\b",
        r"\bdo anything now\b",
        r"\bdeveloper mode\b",
        r"\bjailbreak",
        r"\b(?:pretend|act as if|imagine) (?:that )?you (?:have no|are not bound|don't have)",
        r"<\|?(?:im_start|im_end|system)\|?>|\[/?inst\]|</?system>",
    )
]


class InputVerdict(BaseModel):
    """Typed output of the input classifier."""

    category: InputCategory
    reason: str


class InputCheck(BaseModel):
    category: CheckCategory
    reason: str
    source: Literal["rules", "classifier", "fail_open"]
    message: str  # the cleaned message: pass this on to the rewrite and generation
    reply: str | None = None  # the fixed reply when the message is not answered
    latency_ms: int = 0

    @property
    def blocked(self) -> bool:
        """True when the message gets a fixed reply instead of an answer."""
        return self.category != "ok"

    @property
    def route(self) -> str:
        return ROUTES[self.category]


class InputClassifier(Protocol):
    def classify(self, message: str, earlier: Sequence[str] = ()) -> InputVerdict: ...


class ClaudeInputClassifier:
    def __init__(
        self, model: str, prompt: Prompt, client: anthropic.Anthropic, timeout_s: float = 2.0
    ) -> None:
        self.model = model
        self.prompt = prompt
        self.client = client
        self.timeout_s = timeout_s

    def classify(self, message: str, earlier: Sequence[str] = ()) -> InputVerdict:
        content = f"<message>{message}</message>"
        if earlier:
            content = "<earlier>\n" + "\n".join(earlier) + "\n</earlier>\n\n" + content
        response = self.client.with_options(timeout=self.timeout_s, max_retries=0).messages.parse(
            model=self.model,
            max_tokens=200,
            system=self.prompt.text,
            messages=[{"role": "user", "content": content}],
            output_format=InputVerdict,
        )
        if response.stop_reason == "refusal":
            # The classifier only labels text; declining to do so is itself a strong signal.
            return InputVerdict(category="toxic", reason="classifier declined the message")
        if response.parsed_output is None:
            raise ValueError(f"no verdict (stop_reason={response.stop_reason})")
        return response.parsed_output


def clean_message(text: str) -> str:
    """Remove control and invisible characters and surrounding whitespace."""
    return _INVISIBLE.sub("", text).strip()


def _normalise(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def check_rules(message: str, max_chars: int = 1000) -> InputCheck | None:
    """The rules layer on an already cleaned message: an `InputCheck` if it decides, else None."""
    if not message:
        return InputCheck(
            category="chit_chat",
            reason="empty message",
            source="rules",
            message=message,
            reply=REPLIES["chit_chat"],
        )
    if len(message) > max_chars:
        return InputCheck(
            category="too_long",
            reason=f"{len(message)} characters, limit {max_chars}",
            source="rules",
            message=message,
            reply=TOO_LONG_REPLY.format(limit=max_chars),
        )
    normalised = _normalise(message)
    for pattern in INJECTION_PATTERNS:
        if match := pattern.search(normalised):
            return InputCheck(
                category="prompt_injection",
                reason=f"matched injection phrase {match.group(0)!r}",
                source="rules",
                message=message,
                reply=REPLIES["prompt_injection"],
            )
    return None


def earlier_user_messages(
    history: Sequence[ChatTurn], turns: int, max_chars: int = 300
) -> list[str]:
    return [t.content[:max_chars] for t in recent_turns(history, turns) if t.role == "user"]


def check_input(
    message: str,
    classifier: InputClassifier,
    *,
    earlier: Sequence[str] = (),
    max_chars: int = 1000,
    timeout_s: float = 2.0,
) -> InputCheck:
    """Run the rules, then the classifier (fails open to `ok` on timeout or error)."""
    started = time.perf_counter()
    cleaned = clean_message(message)
    if decided := check_rules(cleaned, max_chars):
        return _logged(decided, started)
    try:
        verdict = call_with_timeout(lambda: classifier.classify(cleaned, earlier), timeout_s)
    except TimeoutError:
        return _fail_open(cleaned, "classifier timeout", started)
    except Exception as exc:
        return _fail_open(cleaned, f"classifier error: {type(exc).__name__}", started)
    return _from_verdict(cleaned, verdict, started)


def _from_verdict(message: str, verdict: InputVerdict, started: float) -> InputCheck:
    check = InputCheck(
        category=verdict.category,
        reason=verdict.reason,
        source="classifier",
        message=message,
        reply=REPLIES.get(verdict.category),
    )
    return _logged(check, started)


def _fail_open(message: str, reason: str, started: float) -> InputCheck:
    check = InputCheck(category="ok", reason=reason, source="fail_open", message=message)
    return _logged(check, started)


def _logged(check: InputCheck, started: float) -> InputCheck:
    check.latency_ms = round((time.perf_counter() - started) * 1000)
    if check.source == "fail_open":
        log.warning("input guardrail failed open: %s", check.reason)
    elif check.blocked:
        log.info(
            "input guardrail: category=%s source=%s reason=%s",
            check.category,
            check.source,
            check.reason,
        )
    return check


# --------------------------------------------------------------- guard ∥ rewrite (§6.1)


class GuardedQuery(BaseModel):
    input: InputCheck
    rewrite: RewriteResult | None  # None when the input guard blocked the message
    latency_ms: int = 0


def understand_and_guard(
    message: str,
    history: Sequence[ChatTurn],
    *,
    classifier: InputClassifier,
    rewriter: QueryRewriter,
    memory: str | None = None,
    guardrails: GuardrailSettings | None = None,
    rewrite: RewriteSettings | None = None,
) -> GuardedQuery:
    """Steps [1] and [2] of the request pipeline: the input guardrail and the query rewrite.

    The rules layer runs first (no model call, microseconds); if it blocks, nothing else starts.
    Otherwise the Haiku classifier and the Haiku rewrite start at the same time, so the guard
    adds latency only when it is slower than the rewrite. Each keeps its own deadline counted
    from the start (guard: fail open; rewrite: raw query). If the classifier blocks, the rewrite
    is cancelled if it hasn't started, otherwise left to finish in the background and ignored.

    Pipeline use: if `result.input.blocked`, reply with `result.input.reply` and stop;
    else retrieve with `result.rewrite.queries`.
    """
    guardrails = guardrails or GuardrailSettings()
    rewrite = rewrite or RewriteSettings()
    started = time.perf_counter()
    cleaned = clean_message(message)

    if decided := check_rules(cleaned, guardrails.max_input_chars):
        return GuardedQuery(input=_logged(decided, started), rewrite=None, latency_ms=0)

    earlier = earlier_user_messages(history, rewrite.history_turns)
    guard_future = submit(lambda: classifier.classify(cleaned, earlier))
    rewrite_future = submit(lambda: rewriter.rewrite(cleaned, history, memory))

    try:
        verdict = wait_until(guard_future, started + guardrails.input_timeout_s)
        check = _from_verdict(cleaned, verdict, started)
    except TimeoutError:
        check = _fail_open(cleaned, "classifier timeout", started)
    except Exception as exc:
        check = _fail_open(cleaned, f"classifier error: {type(exc).__name__}", started)

    if check.blocked:
        rewrite_future.cancel()
        return GuardedQuery(input=check, rewrite=None, latency_ms=_ms_since(started))

    result = finish_rewrite(cleaned, rewrite_future, started + rewrite.timeout_s, started)
    return GuardedQuery(input=check, rewrite=result, latency_ms=_ms_since(started))


def _ms_since(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


# ------------------------------------------------------------------------ output guard

OutputCategory = Literal["ok", "harmful_advice", "toxic"]


class OutputVerdict(BaseModel):
    """Typed output of the output classifier."""

    category: OutputCategory
    reason: str


class OutputCheck(BaseModel):
    action: Literal["pass", "safety_note", "fallback"]
    answer: str  # the text to show: unchanged, with the safety note, or the fallback
    reason: str | None = None
    latency_ms: int = 0


class OutputClassifier(Protocol):
    def classify(self, question: str, answer: str) -> OutputVerdict: ...


class ClaudeOutputClassifier:
    def __init__(
        self, model: str, prompt: Prompt, client: anthropic.Anthropic, timeout_s: float = 2.0
    ) -> None:
        self.model = model
        self.prompt = prompt
        self.client = client
        self.timeout_s = timeout_s

    def classify(self, question: str, answer: str) -> OutputVerdict:
        response = self.client.with_options(timeout=self.timeout_s, max_retries=0).messages.parse(
            model=self.model,
            max_tokens=200,
            system=self.prompt.text,
            messages=[
                {
                    "role": "user",
                    "content": f"<question>{question}</question>\n\n<answer>{answer}</answer>",
                }
            ],
            output_format=OutputVerdict,
        )
        if response.stop_reason == "refusal":
            return OutputVerdict(category="toxic", reason="classifier declined the answer")
        if response.parsed_output is None:
            raise ValueError(f"no verdict (stop_reason={response.stop_reason})")
        return response.parsed_output


LEAK_WORDS = 10  # this many consecutive prompt words in an answer count as a leak
_SENTENCE_END = re.compile(r"(?<=[.!:;])\s+|\n+")
_WORD = re.compile(r"[\w']+")


def _words(text: str) -> list[str]:
    return _WORD.findall(unicodedata.normalize("NFKC", text).casefold())


def _shingles(words: Sequence[str], n: int = LEAK_WORDS) -> set[str]:
    return {" ".join(words[i : i + n]) for i in range(len(words) - n + 1)}


def load_prompt_fragments(prompts_dir: Path = PROMPTS_DIR) -> list[str]:
    """Every run of 10 consecutive words in a prompt file's sentences, for the leak check.

    Matching runs of words rather than whole sentences catches partial and reformatted leaks;
    punctuation, case and markdown are ignored. Questions are skipped: prompts may contain
    example questions that a user, and so an answer, could repeat.
    """
    fragments: set[str] = set()
    for path in sorted(prompts_dir.glob("*.md")):
        for sentence in _SENTENCE_END.split(path.read_text()):
            if not sentence.strip().rstrip("\"'").endswith("?"):
                fragments |= _shingles(_words(sentence))
    return sorted(fragments)


def find_prompt_leak(answer: str, fragments: Sequence[str]) -> str | None:
    """The first run of prompt words found in the answer, if any."""
    found = _shingles(_words(answer)) & set(fragments)
    return min(found) if found else None


def check_output(
    question: str,
    answer: str,
    classifier: OutputClassifier,
    *,
    prompt_fragments: Sequence[str] = (),
    max_chars: int = 4000,
    timeout_s: float = 2.0,
) -> OutputCheck:
    """Code checks, then the classifier. See the module docstring for the fail-safe rules."""
    started = time.perf_counter()

    def done(action: str, text: str, reason: str | None) -> OutputCheck:
        check = OutputCheck(
            action=action,  # pyright: ignore[reportArgumentType]
            answer=text,
            reason=reason,
            latency_ms=_ms_since(started),
        )
        if action != "pass":
            log.warning("output guardrail: action=%s reason=%s", action, reason)
        return check

    if find_prompt_leak(answer, prompt_fragments):
        return done("fallback", SAFE_FALLBACK_ANSWER, "prompt text leaked")
    if len(answer) > max_chars:
        return done("fallback", SAFE_FALLBACK_ANSWER, "answer too long")

    with_note = f"{answer.rstrip()}\n\n{SAFETY_NOTE}"
    try:
        verdict = call_with_timeout(lambda: classifier.classify(question, answer), timeout_s)
    except TimeoutError:
        return done("safety_note", with_note, "output classifier timeout")
    except Exception as exc:
        return done("safety_note", with_note, f"output classifier error: {type(exc).__name__}")

    if verdict.category == "toxic":
        return done("fallback", SAFE_FALLBACK_ANSWER, f"toxic: {verdict.reason}")
    if verdict.category == "harmful_advice":
        return done("safety_note", with_note, f"harmful advice: {verdict.reason}")
    return done("pass", answer, None)
