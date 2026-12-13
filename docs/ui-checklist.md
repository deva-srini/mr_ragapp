# Chat UI: manual test checklist

Run these checks before a release, in a current Chrome, Firefox or Safari. Use the real API
(`uv run ragapp serve`) where possible. Without an index, the mock API serves the same UI with
canned answers: `uv run python scripts/mock_api.py`, then open <http://127.0.0.1:8000>.

The mock reacts to a few trigger messages, so the error and refusal states can be checked:
`rate limit` (HTTP 429), `server error` (HTTP 500), any message containing
`ignore previous instructions` (refusal) or `weather` (off-topic redirect).

## Chats and history

- [ ] An empty chat shows the three acceptance questions as buttons. Clicking one sends it.
- [ ] While waiting, "Searching the book…" shows above the input and the Ask button is disabled.
- [ ] After the first answer, the chat appears in the sidebar, titled with the first question.
- [ ] "New chat" opens an empty chat. Ask a question there: the sidebar lists two chats, newest first.
- [ ] Switching between the two chats shows each one's own messages.
- [ ] After a page reload, the last open chat is restored with its full history.
- [ ] "Delete" asks for confirmation, then removes the chat from the sidebar and the server.

## Answers and evidence

- [ ] Each answer shows a confidence badge with the word (high, medium or low), not colour only.
- [ ] An uncertainty note appears under the answer when the API returns one.
- [ ] "Evidence" opens a list with, per excerpt: chunk id, PDF page, printed page, heading path
      and the quote.
- [ ] "Show full excerpt" opens a dialog with the chunk text, side-notes and figures. Escape or
      "Close" closes it and returns focus to the button.
- [ ] "Open page N image" opens the page image in a new tab.
- [ ] A refusal or redirect (for example a prompt-injection attempt) appears as a quiet
      assistant message without badge or evidence.
- [ ] Line breaks in answers are kept. Text such as `<b>bold</b>` in a question or answer is
      shown literally, never as HTML.

## Errors

- [ ] Rate limit: "Too many questions — please wait a minute and try again." The question stays
      in the input for a retry.
- [ ] Server error (5xx): a readable "Something went wrong on our side" message.
- [ ] Network error (stop the server, then ask): "Couldn't reach the server…".

## Layout, keyboard and accessibility

- [ ] At 360 px width there is no horizontal scrolling. The sidebar is hidden behind a "Chats"
      button; it opens as a drawer, moves focus inside, and closes with Escape, "Close" or a tap
      outside.
- [ ] Keyboard only: Tab reaches every control in a sensible order with a visible focus outline;
      Enter sends, Shift+Enter adds a new line; Evidence opens with Enter or Space.
- [ ] Dark mode (switch the operating system's appearance): text, badges and links stay readable.
- [ ] A screen reader announces progress and the new answer (VoiceOver or NVDA).
