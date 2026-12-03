import contextlib
import http.server
import json
import logging
import os
import queue
import re
import socket
import socketserver
import sqlite3
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
RUNTIME = Path(os.environ["AGY_POCKET_RUNTIME"])
DATA = Path(os.environ["AGY_POCKET_DATA"])
WORKSPACE = os.environ["AGY_POCKET_WORKSPACE"]
ORIGIN = os.environ["AGY_POCKET_ORIGIN"]
ACP = os.environ.get("AGY_POCKET_AGY", "/opt/agy-pocket/bin/agy")
SOCKET = RUNTIME / "http.sock"
EFFORTS = {"low", "medium", "high", "xhigh"}
API = "/pocket/api/"
ASSETS = {
    "/pocket/": ("index.html", "text/html"),
    "/pocket/chat-v2.css": ("chat.css", "text/css"),
    "/pocket/chat-v2.js": ("chat.js", "text/javascript"),
    "/pocket/hero.webp": ("hero.webp", "image/webp"),
}
NOT_FOUND = "找不到这个会话。"
CAPACITY = "Google 暂无模型容量（503）。"
QUOTA = "Google 报告模型额度或频率限制（429）。"
RUNNING = "正在等待 AGY 回复…"


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class AgentError(Exception):
    pass


@contextlib.contextmanager
def database():
    db = sqlite3.connect(DATA / "chats.sqlite", timeout=8)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        with db:
            yield db
    finally:
        db.close()


