"use strict";

const byId = (id) => document.getElementById(id);
const ui = Object.fromEntries([
  "chatTitle", "empty", "messages", "transcript", "status", "statusMessage", "permission",
  "permissionTitle", "permissionActions", "composer", "draft", "effort", "send", "stop",
  "history", "historyList", "railList", "railNew", "showHistory", "closeHistory", "newChat",
  "restoreDraft", "jumpLatest", "backend", "backendText",
].map((id) => [id, byId(id)]));
const wide = window.matchMedia("(min-width: 760px)");
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
const historyDate = new Intl.DateTimeFormat("zh-CN", { month: "numeric", day: "numeric" });

const state = {
  chatId: null,
  chat: null,
  busy: false,
  choicePending: false,
  nextPoll: null,
  lastUserText: "",
  alert: "",
  rendered: new Map(),
  permissionId: null,
};

async function request(route, data) {
  const options = { cache: "no-store", signal: AbortSignal.timeout(12000) };
  if (data !== undefined) {
    Object.assign(options, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
  }
  let response;
  try {
    response = await fetch("/pocket/api/" + route, options);
  } catch {
    setNetwork(false);
    throw new Error("连接暂时中断，正在重试。");
  }
  setNetwork(true);
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || "连接失败（HTTP " + response.status + "）。");
  return payload;
}

function setNetwork(online) {
  ui.backend.dataset.network = online ? "online" : "offline";
  ui.backendText.textContent = online ? "Antigravity ACP" : "连接中断";
}

function setStatus() {
  const current = state.chat;
  const detail = state.alert || current?.detail || "";
  ui.status.hidden = !detail;
  if (ui.statusMessage.textContent !== detail) ui.statusMessage.textContent = detail;
  ui.status.dataset.state = state.alert ? "error"
    : current?.state === "running" && /503|429/.test(detail) ? "retrying"
      : current?.state || "idle";
  ui.restoreDraft.hidden = current?.state !== "error" || !state.lastUserText || Boolean(ui.draft.value);
  const running = current?.state === "running";
  ui.send.hidden = running;
  ui.send.disabled = state.busy || !ui.draft.value.trim();
  ui.stop.hidden = !running;
  ui.stop.disabled = state.busy;
  ui.effort.disabled = running || state.busy;
}

function icon(name) {
  const element = document.createElement("i");
  element.className = "icon icon-" + name;
  element.setAttribute("aria-hidden", "true");
  return element;
}

function copyButton(label, value) {
  const button = document.createElement("button");
  button.className = "copy-button";
  button.type = "button";
  button.textContent = label;
  let feedback;
  button.addEventListener("click", async () => {
    const text = typeof value === "function" ? value() : value;
    let copied = false;
    try {
      await navigator.clipboard.writeText(text);
      copied = true;
    } catch {
      const field = document.createElement("textarea");
      field.className = "copy-anchor";
      field.value = text;
      field.readOnly = true;
      document.body.append(field);
      field.select();
      try {
        copied = document.execCommand("copy");
      } catch {
        copied = false;
      } finally {
        field.remove();
        button.focus({ preventScroll: true });
      }
    }
    button.textContent = copied ? "已复制" : "复制失败";
    clearTimeout(feedback);
    feedback = setTimeout(() => { button.textContent = label; }, 1400);
  });
  return button;
}

function inline(parent, source) {
  const tokens = /\x60([^\x60\n]{1,2048})\x60|\*\*([^*\n]{1,1024})\*\*|\[([^\]\n]{1,240})\]\((https:\/\/[^)\s\n]{1,2048})\)/g;
  let start = 0;
  for (const token of source.matchAll(tokens)) {
    parent.append(document.createTextNode(source.slice(start, token.index)));
    const element = document.createElement(token[1] ? "code" : token[2] ? "strong" : "a");
    element.textContent = token[1] || token[2] || token[3];
    if (token[4]) {
      element.href = token[4];
      element.rel = "noopener noreferrer";
    }
    parent.append(element);
    start = token.index + token[0].length;
  }
  parent.append(document.createTextNode(source.slice(start)));
}

