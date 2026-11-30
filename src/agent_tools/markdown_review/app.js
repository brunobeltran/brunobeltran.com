"use strict";

const byId = (id) => document.getElementById(id);
const preview = byId("preview");
const source = byId("source");
const selectionStatus = byId("selection-status");
const commentButton = byId("new-comment");
const discussion = byId("threads");
const composer = byId("composer");
const author = byId("author");
const message = byId("message");
const encoder = new TextEncoder();
const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
const token = document.querySelector('meta[name="review-token"]').content;

let review;
let sourceBytes;
let sourceOffsets;
let showingSource = false;
let selection;
let draft;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function status(text, failed = false) {
  const node = byId("status");
  node.textContent = text;
  node.hidden = !text;
  node.classList.toggle("error", failed);
}

function sourceMap(text) {
  // A textarea normalizes all newlines to LF. Keep source-byte positions on both sides.
  const offsets = [0];
  let bytes = 0;
  for (const character of text.match(/\r\n|[\s\S]/gu) ?? []) {
    bytes += encoder.encode(character).length;
    if (character !== "\r\n" && character.length === 2) offsets.push(null);
    offsets.push(bytes);
  }
  return offsets;
}

function previewWrappers() {
  return preview.querySelectorAll("[data-review-block]");
}

function previewBoundaries(range) {
  let first;
  let last;
  for (const wrapper of previewWrappers()) {
    const block = review.blocks[wrapper.dataset.reviewBlock];
    if (!block || wrapper.textContent !== block.text) continue;
    if (range.comparePoint(wrapper, wrapper.childNodes.length) < 0) continue;
    if (range.comparePoint(wrapper, 0) > 0) break;

    const overlap = new Range();
    overlap.selectNodeContents(wrapper);
    const from = overlap.isPointInRange(range.startContainer, range.startOffset);
    const to = overlap.isPointInRange(range.endContainer, range.endOffset);
    if (from) overlap.setStart(range.startContainer, range.startOffset);
    if (to) overlap.setEnd(range.endContainer, range.endOffset);
    const length = overlap.toString().length;
    if (!length) continue;

    const leading = new Range();
    leading.setStart(wrapper, 0);
    leading.setEnd(overlap.startContainer, overlap.startOffset);
    const start = leading.toString().length;
    first ??= { offset: block.starts[start], node: overlap.startContainer, index: overlap.startOffset };
    last = { offset: block.ends[start + length], node: overlap.endContainer, index: overlap.endOffset };
  }
  if (!first || !last) return null;

  // An endpoint in visible text without a source map must be selected in Source.
  const outside = range.cloneRange();
  outside.setEnd(first.node, first.index);
  if (outside.toString().trim()) return null;
  outside.setEnd(range.endContainer, range.endOffset);
  outside.setStart(last.node, last.index);
  if (outside.toString().trim()) return null;
  return { start: first.offset, end: last.offset };
}

function captureSelection() {
  if (!review) return;
  let boundaries;
  let hasSelection;
  if (showingSource) {
    hasSelection = source.selectionStart !== source.selectionEnd;
    boundaries = {
      start: sourceOffsets[source.selectionStart],
      end: sourceOffsets[source.selectionEnd],
    };
  } else {
    const selected = document.getSelection();
    if (selected.rangeCount && !selected.isCollapsed) {
      const range = selected.getRangeAt(0);
      hasSelection = preview.contains(range.commonAncestorContainer);
      if (hasSelection) boundaries = previewBoundaries(range);
    }
  }
  const { start, end } = boundaries ?? {};
  selection = Number.isInteger(start) && Number.isInteger(end) && start < end
    ? { start, end }
    : null;
  commentButton.disabled = !selection;
  if (selection) {
    selectionStatus.textContent = "Selection ready. Choose Comment on selection or press Ctrl+Enter.";
  } else if (hasSelection) {
    selectionStatus.textContent = "This selection is hard to locate in the Markdown. Use Source to select it directly.";
  } else {
    selectionStatus.textContent = "Select text to start a thread.";
  }
}

