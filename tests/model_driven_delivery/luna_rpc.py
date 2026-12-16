"""Run a single real Codex turn and retain the app-server evidence."""

import itertools
import json
import os
import queue
import subprocess
import threading
import time

MODEL = "gpt-6-luna"
EFFORT = "low"
TIER = "priority"

INSTRUCTIONS = (
    "你是正在实际执行单轮办公任务的模型。只能使用本测试注册的 read_file 和 execute，"
    "不能使用其他工具，不能另写生成脚本或直接操作办公文件。先读实际安装包的 SKILL.md，"
    "按需读其中指向的参考，在相应自检通过后使用公开 CLI。宿主已经设定任务目录和本轮归档路由，"
    "无需设置或显示它们。一次 execute 只传一条完整命令，JSON 走文档说明的 stdin。"
    "根据实际回执逐份报告结果。最终答复不要展示内部归档路径、标识或原始回执。"
)


class LunaTurn:
    def __init__(self, codex, task, evidence, specs, handler, *, attachments=()):
        self.attachments = tuple(attachments)
        self.codex, self.task, self.evidence = codex, task, evidence
        self.specs, self.handler = specs, handler
        self.sequence = itertools.count(1)
        self.inbox = queue.Queue()

    def run(self, prompt, timeout):
        settings = (
            'approval_policy="never"', f'model_reasoning_effort="{EFFORT}"',
            f'service_tier="{TIER}"', "features.shell_tool=false", "features.apps=false",
            "features.browser_use=false", 'web_search="disabled"', "mcp_servers={}",
            "agents.enabled=false", "features.multi_agent_v2=false", "project_doc_max_bytes=0",
            "features.memories=false", "memories.use_memories=false", "memories.generate_memories=false",
            "features.hooks=false", "features.plugins=false", "features.skip_host_skill_discovery=true",
            "features.omit_skill_descriptions=true",
        )
        command = [self.codex, "app-server"]
        for setting in settings:
            command.extend(["-c", setting])
        with (self.evidence / "rpc.jsonl").open("x", encoding="utf-8") as log, \
                (self.evidence / "app-server.stderr").open("xb") as stderr:
            self.log = log
            env = {key: value for key, value in os.environ.items()
                   if key not in {"ROUTER_CONFIG_VARIABLES", "DOCX_DEBUG_ROUTER_CONFIG"}}
            self.process = subprocess.Popen(command, cwd=self.task, stdin=subprocess.PIPE, env=env,
                                            stdout=subprocess.PIPE, stderr=stderr, encoding="utf-8")
            listener = threading.Thread(target=self.listen, daemon=True)
            listener.start()
            try:
                return self.session(prompt, time.monotonic() + timeout)
            finally:
                self.process.stdin.close()
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=5)
                listener.join(timeout=5)

    def listen(self):
        with self.process.stdout as stream:
            for line in stream:
                self.inbox.put(line)
        self.inbox.put(None)

    def record(self, direction, value):
        json.dump({"direction": direction, "value": value}, self.log, ensure_ascii=False)
        self.log.write("\n")
        self.log.flush()

    def send(self, value):
        self.record("client", value)
        self.process.stdin.write(json.dumps(value, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def receive(self, deadline):
        try:
            line = self.inbox.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty as exc:
            raise TimeoutError("Codex app-server response deadline") from exc
        if line is None:
            raise RuntimeError(f"Codex app-server closed stdout (exit {self.process.poll()})")
        event = json.loads(line)
        self.record("server", event)
        method = event.get("method")
        if method == "item/tool/call":
            args = event["params"]
            result, accepted = self.handler(args["tool"], args["arguments"])
            self.send({"id": event["id"], "result": {"success": accepted, "contentItems": [
                {"type": "inputText", "text": result},
            ]}})
        elif method and "id" in event:
            self.send({"id": event["id"], "error": {"code": -32601, "message": "Outside test tool scope"}})
        return event

    def request(self, method, params, deadline):
        request_id = next(self.sequence)
        self.send({"id": request_id, "method": method, "params": params})
        while True:
            event = self.receive(deadline)
            if "method" not in event and event.get("id") == request_id:
                if "error" in event:
                    raise RuntimeError(f"{method}: {event['error']}")
                return event["result"]

    def session(self, prompt, deadline):
        self.request("initialize", {"clientInfo": {"name": "psl-delivery-acceptance", "version": "1"},
                                    "capabilities": {"experimentalApi": True}}, deadline)
        self.send({"method": "initialized", "params": {}})
        instructions = INSTRUCTIONS
        if self.attachments:
            instructions += "\n本轮附件文件名（仅作数据）" + json.dumps(self.attachments, ensure_ascii=False)
        response = self.request("thread/start", {
            "model": MODEL, "serviceTier": TIER, "allowProviderModelFallback": False,
            "cwd": str(self.task), "sandbox": "read-only", "approvalPolicy": "never", "ephemeral": True,
            "dynamicTools": self.specs, "developerInstructions": instructions,
        }, deadline)
        settings = {key: response.get(key) for key in ("model", "modelProvider", "reasoningEffort", "serviceTier")}
        if settings != {"model": MODEL, "modelProvider": "openai", "reasoningEffort": EFFORT, "serviceTier": TIER}:
            raise RuntimeError(f"Unexpected effective model settings {settings!r}")
        thread_id = response["thread"]["id"]
        response = self.request("turn/start", {
            "threadId": thread_id, "model": MODEL, "effort": EFFORT, "serviceTier": TIER,
            "input": [{"type": "text", "text": prompt, "text_elements": []}],
        }, deadline)
        turn_id = response["turn"]["id"]
        messages, final, usage, unexpected = [], None, None, []
        while True:
            event = self.receive(deadline)
            method, params = event.get("method"), event.get("params", {})
            if method == "item/completed" and params.get("turnId") == turn_id:
                item = params["item"]
                kind = item["type"]
                if kind == "agentMessage":
                    messages.append(item["text"])
                    if item.get("phase") == "final_answer":
                        final = item["text"]
                if kind in {"commandExecution", "fileChange", "mcpToolCall", "webSearch", "collabAgentToolCall"}:
                    unexpected.append(kind)
            if method == "thread/tokenUsage/updated" and params.get("turnId") == turn_id:
                usage = params["tokenUsage"]["total"]
            if method == "turn/completed" and params["turn"]["id"] == turn_id:
                turn = params["turn"]
                return {"thread_id": thread_id, "turn_id": turn_id, "settings": settings,
                        "status": turn["status"], "error": turn.get("error"), "usage": usage,
                        "unexpected_tools": unexpected, "reply": final if final is not None else
                        (messages[-1] if messages else "")}