function codeBlock(language, source) {
  const box = document.createElement("div");
  box.className = "code-block";
  const bar = document.createElement("div");
  bar.className = "code-bar";
  const name = document.createElement("span");
  name.className = "code-language";
  name.textContent = language || "代码";
  bar.append(name, copyButton("复制代码", source));
  const pre = document.createElement("pre");
  pre.tabIndex = 0;
  const code = document.createElement("code");
  code.textContent = source;
  pre.append(code);
  box.append(bar, pre);
  return box;
}

function markdown(text) {
  const target = document.createDocumentFragment();
  let prose = [];
  let list = null;
  let fence = null;
  let code = [];

  function paragraph() {
    if (!prose.length) return;
    const element = document.createElement("p");
    inline(element, prose.join("\n"));
    target.append(element);
    prose = [];
  }

  for (const line of text.replace(/\r\n?/g, "\n").split("\n")) {
    if (fence !== null) {
      if (/^\s*[\x60]{3,}\s*$/.test(line)) {
        target.append(codeBlock(fence, code.join("\n")));
        fence = null;
        code = [];
      } else code.push(line);
      continue;
    }
    const open = /^\s*[\x60]{3,}\s*([\w.+-]{0,24})\s*$/.exec(line);
    const item = /^\s*([-*+] |\d{1,5}\. )(.+)$/.exec(line);
    const heading = /^\s*(#{1,6})\s+(.+)$/.exec(line);
    const quote = /^\s*>\s?(.*)$/.exec(line);
    if (item) {
      paragraph();
      const type = /^\d/.test(item[1]) ? "OL" : "UL";
      if (list?.tagName !== type) {
        list = document.createElement(type);
        target.append(list);
      }
      const entry = document.createElement("li");
      inline(entry, item[2]);
      list.append(entry);
      continue;
    }
    list = null;
    if (open || heading || quote || !line.trim()) {
      paragraph();
      if (open) fence = open[1];
      else if (heading || quote) {
        const element = document.createElement(quote ? "blockquote" : "h" + Math.min(heading[1].length + 1, 4));
        inline(element, quote ? quote[1] : heading[2]);
        target.append(element);
      }
    } else prose.push(line);
  }
  paragraph();
  if (fence !== null) target.append(codeBlock(fence, code.join("\n")));
  return target;
}

function newMessage(message) {
  const isUser = message.role === "user";
  const article = document.createElement("article");
  article.className = "message " + (isUser ? "user" : "assistant");
  const name = document.createElement("span");
  name.className = "speaker";
  if (!isUser) {
    const avatar = document.createElement("span");
    avatar.className = "brand-icon";
    avatar.append(icon("terminal"));
    name.append(avatar);
  }
  name.append(isUser ? "你" : "AGY");
  const body = document.createElement("div");
  body.className = "message-text";
  article.append(name, body);
  const element = { article, body, source: "", isUser };
  if (!isUser) {
    const actions = document.createElement("div");
    actions.className = "message-actions";
    actions.append(copyButton("复制回复", () => element.source));
    article.append(actions);
  }
  ui.messages.append(article);
  return element;
}

function distanceToLatest() {
  const screen = ui.transcript;
  return screen.scrollHeight - screen.scrollTop - screen.clientHeight;
}

function showJump() {
  ui.jumpLatest.hidden = distanceToLatest() < 155 || !state.rendered.size;
}

function renderMessages(messages) {
  const screen = ui.transcript;
  const follow = distanceToLatest() < 120;
  const visible = messages.filter((item) => item.text);
  const ids = new Set(visible.map((item) => item.id));
  for (const [id, element] of state.rendered) {
    if (!ids.has(id)) {
      element.article.remove();
      state.rendered.delete(id);
    }
  }
  for (const message of visible) {
    let element = state.rendered.get(message.id);
    if (!element) {
      element = newMessage(message);
      state.rendered.set(message.id, element);
    }
    if (element.source !== message.text) {
      element.source = message.text;
      if (element.isUser) element.body.textContent = message.text;
      else element.body.replaceChildren(markdown(message.text));
    }
  }
  ui.empty.hidden = visible.length > 0;
  state.lastUserText = visible.findLast((item) => item.role === "user")?.text || "";
  if (follow) screen.scrollTop = screen.scrollHeight;
  showJump();
}

function renderPermission(permission) {
  const id = permission?.id || null;
  if (id === state.permissionId) return;
  state.permissionId = id;
  ui.permission.hidden = !permission;
  ui.permissionActions.replaceChildren();
  if (!permission) return;
  ui.permissionTitle.textContent = permission.title;
  const options = permission.options.map((option) => ({
    id: option.id, name: option.kind === "allow_once" ? "允许一次" : "拒绝",
  }));
  if (!permission.options.some((option) => option.kind === "reject_once")) {
    options.push({ id: null, name: "取消" });
  }
  for (const option of options) {
    const button = document.createElement("button");
    button.className = "text-button" + (option.name === "允许一次" ? " allow" : "");
    button.type = "button";
    button.textContent = option.name;
    button.addEventListener("click", async () => {
      if (state.choicePending) return;
      state.choicePending = true;
      const selected = state.chatId;
      for (const child of ui.permissionActions.children) child.disabled = true;
      try {
        await request("chats/" + selected + "/permission", { requestId: id, optionId: option.id });
        await fetchChat(selected);
      } catch (error) {
        state.alert = error.message;
        for (const child of ui.permissionActions.children) child.disabled = false;
      } finally {
        state.choicePending = false;
        setStatus();
      }
    });
    ui.permissionActions.append(button);
  }
}

async function fetchChat(chatId, restoreEffort = false) {
  const value = await request("chats/" + chatId);
  if (chatId !== state.chatId) return;
  const previous = state.chat;
  state.chat = value.chat;
  if (restoreEffort) ui.effort.value = state.chat.effort;
  ui.chatTitle.textContent = state.chat.title;
  renderMessages(value.messages);
  renderPermission(value.permission);
  setStatus();
  if (previous?.state !== state.chat.state) refreshRail();
}

function queuePoll(delay) {
  clearTimeout(state.nextPoll);
  if (!state.chatId) return;
  state.nextPoll = setTimeout(async () => {
    try {
      await fetchChat(state.chatId);
    } catch {
      state.alert = "连接暂时中断，正在重试。";
      setStatus();
      queuePoll(2600);
      return;
    }
    if (state.alert === "连接暂时中断，正在重试。") state.alert = "";
    setStatus();
    queuePoll(state.chat?.state === "running" ? 750 : 2300);
  }, delay);
}

async function selectChat(chatId, keepDraft = false) {
  clearTimeout(state.nextPoll);
  state.chatId = chatId;
  state.chat = null;
  state.alert = "";
  state.lastUserText = "";
  state.rendered.clear();
  localStorage.setItem("agy-pocket-chat", chatId || "");
  if (!keepDraft) {
    ui.draft.value = "";
    ui.effort.value = "high";
  }
  ui.chatTitle.textContent = "新会话";
  renderMessages([]);
  renderPermission(null);
  setStatus();
  if (chatId) {
    try {
      await fetchChat(chatId, !keepDraft);
      ui.transcript.scrollTop = ui.transcript.scrollHeight;
    } finally {
      queuePoll(900);
    }
  }
}

ui.composer.addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = ui.draft.value.trim();
  const effort = ui.effort.value;
  if (!text || state.busy || state.chat?.state === "running") return;
  state.busy = true;
  state.alert = "";
  setStatus();
  try {
    if (!state.chatId) {
      const fresh = await request("chats", {});
      await selectChat(fresh.id, true);
    }
    const id = state.chatId;
    await request("chats/" + id + "/messages", { text, effort });
    if (state.chatId === id && ui.draft.value.trim() === text) ui.draft.value = "";
    await fetchChat(id);
    ui.transcript.scrollTop = ui.transcript.scrollHeight;
  } catch (error) {
    state.alert = error.message;
  } finally {
    state.busy = false;
    setStatus();
    queuePoll(650);
  }
});