function showView(useSource) {
  showingSource = useSource;
  document.getSelection().removeAllRanges();
  source.setSelectionRange(0, 0);
  preview.hidden = useSource;
  source.hidden = !useSource;
  byId("preview-button").setAttribute("aria-pressed", String(!useSource));
  byId("source-button").setAttribute("aria-pressed", String(useSource));
  captureSelection();
}

function pointInWrapper(wrapper, offset) {
  const walker = document.createTreeWalker(wrapper, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    if (offset <= node.length) return [node, offset];
    offset -= node.length;
  }
  return null;
}

function renderedRange(location) {
  let start;
  for (const wrapper of previewWrappers()) {
    const block = review.blocks[wrapper.dataset.reviewBlock];
    if (!block || wrapper.textContent !== block.text) continue;
    const beginning = block.starts.indexOf(location.start);
    if (!start && beginning !== -1) start = pointInWrapper(wrapper, beginning);
    const ending = block.ends.lastIndexOf(location.end);
    if (!start || ending === -1) continue;
    const end = pointInWrapper(wrapper, ending);
    if (!end) continue;
    const range = new Range();
    range.setStart(...start);
    range.setEnd(...end);
    if (!range.collapsed) return range;
  }
  return null;
}

function highlightThreads() {
  if (!globalThis.Highlight || !globalThis.CSS?.highlights) return;
  const ranges = review.comments
    .filter((comment) => comment.location)
    .map((comment) => renderedRange(comment.location))
    .filter(Boolean);
  CSS.highlights.set("review-anchors", new Highlight(...ranges));
}

function jumpTo(location) {
  const range = renderedRange(location);
  if (range) {
    showView(false);
    range.startContainer.parentElement.scrollIntoView({ block: "center" });
    document.getSelection().addRange(range);
    return;
  }
  const start = sourceOffsets.indexOf(location.start);
  const end = sourceOffsets.indexOf(location.end);
  if (start === -1 || end === -1) return;
  showView(true);
  source.focus();
  source.setSelectionRange(start, end);
  const lines = source.value.slice(0, start).split("\n").length - 1;
  const height = Number.parseFloat(getComputedStyle(source).lineHeight);
  source.scrollTop = Math.max(0, lines * height - source.clientHeight / 3);
}

function openComposer(newDraft, title, context) {
  if (byId("submit").disabled) return;
  draft = newDraft;
  byId("composer-title").textContent = title;
  byId("composer-context").textContent = context;
  byId("composer-context").hidden = !context;
  message.value = "";
  composer.hidden = false;
  if (author.value.trim()) message.focus();
  else author.focus();
}

function renderMessage(comment) {
  const card = element("article", undefined, "comment");
  const byline = element("div", undefined, "byline");
  const timestamp = new Date(comment.created_at);
  const time = element("time", timestamp.toLocaleString());
  time.dateTime = comment.created_at;
  byline.append(element("strong", comment.author), time);
  const reply = element("button", "Reply", "quiet");
  reply.type = "button";
  reply.addEventListener("click", () => {
    openComposer({ parent: comment.id }, `Reply to ${comment.author}`, comment.body);
  });
  const copy = element("button", "Copy ID", "quiet");
  copy.type = "button";
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(comment.id);
      status("Comment ID copied.");
    } catch {
      status(`Comment ID: ${comment.id}`);
    }
  });
  const actions = element("div", undefined, "comment-actions");
  actions.append(reply, copy);
  card.append(byline, element("p", comment.body, "comment-body"), actions);
  return card;
}

