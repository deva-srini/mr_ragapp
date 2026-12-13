// Public Health Knowledge Assistant: chat UI (spec §7).
// Plain browser JavaScript, no framework. All text from the API is rendered with
// textContent, never as HTML.
"use strict";

(() => {
  const API = "/api/v1";
  const STORE_SESSIONS = "pha.sessions.v1"; // [{id, title, updatedAt}]
  const STORE_CURRENT = "pha.currentSession.v1";
  const SLOW_AFTER_MS = 8000;

  const $ = (id) => document.getElementById(id);
  const els = {
    sidebar: $("sidebar"),
    main: document.querySelector("main"),
    scrim: $("scrim"),
    openSidebar: $("open-sidebar"),
    closeSidebar: $("close-sidebar"),
    newChat: $("new-chat"),
    sessionList: $("session-list"),
    sessionEmpty: $("session-empty"),
    thread: $("thread"),
    status: $("status"),
    form: $("composer"),
    input: $("question"),
    send: $("send"),
    announcer: $("announcer"),
    dialog: $("chunk-dialog"),
    dialogTitle: $("chunk-dialog-title"),
    dialogBody: $("chunk-dialog-body"),
    dialogClose: $("chunk-dialog-close"),
    examples: $("examples-template"),
  };

  // The chat being shown. `view` changes on every switch, so a late reply for another chat
  // is not drawn into the wrong thread.
  let currentId = null;
  let view = 0;
  let busy = false;

  // ---------- small helpers ----------

  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "class") node.className = value;
      else if (key === "text") node.textContent = value;
      else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? "" : String(value));
    }
    for (const child of children) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  function readStore(key, fallback) {
    try {
      const raw = localStorage.getItem(key);
      return raw === null ? fallback : JSON.parse(raw);
    } catch {
      return fallback;
    }
  }

  function writeStore(key, value) {
    try {
      if (value === null) localStorage.removeItem(key);
      else localStorage.setItem(key, JSON.stringify(value));
    } catch {
      /* storage full or blocked: the chat still works, it just isn't remembered */
    }
  }

  function announce(text) {
    els.announcer.textContent = "";
    // A short delay makes screen readers treat it as a new message.
    setTimeout(() => { els.announcer.textContent = text; }, 50);
  }

  function setStatus(text, isBusy) {
    els.status.textContent = text || "";
    els.status.classList.toggle("is-busy", Boolean(isBusy));
  }

  // ---------- API ----------

  class ApiError extends Error {
    constructor(status, message) {
      super(message);
      this.status = status;
    }
  }

  function errorMessage(status) {
    if (status === 0) return "Couldn't reach the server. Check your connection and try again.";
    if (status === 404) return "That chat no longer exists on the server. Start a new chat to continue.";
    if (status === 413 || status === 422) return "That question couldn't be sent. Keep it under 1,000 characters and try again.";
    if (status === 429) return "Too many questions — please wait a minute and try again.";
    if (status >= 500) return "Something went wrong on our side. Please try again in a moment.";
    return `The request failed (error ${status}). Please try again.`;
  }

  async function api(path, options) {
    let response;
    try {
      response = await fetch(API + path, {
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        ...options,
      });
    } catch {
      throw new ApiError(0, errorMessage(0));
    }
    if (!response.ok) throw new ApiError(response.status, errorMessage(response.status));
    if (response.status === 204) return null;
    try {
      return await response.json();
    } catch {
      throw new ApiError(502, errorMessage(502));
    }
  }

  // Streams an answer (spec §6.9): calls handlers.status(stage), handlers.delta(text),
  // handlers.reset(), and resolves with the final ChatResponse from the `done` event.
  async function streamChat(body, handlers) {
    let response;
    try {
      response = await fetch(API + "/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
        body: JSON.stringify(body),
      });
    } catch {
      throw new ApiError(0, errorMessage(0));
    }
    if (!response.ok || !response.body) throw new ApiError(response.status, errorMessage(response.status));
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let cut;
      while ((cut = buffer.indexOf("\n\n")) !== -1) {
        const block = buffer.slice(0, cut);
        buffer = buffer.slice(cut + 2);
        let event = "message";
        let data = "";
        for (const line of block.split("\n")) {
          if (line.startsWith("event: ")) event = line.slice(7);
          else if (line.startsWith("data: ")) data += line.slice(6);
        }
        let payload = {};
        try { payload = data ? JSON.parse(data) : {}; } catch { continue; }
        if (event === "status") handlers.status(payload.stage);
        else if (event === "delta") handlers.delta(payload.text || "");
        else if (event === "reset") handlers.reset();
        else if (event === "done") return payload;
        else if (event === "error") {
          const status = payload.status || 500;
          throw new ApiError(status, payload.message || errorMessage(status));
        }
      }
    }
    throw new ApiError(502, errorMessage(502));
  }

  // ---------- sessions (this browser's list) ----------

  function sessions() {
    const list = readStore(STORE_SESSIONS, []);
    return Array.isArray(list) ? list.filter((s) => s && typeof s.id === "string") : [];
  }

  function saveSessions(list) {
    list.sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0));
    writeStore(STORE_SESSIONS, list);
    renderSessions();
  }

  function upsertSession(id, title) {
    const list = sessions();
    const existing = list.find((s) => s.id === id);
    if (existing) {
      existing.updatedAt = Date.now();
      if (!existing.title && title) existing.title = title;
    } else {
      list.push({ id, title: title || "Untitled chat", updatedAt: Date.now() });
    }
    saveSessions(list);
  }

  function forgetSession(id) {
    saveSessions(sessions().filter((s) => s.id !== id));
    if (currentId === id) setCurrent(null);
  }

  function setCurrent(id) {
    currentId = id;
    view += 1;
    writeStore(STORE_CURRENT, id);
    renderSessions();
  }

  function renderSessions() {
    const list = sessions();
    els.sessionList.replaceChildren();
    els.sessionEmpty.hidden = list.length > 0;
    for (const s of list) {
      const title = s.title || "Untitled chat";
      const item = el("li", { class: "session-item", "aria-current": s.id === currentId ? "true" : null },
        el("button", {
          type: "button",
          class: "session-open",
          title,
          onclick: () => { openSession(s.id); closeSidebar(); },
        }, title),
        el("button", {
          type: "button",
          class: "session-delete",
          "aria-label": `Delete chat: ${title}`,
          onclick: () => deleteSession(s.id, title),
        }, "Delete"),
      );
      els.sessionList.append(item);
    }
  }

  async function deleteSession(id, title) {
    if (!window.confirm(`Delete the chat "${title}"? This can't be undone.`)) return;
    try {
      await api(`/sessions/${encodeURIComponent(id)}`, { method: "DELETE" });
    } catch (err) {
      if (err.status !== 404) {
        setStatus(err.message);
        return;
      }
    }
    const wasCurrent = currentId === id;
    forgetSession(id);
    if (wasCurrent) showEmpty();
    setStatus("Chat deleted.");
    els.newChat.focus();
  }

  // ---------- thread rendering ----------

  function showEmpty() {
    els.thread.replaceChildren(els.examples.content.cloneNode(true));
    for (const chip of els.thread.querySelectorAll(".chip")) {
      chip.addEventListener("click", () => ask(chip.textContent.trim()));
    }
  }

  function clearEmpty() {
    const empty = els.thread.querySelector(".empty");
    if (empty) empty.remove();
  }

  function scrollToEnd() {
    els.thread.scrollTop = els.thread.scrollHeight;
  }

  function renderUser(text) {
    return el("div", { class: "msg msg-user" },
      el("p", { class: "visually-hidden" }, "You asked:"),
      el("div", { class: "bubble" }, text));
  }

  function pageLabel(chunk) {
    const parts = [];
    if (chunk.page !== undefined && chunk.page !== null) parts.push(`PDF page ${chunk.page}`);
    if (chunk.printed_page) parts.push(`printed page ${chunk.printed_page}`);
    return parts.join(" · ");
  }

  function renderFigures(figureIds, captions) {
    if (!Array.isArray(figureIds) || figureIds.length === 0) return null;
    return el("ul", { class: "figures" }, ...figureIds.map((id, i) => {
      const caption = (Array.isArray(captions) && captions[i]) || `Figure ${id}`;
      return el("li", {},
        el("figure", {},
          el("img", {
            src: `${API}/figures/${encodeURIComponent(id)}/image`,
            alt: caption,
            loading: "lazy",
          }),
          el("figcaption", {}, caption)));
    }));
  }

  function renderEvidence(chunks) {
    const list = el("ol", { class: "evidence-list" });
    chunks.forEach((chunk, i) => {
      const meta = el("p", { class: "evidence-meta" },
        el("span", { class: "visually-hidden" }, `Excerpt ${i + 1}: `),
        el("span", { class: "chunk-id" }, chunk.chunk_id || ""),
        pageLabel(chunk) ? ` · ${pageLabel(chunk)}` : "",
        chunk.heading_path ? ` · ${chunk.heading_path}` : "");
      const actions = el("div", { class: "evidence-actions" },
        chunk.chunk_id ? el("button", {
          type: "button",
          class: "btn-link",
          onclick: (event) => openChunk(chunk.chunk_id, event.currentTarget),
        }, "Show full excerpt") : null,
        chunk.page ? el("a", {
          href: `${API}/pages/${encodeURIComponent(chunk.page)}/image`,
          target: "_blank",
          rel: "noopener",
        }, `Open page ${chunk.page} image`, el("span", { class: "visually-hidden" }, " (opens in a new tab)")) : null);
      list.append(el("li", { class: "evidence-item" },
        meta,
        chunk.quote ? el("blockquote", { class: "quote" }, `“${chunk.quote}”`) : null,
        renderFigures(chunk.figure_ids),
        actions));
    });
    const count = chunks.length;
    return el("details", { class: "evidence" },
      el("summary", {}, `Evidence (${count} ${count === 1 ? "excerpt" : "excerpts"})`),
      list);
  }

  function renderAssistant(reply) {
    const text = reply.answer ?? reply.content ?? "";
    if (reply.blocked_reason) {
      return el("div", { class: "msg msg-assistant msg-quiet" },
        el("p", { class: "msg-label" }, "Assistant"),
        el("p", { class: "answer" }, text));
    }
    const node = el("div", { class: "msg msg-assistant" },
      el("p", { class: "msg-label" }, "Answer"),
      el("p", { class: "answer" }, text));

    const conf = reply.confidence;
    if (conf && conf.label) {
      const label = String(conf.label).toLowerCase();
      const known = ["high", "medium", "low"].includes(label) ? label : "low";
      node.append(el("div", { class: "meta-row" },
        el("span", { class: `badge badge-${known}` }, `Confidence: ${label}`),
        conf.explanation ? el("span", { class: "conf-explain" }, conf.explanation) : null));
    }
    if (reply.uncertainty) {
      node.append(el("p", { class: "note" }, el("strong", {}, "Note: "), reply.uncertainty));
    }
    const chunks = Array.isArray(reply.supporting_chunks) ? reply.supporting_chunks : [];
    if (chunks.length > 0) node.append(renderEvidence(chunks));
    return node;
  }

  function renderError(message) {
    return el("div", { class: "msg msg-error", role: "alert" }, el("p", {}, message));
  }

  function renderMessages(messages) {
    els.thread.replaceChildren();
    for (const m of messages) {
      if (m.role === "user") els.thread.append(renderUser(m.content ?? m.message ?? ""));
      else if (m.role === "assistant") els.thread.append(renderAssistant(m));
    }
    if (!els.thread.firstChild) showEmpty();
    scrollToEnd();
  }

  // ---------- actions ----------

  async function openSession(id) {
    if (busy) return;
    setCurrent(id);
    const myView = view;
    els.thread.replaceChildren();
    setStatus("Loading chat…", true);
    try {
      const data = await api(`/sessions/${encodeURIComponent(id)}`);
      if (myView !== view) return;
      if (data && data.title) upsertTitle(id, data.title);
      renderMessages(Array.isArray(data && data.messages) ? data.messages : []);
      setStatus("");
    } catch (err) {
      if (myView !== view) return;
      if (err.status === 404) {
        forgetSession(id);
        showEmpty();
        setStatus("That chat is no longer available on the server, so it was removed from the list.");
      } else {
        els.thread.replaceChildren(renderError(err.message));
        setStatus("");
      }
    }
  }

  function upsertTitle(id, title) {
    const list = sessions();
    const s = list.find((x) => x.id === id);
    if (s && s.title !== title) {
      s.title = title;
      writeStore(STORE_SESSIONS, list);
      renderSessions();
    }
  }

  function newChat() {
    if (busy) return;
    setCurrent(null);
    showEmpty();
    setStatus("");
    closeSidebar();
    els.input.focus();
  }

  function setBusy(value) {
    busy = value;
    els.send.disabled = value;
    els.newChat.disabled = value;
    for (const b of els.sessionList.querySelectorAll("button")) b.disabled = value;
    els.thread.setAttribute("aria-busy", value ? "true" : "false");
  }

  async function ask(question) {
    const text = question.trim();
    if (!text || busy) return;

    clearEmpty();
    els.thread.append(renderUser(text));
    els.input.value = "";
    scrollToEnd();

    setBusy(true);
    setStatus("Searching the book…", true);
    const slowTimer = setTimeout(
      () => setStatus("Still working — some answers take up to 15 seconds…", true),
      SLOW_AFTER_MS);

    const body = { message: text };
    if (currentId) body.session_id = currentId;
    const myView = view;

    // The answer appears as it is written; the final reply (verified quotes, evidence) replaces it.
    const draftText = el("p", { class: "answer" }, "");
    const draft = el("div", { class: "msg msg-assistant msg-draft" },
      el("p", { class: "msg-label" }, "Answer"), draftText);
    const stages = {
      checking: "Checking your question…",
      searching: "Searching the book…",
      writing: "Writing the answer…",
    };
    try {
      const reply = await streamChat(body, {
        status: (stage) => setStatus(stages[stage] || "Working…", true),
        delta: (piece) => {
          if (myView !== view) return;
          if (!draft.isConnected) els.thread.append(draft);
          draftText.textContent += piece;
          scrollToEnd();
        },
        reset: () => { draftText.textContent = ""; },
      });
      draft.remove();
      if (reply && reply.session_id) {
        upsertSession(reply.session_id, text);
        if (!currentId && myView === view) setCurrent(reply.session_id);
      }
      if (myView === view || (reply && reply.session_id === currentId)) {
        els.thread.append(renderAssistant(reply || {}));
        scrollToEnd();
        announce(reply && reply.answer ? `Answer: ${reply.answer}` : "Answer received.");
      }
      setStatus("");
    } catch (err) {
      draft.remove();
      els.thread.append(renderError(err.message));
      scrollToEnd();
      setStatus("");
      els.input.value = els.input.value || text;
    } finally {
      clearTimeout(slowTimer);
      setBusy(false);
      els.input.focus();
    }
  }

  async function openChunk(chunkId, opener) {
    els.dialogTitle.textContent = "Excerpt";
    els.dialogBody.replaceChildren(el("p", { class: "status" }, "Loading excerpt…"));
    if (!els.dialog.open) els.dialog.showModal();
    els.dialog.returnFocusTo = opener;
    try {
      const chunk = await api(`/chunks/${encodeURIComponent(chunkId)}`);
      const pages = chunk.pdf_page_start === chunk.pdf_page_end || chunk.pdf_page_end == null
        ? `PDF page ${chunk.pdf_page_start}`
        : `PDF pages ${chunk.pdf_page_start}–${chunk.pdf_page_end}`;
      const printed = Array.isArray(chunk.printed_pages) && chunk.printed_pages.length
        ? ` · printed ${chunk.printed_pages.length > 1 ? "pages" : "page"} ${chunk.printed_pages.join(", ")}`
        : "";
      els.dialogTitle.textContent = chunk.heading_path || "Excerpt";
      const sidenotes = Array.isArray(chunk.sidenotes) ? chunk.sidenotes : [];
      els.dialogBody.replaceChildren(
        el("p", { class: "evidence-meta" }, el("span", { class: "chunk-id" }, chunk.chunk_id || chunkId), ` · ${pages}${printed}`),
        el("p", { class: "chunk-text" }, chunk.body ?? chunk.text ?? ""),
        sidenotes.length ? el("h3", {}, "Side-notes") : null,
        sidenotes.length ? el("ul", {}, ...sidenotes.map((s) => el("li", {}, s))) : null,
        renderFigures(chunk.figure_ids, chunk.figure_captions),
        chunk.pdf_page_start ? el("p", {}, el("a", {
          href: `${API}/pages/${encodeURIComponent(chunk.pdf_page_start)}/image`,
          target: "_blank",
          rel: "noopener",
        }, `Open page ${chunk.pdf_page_start} image`, el("span", { class: "visually-hidden" }, " (opens in a new tab)"))) : null,
      );
    } catch (err) {
      els.dialogBody.replaceChildren(renderError(err.message));
    }
  }

  function closeDialog() {
    els.dialog.close();
  }

  // ---------- sidebar on narrow screens ----------

  function openSidebar() {
    els.sidebar.classList.add("is-open");
    els.scrim.hidden = false;
    els.main.inert = true; // keep keyboard focus inside the open drawer
    els.openSidebar.setAttribute("aria-expanded", "true");
    els.newChat.focus();
  }

  function closeSidebar() {
    if (!els.sidebar.classList.contains("is-open")) return;
    els.sidebar.classList.remove("is-open");
    els.scrim.hidden = true;
    els.main.inert = false;
    els.openSidebar.setAttribute("aria-expanded", "false");
    if (getComputedStyle(els.openSidebar).display !== "none") els.openSidebar.focus();
  }

  // ---------- wiring ----------

  els.form.addEventListener("submit", (event) => {
    event.preventDefault();
    ask(els.input.value);
  });
  els.input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      ask(els.input.value);
    }
  });
  els.newChat.addEventListener("click", newChat);
  els.openSidebar.addEventListener("click", openSidebar);
  els.closeSidebar.addEventListener("click", closeSidebar);
  els.scrim.addEventListener("click", closeSidebar);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && els.sidebar.classList.contains("is-open")) closeSidebar();
  });
  window.matchMedia("(max-width: 760px)").addEventListener("change", (event) => {
    if (!event.matches) closeSidebar(); // wide layout: the sidebar is always visible
  });
  els.dialogClose.addEventListener("click", closeDialog);
  els.dialog.addEventListener("click", (event) => {
    if (event.target === els.dialog) closeDialog(); // click on the backdrop
  });
  els.dialog.addEventListener("close", () => {
    const opener = els.dialog.returnFocusTo;
    if (opener && document.contains(opener)) opener.focus();
  });

  // ---------- start ----------

  renderSessions();
  const saved = readStore(STORE_CURRENT, null);
  if (typeof saved === "string" && sessions().some((s) => s.id === saved)) {
    openSession(saved);
  } else {
    showEmpty();
  }
})();