ui.stop.addEventListener("click", async () => {
  if (!state.chatId || state.busy) return;
  state.busy = true;
  setStatus();
  try {
    const id = state.chatId;
    await request("chats/" + id + "/cancel", {});
    await fetchChat(id);
  } catch (error) {
    state.alert = error.message;
  } finally {
    state.busy = false;
    setStatus();
    queuePoll(250);
  }
});

ui.draft.addEventListener("input", setStatus);
ui.transcript.addEventListener("scroll", showJump, { passive: true });
ui.jumpLatest.addEventListener("click", () => {
  ui.transcript.scrollTo({ top: ui.transcript.scrollHeight, behavior: reducedMotion.matches ? "instant" : "smooth" });
});
ui.draft.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && !event.isComposing) {
    event.preventDefault();
    ui.composer.requestSubmit();
  }
});
ui.restoreDraft.addEventListener("click", () => {
  ui.draft.value = state.lastUserText;
  setStatus();
  ui.draft.focus();
});
function createDraft() {
  if (state.busy) return;
  selectChat(null);
  refreshRail();
}
ui.newChat.addEventListener("click", createDraft);
ui.railNew.addEventListener("click", createDraft);
for (const starter of document.querySelectorAll("[data-starter]")) {
  starter.addEventListener("click", () => {
    ui.draft.value = [ui.draft.value.trim(), starter.dataset.starter].filter(Boolean).join("\n\n") + "\n\n";
    setStatus();
    ui.draft.focus();
    ui.draft.setSelectionRange(ui.draft.value.length, ui.draft.value.length);
  });
}