function renderThread(root, children) {
  const group = element("section", undefined, "thread");
  group.id = `thread-${root.id}`;
  if (root.anchor) {
    group.append(element("blockquote", root.anchor.quote, "quote"));
    if (root.location) {
      const show = element("button", "Show selection", "quiet");
      show.type = "button";
      show.addEventListener("click", () => jumpTo(root.location));
      group.append(show);
    } else {
      group.append(element("p", "Selection is from an earlier revision.", "muted anchor-status"));
    }
  } else if (root.parent) {
    group.append(element("p", "Parent comment is missing from this checkout.", "muted anchor-status"));
  }
  const seen = new Set();
  function appendReply(target, comment) {
    if (seen.has(comment.id)) return;
    seen.add(comment.id);
    target.append(renderMessage(comment));
    const replies = children.get(comment.id);
    if (replies?.length) {
      const branch = element("div", undefined, "replies");
      for (const reply of replies) appendReply(branch, reply);
      target.append(branch);
    }
  }
  appendReply(group, root);
  return group;
}

function drawDiscussion(comments) {
  const ids = new Set(comments.map(({ id }) => id));
  const children = new Map();
  const roots = [];
  for (const comment of comments) {
    if (!comment.parent || !ids.has(comment.parent)) roots.push(comment);
    else {
      const replies = children.get(comment.parent) ?? [];
      replies.push(comment);
      children.set(comment.parent, replies);
    }
  }
  const name = roots.length === 1 ? "thread" : "threads";
  byId("thread-count").textContent = roots.length ? `${roots.length} ${name}` : "";
  byId("empty-discussion").hidden = Boolean(roots.length);
  discussion.replaceChildren(...roots.map((root) => renderThread(root, children)));
}

async function request(url, options) {
  const response = await fetch(url, options);
  const result = await response.json().catch(() => null);
  if (!response.ok || result === null) {
    throw new Error(result?.error ?? `Request failed (${response.status}).`);
  }
  return result;
}

async function loadReview() {
  byId("reload").disabled = true;
  try {
    review = await request("/api/review");
    sourceBytes = encoder.encode(review.source);
    sourceOffsets = sourceMap(review.source);
    byId("filename").textContent = review.filename;
    document.title = `${review.filename} · Markdown review`;
    // The local service renders Markdown with raw HTML disabled.
    preview.innerHTML = review.html;
    source.value = review.source;
    drawDiscussion(review.comments);
    highlightThreads();
    captureSelection();
    return true;
  } catch (error) {
    status(error.message, true);
    return false;
  } finally {
    byId("reload").disabled = false;
  }
}

byId("preview-button").addEventListener("click", () => showView(false));
byId("source-button").addEventListener("click", () => {
  showView(true);
  source.focus();
});
document.addEventListener("selectionchange", captureSelection);
source.addEventListener("select", captureSelection);
document.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || !(event.ctrlKey || event.metaKey) || !composer.hidden) return;
  captureSelection();
  if (!selection) return;
  event.preventDefault();
  commentButton.click();
});
commentButton.addEventListener("pointerdown", (event) => event.preventDefault());
commentButton.addEventListener("click", () => {
  if (!selection) return;
  const quote = decoder.decode(sourceBytes.subarray(selection.start, selection.end));
  openComposer({ revision: review.revision, ...selection }, "New thread", quote);
});
byId("reload").addEventListener("click", async () => {
  if (await loadReview()) status("Document and discussion reloaded.");
});
byId("cancel").addEventListener("click", () => {
  draft = null;
  composer.hidden = true;
});
composer.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!draft) return;
  const submit = byId("submit");
  const username = author.value.trim();
  const body = message.value.trim();
  if (!username || !body) {
    status("Enter your name and a comment.", true);
    return;
  }
  submit.disabled = true;
  byId("cancel").disabled = true;
  try {
    await request("/api/comments", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Review-Token": token },
      body: JSON.stringify({ ...draft, author: username, body }),
    });
    try {
      localStorage.setItem("markdown-review-author", username);
    } catch {
      // The message was already saved even if browser storage is disabled.
    }
    draft = null;
    composer.hidden = true;
    if (await loadReview()) status("Comment posted.");
  } catch (error) {
    status(error.message, true);
  } finally {
    submit.disabled = false;
    byId("cancel").disabled = false;
  }
});

try {
  author.value = localStorage.getItem("markdown-review-author") ?? "";
} catch {
  // The review works without a saved name.
}
loadReview();
