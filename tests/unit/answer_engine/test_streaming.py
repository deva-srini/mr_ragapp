"""Answer streaming (spec §6.1, §6.9 v2.5): the answer text is pulled out of Sonnet's JSON as it
streams; citations are verified at the end; a retry discards what was streamed."""

import json

import pytest

from answer_engine.streaming import AnswerTextExtractor


def stream_in_pieces(document: dict, size: int) -> str:
    raw = json.dumps(document)
    extractor = AnswerTextExtractor()
    return "".join(extractor.feed(raw[i : i + size]) for i in range(0, len(raw), size))


@pytest.mark.parametrize("size", [1, 2, 3, 7, 1000])
def test_extracts_the_answer_field_whatever_the_piece_size(size: int) -> None:
    answer = 'He said "keep windows open"\nat night — and café \\ tea \u2019s fine.'
    document = {"answer": answer, "citations": [{"chunk_id": "x", "quote": "not this"}]}
    assert stream_in_pieces(document, size) == answer


def test_ignores_text_outside_the_answer_field() -> None:
    document = {"uncertainty": "answer: no", "answer": "Yes.", "answerable": True}
    assert stream_in_pieces(document, 4) == "Yes."


def test_emits_text_before_the_string_is_finished() -> None:
    extractor = AnswerTextExtractor()
    assert extractor.feed('{"answer": "Fresh air is') == "Fresh air is"
    assert extractor.feed(' good."') == " good."
    assert extractor.feed(', "answerable": true}') == ""


# ---- through the generator and the pipeline ----

from answer_engine.generate import AnswerGenerator, Citation, GeneratedAnswer  # noqa: E402
from answer_engine.pipeline import AnswerPipeline  # noqa: E402
from answer_engine.retrieve import RetrievedChunk  # noqa: E402
from core.models import Chunk  # noqa: E402

QUESTION = "How do we keep germs out?"
TEXT = "Second, by keeping germs out of our bodies. Wash your hands before eating."
CHUNK = Chunk(
    chunk_id="p008_x_01",
    doc_id="book",
    doc_version="v",
    strategy="section",
    chunk_type="text",
    body=TEXT,
    pdf_page_start=8,
    pdf_page_end=8,
    printed_pages=[],
    section_kind="chapter",
    heading_path="Chapter 1",
    content_hash="h",
)


class FakeRetriever:
    def retrieve(self, query, extra_queries=()):
        return [RetrievedChunk(CHUNK, "v1", 0.2, 0.9)]


def good() -> GeneratedAnswer:
    return GeneratedAnswer(
        answer="Keep germs out of your body, for example by washing your hands.",
        citations=[Citation(chunk_id="p008_x_01", quote="keeping germs out of our bodies")],
        answerable=True,
    )


class RecordingSink:
    def __init__(self) -> None:
        self.events: list[tuple[str, str]] = []

    def status(self, stage: str) -> None:
        self.events.append(("status", stage))

    def text(self, piece: str) -> None:
        self.events.append(("text", piece))

    def reset(self) -> None:
        self.events.append(("reset", ""))


class StreamingScriptedModel:
    """Streams each scripted draft's answer text in two pieces, then returns the draft."""

    def __init__(self, *drafts: GeneratedAnswer) -> None:
        self.drafts = list(drafts)

    def generate(self, question, context, feedback=None):
        return self.drafts.pop(0)

    def stream(self, question, context, feedback, on_text):
        draft = self.drafts.pop(0)
        half = len(draft.answer) // 2
        on_text(draft.answer[:half])
        on_text(draft.answer[half:])
        return draft


def test_pipeline_streams_stages_and_text_and_a_retry_resets_it() -> None:
    bad = GeneratedAnswer(answer="Invented.", citations=[], answerable=True)
    pipeline = AnswerPipeline(FakeRetriever(), AnswerGenerator(StreamingScriptedModel(bad, good())))
    sink = RecordingSink()

    response = pipeline.answer(QUESTION, sink=sink)

    kinds = [k for k, _ in sink.events]
    assert kinds[:2] == ["status", "status"] and sink.events[1] == ("status", "writing")
    assert ("reset", "") in sink.events
    streamed_after_reset = "".join(t for k, t in sink.events[kinds.index("reset") :] if k == "text")
    assert streamed_after_reset == response.answer == good().answer