function renderHistory(target, chats) {
  target.replaceChildren();
  if (!chats.length) {
    const empty = document.createElement("p");
    empty.className = "history-empty";
    empty.textContent = "还没有会话。";
    target.append(empty);
  }
  for (const chat of chats) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "history-item";
    const name = document.createElement("span");
    name.className = "history-name";
    name.textContent = chat.title;
    const date = document.createElement("span");
    date.className = "history-meta";
    date.textContent = chat.state === "running" ? "进行中" : historyDate.format(new Date(chat.updated));
    button.append(name, date);
    button.title = chat.title;
    if (chat.id === state.chatId) button.setAttribute("aria-current", "true");
    button.addEventListener("click", async () => {
      if (ui.history.open) ui.history.close();
      try {
        await selectChat(chat.id);
      } catch (error) {
        state.alert = error.message;
        setStatus();
      }
    });
    target.append(button);
  }
}

async function loadHistory(target) {
  try {
    const { chats } = await request("chats");
    renderHistory(target, chats);
  } catch (error) {
    const notice = document.createElement("p");
    notice.className = "history-empty";
    notice.textContent = error.message;
    target.replaceChildren(notice);
  }
}

function refreshRail() {
  if (wide.matches) loadHistory(ui.railList);
}

ui.closeHistory.addEventListener("click", () => ui.history.close());
ui.showHistory.addEventListener("click", () => {
  ui.historyList.textContent = "正在加载…";
  if (!ui.history.open) ui.history.showModal();
  loadHistory(ui.historyList);
});
wide.addEventListener("change", () => {
  if (wide.matches && ui.history.open) ui.history.close();
  refreshRail();
});

const remembered = localStorage.getItem("agy-pocket-chat");
if (remembered) {
  selectChat(remembered).catch((error) => {
    state.alert = error.message;
    setStatus();
  });
} else {
  request("health").catch(() => {
    state.alert = "无法连接到 VPS 上的 ACP 服务。";
    setStatus();
  });
}
refreshRail();
