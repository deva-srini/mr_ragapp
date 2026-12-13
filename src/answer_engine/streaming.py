"""Pieces for streaming answers (spec §6.1, §6.9 v2.5).

Sonnet writes its answer as JSON (`GeneratedAnswer`, `answer` first). `AnswerTextExtractor` turns
the JSON text as it arrives into the plain text of the `answer` field, so the chat can show it
while the citations are still being written. The final, verified answer is sent at the end and
replaces what was streamed if anything changed."""

import json
from typing import Literal, Protocol

Stage = Literal["checking", "searching", "writing"]

_KEY = '"answer"'


class StreamSink(Protocol):
    def status(self, stage: Stage) -> None: ...
    def text(self, piece: str) -> None: ...
    def reset(self) -> None:
        """Discard the text streamed so far (a retry follows)."""
        ...


class AnswerTextExtractor:
    """Incremental decoder for the string value of the top-level `answer` key."""

    def __init__(self) -> None:
        self.buffer = ""
        self.position = 0  # next unread character of the value, once found
        self.state: Literal["key", "value", "done"] = "key"

    def feed(self, piece: str) -> str:
        self.buffer += piece
        if self.state == "key":
            start = self._value_start()
            if start is None:
                return ""
            self.position, self.state = start, "value"
        if self.state == "done":
            return ""
        out: list[str] = []
        while self.position < len(self.buffer):
            char = self.buffer[self.position]
            if char == '"':
                self.state = "done"
                break
            if char != "\\":
                out.append(char)
                self.position += 1
                continue
            escape = self.buffer[self.position : self.position + (6 if self._is_unicode() else 2)]
            if len(escape) < 2 or (self._is_unicode() and len(escape) < 6):
                break  # wait for the rest of the escape sequence
            out.append(json.loads(f'"{escape}"'))
            self.position += len(escape)
        return "".join(out)

    def _is_unicode(self) -> bool:
        return self.buffer[self.position + 1 : self.position + 2] == "u"

    def _value_start(self) -> int | None:
        """Index just after the opening quote of the answer value, if it has arrived."""
        index = self.buffer.find(_KEY)
        while index != -1:
            rest = self.buffer[index + len(_KEY) :]
            stripped = rest.lstrip()
            if not stripped:
                return None
            if stripped[0] == ":":
                value = stripped[1:].lstrip()
                if not value:
                    return None
                if value[0] == '"':
                    return len(self.buffer) - len(value) + 1
            index = self.buffer.find(_KEY, index + 1)
        return None