def install_schema():
    with database() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS chats (
                id TEXT PRIMARY KEY, agy_id TEXT, title TEXT NOT NULL, updated INTEGER NOT NULL,
                state TEXT NOT NULL DEFAULT 'idle', detail TEXT NOT NULL DEFAULT '',
                effort TEXT NOT NULL DEFAULT 'high'
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL REFERENCES chats(id),
                role TEXT NOT NULL, text TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS messages_in_chat ON messages(chat_id, id);
        """)
        db.execute("UPDATE chats SET state='error', detail=? WHERE state='running'",
                   ("服务重启，本轮已中断。",))


def chat_from(db, chat_id):
    row = db.execute("SELECT * FROM chats WHERE id=?", (chat_id,)).fetchone()
    if row is None:
        raise RequestError(404, NOT_FOUND)
    return dict(row)


def public_chat(row):
    return {key: row[key] for key in ("id", "title", "updated", "state", "detail", "effort")}


def option_values(option):
    for entry in option.get("options") or []:
        if "value" in entry:
            yield entry["value"]
        else:
            yield from option_values(entry)


def error_kind(detail):
    text = detail.lower()
    if "no capacity" in text or "http 503" in text or "code 503" in text:
        return CAPACITY
    if "quota" in text or "resource_exhausted" in text or "429" in text:
        return QUOTA
    if "terms of service" in text and ("disabled" in text or "403" in text):
        return "Google 已暂停这个账号的 Antigravity 服务。"
    if "authentication required" in text or "please sign in" in text or "not logged" in text:
        return "服务器上的 AGY 登录已失效，请在服务器上重新授权。"
    if "permission_denied" in text or "http 403" in text:
        return "Google 拒绝了这个账号的模型请求（403）。"
    return ""


class Turn:
    def __init__(self, chat, assistant_id, text):
        self.chat = chat
        self.assistant_id = assistant_id
        self.text = text
        self.cancel = threading.Event()
        self.permission = None
        self.permission_response = queue.Queue(maxsize=1)
        self.last_problem = ""
        self.answer = []
        self.answer_length = 0
        self.flushed_length = 0
        self.last_flush = 0

    def state(self, state, detail, extra=None):
        with database() as db:
            db.execute("UPDATE chats SET state=?, detail=?, updated=? WHERE id=?",
                       (state, detail, int(time.time() * 1000), self.chat["id"]))
            if extra:
                db.execute("UPDATE chats SET agy_id=? WHERE id=?", (extra, self.chat["id"]))

    def flush(self):
        if self.answer_length == self.flushed_length:
            return
        with database() as db:
            db.execute("UPDATE messages SET text=? WHERE id=?",
                       ("".join(self.answer), self.assistant_id))
        self.flushed_length = self.answer_length
        self.last_flush = time.monotonic()

    def update(self, event):
        if event.get("sessionUpdate") == "agent_message_chunk":
            value = event.get("content", {}).get("text", "")
            if isinstance(value, str) and value:
                value = value[:max(0, 262144 - self.answer_length)]
                if value:
                    self.answer.append(value)
                    self.answer_length += len(value)
                    if time.monotonic() - self.last_flush > 0.25:
                        self.flush()
        elif event.get("sessionUpdate") == "tool_call":
            title = safe_label(event.get("title"), "工具请求")
            self.state("running", "AGY 工具：" + title)

    def check_log(self, path, position):
        if not path.is_file():
            return position
        with path.open(encoding="utf-8", errors="replace") as log:
            log.seek(position)
            for line in log:
                if "conversation title" in line or "conversation_title.go" in line:
                    continue
                if "attempt " not in line and "agent executor error" not in line:
                    continue
                problem = error_kind(line)
                if problem and self.last_problem != problem:
                    self.last_problem = problem
                    detail = problem
                    if "retrying in" in line:
                        detail += " AGY 正在重试。"
                    self.state("running", detail)
            return log.tell()

    def permission_outcome(self, params):
        tool = params.get("toolCall") or {}
        options = []
        for option in params.get("options") or []:
            if option.get("kind") in {"allow_once", "reject_once"}:
                options.append({
                    "id": option["optionId"],
                    "kind": option["kind"],
                    "name": safe_label(option.get("name"), "选项"),
                })
        if not options:
            return {"outcome": "cancelled"}
        with LOCK:
            self.permission = {
                "id": uuid.uuid4().hex,
                "title": safe_label(tool.get("title"), "AGY 请求使用工具"),
                "options": options,
            }
        try:
            while not self.cancel.is_set():
                try:
                    choice = self.permission_response.get(timeout=0.5)
                    return {"outcome": "selected", "optionId": choice} if choice else {"outcome": "cancelled"}
                except queue.Empty:
                    continue
            return {"outcome": "cancelled"}
        finally:
            with LOCK:
                self.permission = None


def safe_label(value, fallback):
    return value[:240] if isinstance(value, str) and value.strip() else fallback


class Client:
    def __init__(self, turn, log):
        self.turn = turn
        self.log = log
        self.log_position = 0
        self.messages = queue.Queue()
        self.request_id = 0
        self.process = subprocess.Popen(
            [ACP, "acp", "--sandbox", "--disable-telemetry", "--log-file", str(log)],
            cwd=WORKSPACE, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
        )
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()

    def read(self):
        try:
            for line in self.process.stdout:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict):
                    self.messages.put(message)
        finally:
            self.messages.put(None)

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.reader.join(timeout=1)
        self.process.stdin.close()
        self.process.stdout.close()

    def send(self, **payload):
        try:
            self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **payload}) + "\n")
            self.process.stdin.flush()
        except (OSError, ValueError) as error:
            raise AgentError("AGY 连接已关闭。") from error

    def request(self, method, params, timeout=25):
        self.request_id += 1
        self.send(id=self.request_id, method=method, params=params)
        deadline = time.monotonic() + timeout if timeout else float("inf")
        cancel_sent = False
        while time.monotonic() < deadline:
            if self.turn.cancel.is_set() and not cancel_sent:
                if method != "session/prompt":
                    raise AgentError("本轮已停止。")
                self.send(method="session/cancel", params={"sessionId": params["sessionId"]})
                deadline = min(deadline, time.monotonic() + 5)
                cancel_sent = True
            try:
                message = self.messages.get(timeout=0.5)
            except queue.Empty:
                if method == "session/prompt":
                    self.turn.flush()
                    self.log_position = self.turn.check_log(self.log, self.log_position)
                continue
            if message is None:
                break
            if "method" in message:
                self.handle_event(message, method == "session/prompt")
            elif message.get("id") == self.request_id:
                if "error" in message:
                    error = message["error"]
                    detail = str(error.get("message", ""))
                    self.log_position = self.turn.check_log(self.log, self.log_position)
                    if error.get("code") == -32000:
                        detail = "Authentication required: " + detail
                    raise AgentError(error_kind(detail) or self.turn.last_problem or "AGY 无法完成这次请求。")
                return message.get("result") or {}
        self.log_position = self.turn.check_log(self.log, self.log_position)
        raise AgentError(self.turn.last_problem or "AGY 没有在预期时间内响应。")

    def handle_event(self, message, prompting):
        method = message["method"]
        if "id" in message:
            if method == "session/request_permission" and prompting:
                result = self.turn.permission_outcome(message.get("params") or {})
                self.send(id=message["id"], result={"outcome": result})
            else:
                self.send(id=message["id"], error={"code": -32601, "message": "Unsupported client method"})
        elif prompting and method == "session/update":
            self.turn.update((message.get("params") or {}).get("update") or {})

    def session(self):
        hello = self.request("initialize", {
            "protocolVersion": 1, "clientCapabilities": {},
            "clientInfo": {"name": "agy-pocket", "title": "AGY Pocket", "version": "1.0.0"},
        })
        if hello.get("protocolVersion") != 1:
            raise AgentError("AGY 返回了不兼容的 ACP 版本。")
        config = {"cwd": WORKSPACE, "mcpServers": []}
        existing = self.turn.chat["agy_id"]
        if not existing:
            new = self.request("session/new", config)
            session_id = new.get("sessionId")
            if not session_id:
                raise AgentError("AGY 没有创建会话。")
            self.turn.state("running", RUNNING, extra=session_id)
            return session_id, new
        config["sessionId"] = existing
        capabilities = hello.get("agentCapabilities") or {}
        if "resume" in (capabilities.get("sessionCapabilities") or {}):
            return existing, self.request("session/resume", config)
        if capabilities.get("loadSession"):
            return existing, self.request("session/load", config)
        raise AgentError("当前 AGY 版本无法继续这个会话。")

    def set_options(self, session_id, info):
        options = info.get("configOptions") or []
        for category, desired in (("mode", "default"), ("thought_level", self.turn.chat["effort"])):
            setting = next((item for item in options
                            if item.get("category") == category or item.get("id") == category), None)
            if setting is None or setting.get("currentValue") == desired:
                continue
            if desired not in option_values(setting):
                continue
            edit = self.request("session/set_config_option", {
                "sessionId": session_id, "configId": setting["id"], "value": desired,
            })
            options = edit.get("configOptions") or options


def run_turn(turn):
    global ACTIVE
    status, detail = "done", ""
    try:
        with tempfile.TemporaryDirectory(prefix="turn-", dir=RUNTIME) as directory:
            client = Client(turn, Path(directory) / "agy.log")
            try:
                session_id, info = client.session()
                client.set_options(session_id, info)
                response = client.request("session/prompt", {
                    "sessionId": session_id, "prompt": [{"type": "text", "text": turn.text}],
                }, timeout=None)
                client.log_position = turn.check_log(client.log, client.log_position)
                if response.get("stopReason") == "cancelled":
                    status, detail = "cancelled", "本轮已停止。"
                elif response.get("stopReason") == "max_tokens":
                    detail = "AGY 达到本轮输出上限。"
                elif not turn.answer_length:
                    status, detail = "error", turn.last_problem or "这次会话没有返回文字。"
            finally:
                client.close()
    except AgentError as error:
        status, detail = "error", str(error)
    except Exception:
        logging.exception("ACP turn failed")
        status, detail = "error", "ACP 服务暂时未能完成请求。"
    finally:
        if turn.cancel.is_set():
            status, detail = "cancelled", "本轮已停止。"
        try:
            turn.flush()
            turn.state(status, detail)
        finally:
            with LOCK:
                ACTIVE = None


LOCK = threading.Lock()
ACTIVE = None


def start_turn(chat_id, data):
    global ACTIVE
    text = data.get("text")
    effort = data.get("effort", "high")
    if not isinstance(text, str) or not text.strip() or len(text) > 22000:
        raise RequestError(400, "请输入一条不超过 22000 字符的消息。")
    if not isinstance(effort, str) or effort not in EFFORTS:
        raise RequestError(400, "无法使用这个推理档。")
    text = text.strip()
    with LOCK:
        if ACTIVE:
            raise RequestError(409, "另一轮正在运行，完成或停止后再发送。")
        with database() as db:
            chat = chat_from(db, chat_id)
            db.execute("INSERT INTO messages (chat_id,role,text) VALUES (?,'user',?)", (chat_id, text))
            reply = db.execute("INSERT INTO messages (chat_id,role,text) VALUES (?,'assistant','')", (chat_id,))
            if chat["state"] == "idle":
                chat["title"] = " ".join(text.split())[:36]
            db.execute("UPDATE chats SET title=?, state='running', detail=?, updated=?, effort=? WHERE id=?",
                       (chat["title"], RUNNING, int(time.time() * 1000), effort, chat_id))
            chat["effort"] = effort
            ACTIVE = Turn(chat, reply.lastrowid, text)
        threading.Thread(target=run_turn, args=(ACTIVE,), daemon=True).start()


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, _format, *args):
        pass

    def respond(self, code, body, media="application/json"):
        payload = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", media + ("; charset=utf-8" if not media.startswith("image/") else ""))
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; object-src 'none'; form-action 'self'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def dispatch(self):
        try:
            path = urlsplit(self.path).path
            if self.command in {"GET", "HEAD"} and path in ASSETS:
                name, media = ASSETS[path]
                self.respond(200, (ROOT / "www" / name).read_bytes(), media)
            elif path.startswith(API):
                self.api(path.removeprefix(API).rstrip("/").split("/"))
            else:
                self.respond(404, {"error": "页面不存在。"})
        except RequestError as error:
            self.respond(error.status, {"error": str(error)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            logging.exception("Request failed")
            self.respond(500, {"error": "AGY Pocket 服务处理失败。"})

    do_GET = dispatch
    do_HEAD = dispatch
    do_POST = dispatch

    def data(self):
        if self.headers.get("Origin") != ORIGIN:
            raise RequestError(403, "请求来源不匹配。")
        if self.headers.get_content_type() != "application/json":
            raise RequestError(415, "请求需要 JSON 格式。")
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 140000:
                raise RequestError(413, "消息过长。")
            data = json.loads(self.rfile.read(length))
        except ValueError:
            raise RequestError(400, "请求内容无效。") from None
        if not isinstance(data, dict):
            raise RequestError(400, "请求内容无效。")
        return data

    def api(self, segments):
        if segments == ["health"] and self.command == "GET":
            self.respond(200, {"backend": "ACP", "ready": True})
            return
        if not segments or segments[0] != "chats" or len(segments) > 3:
            raise RequestError(404, "接口不存在。")
        if self.command == "GET":
            self.get_chat(segments)
        elif self.command == "POST":
            self.change_chat(segments, self.data())
        else:
            raise RequestError(405, "请求方法不受支持。")

    def get_chat(self, segments):
        if len(segments) == 1:
            with database() as db:
                rows = [public_chat(row) for row in db.execute("SELECT * FROM chats ORDER BY updated DESC")]
            self.respond(200, {"chats": rows})
        elif len(segments) == 2:
            chat_id = segments[1]
            with LOCK:
                permission = ACTIVE.permission if ACTIVE and ACTIVE.chat["id"] == chat_id else None
            with database() as db:
                chat = public_chat(chat_from(db, chat_id))
                messages = [dict(row) for row in db.execute(
                    "SELECT id,role,text FROM messages WHERE chat_id=? ORDER BY id", (chat_id,))]
            self.respond(200, {"chat": chat, "messages": messages, "permission": permission})
        else:
            raise RequestError(404, "接口不存在。")

    def change_chat(self, segments, data):
        if len(segments) == 1:
            chat_id = uuid.uuid4().hex
            with database() as db:
                db.execute("INSERT INTO chats (id,title,updated) VALUES (?,?,?)",
                           (chat_id, "新会话", int(time.time() * 1000)))
                chat = public_chat(chat_from(db, chat_id))
            self.respond(201, chat)
            return
        if len(segments) != 3:
            raise RequestError(404, "接口不存在。")
        _, chat_id, operation = segments
        if operation == "messages":
            start_turn(chat_id, data)
        elif operation in {"cancel", "permission"}:
            with LOCK:
                if not ACTIVE or ACTIVE.chat["id"] != chat_id:
                    raise RequestError(409, "这轮会话已结束。")
                if operation == "cancel":
                    ACTIVE.cancel.set()
                else:
                    permission = ACTIVE.permission
                    choice = data.get("optionId")
                    if (not permission or data.get("requestId") != permission["id"]
                            or choice not in [None, *[option["id"] for option in permission["options"]]]):
                        raise RequestError(409, "权限请求已更新。")
                    try:
                        ACTIVE.permission_response.put_nowait(choice)
                    except queue.Full:
                        raise RequestError(409, "这个权限请求已经处理。") from None
        else:
            raise RequestError(404, "接口不存在。")
        self.respond(202, {"accepted": True})


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    address_family = socket.AF_UNIX
    daemon_threads = True

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "pocket", 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    install_schema()
    SOCKET.unlink(missing_ok=True)
    with Server(str(SOCKET), Handler) as server:
        SOCKET.chmod(0o660)
        server.serve_forever()
