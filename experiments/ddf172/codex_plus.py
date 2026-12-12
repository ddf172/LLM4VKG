"""One isolated classification batch through the local ChatGPT login in Codex CLI."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Timer

MODEL = "gpt-6-luna"
EFFORT = "low"
OPTIONS = ["-c", 'forced_login_method="chatgpt"', "-c", 'web_search="disabled"',
           "--disable", "apps", "--disable", "plugins", "--disable", "multi_agent",
           "--disable", "shell_tool", "--disable", "unified_exec", "--disable", "memories"]


def check_limit(limits):
    if limits.get("planType") != "plus" or limits.get("limitId") != "codex":
        raise RuntimeError("Expected the ChatGPT Plus Codex allowance")
    if (limits.get("credits") or {}).get("hasCredits") is not False:
        raise RuntimeError("Cannot rule out credit usage. Stopping.")
    for key in ("primary", "secondary"):
        used = (limits.get(key) or {}).get("usedPercent")
        if used is None or used >= 90:
            raise RuntimeError(f"Unknown or low remaining Plus allowance ({key}). Stopping.")
        print(f"{key} window: {100-used}% remaining", flush=True)


def preflight(folder, env):
    """Read account type and quota via the official CLI. Never read credentials."""
    with subprocess.Popen(["codex", "app-server", "--stdio", *OPTIONS],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True, cwd=folder, env=env) as server:
        def request(number, method, params=None):
            data = {"method": method}
            if number:
                data["id"] = number
            if params is not None:
                data["params"] = params
            print(json.dumps(data), file=server.stdin, flush=True)
            if number:
                for line in server.stdout:
                    reply = json.loads(line)
                    if reply.get("id") == number:
                        if "result" not in reply:
                            break
                        return reply["result"]
                raise RuntimeError(f"Codex could not confirm {method}")
        timeout = Timer(45, server.kill)
        timeout.start()
        try:
            request(1, "initialize", {"clientInfo": {"name": "matcher", "version": "1.0"}})
            request(None, "initialized")
            account = request(2, "account/read", {"refreshToken": False})
            if (account.get("account") or {}).get("type") != "chatgpt":
                raise RuntimeError("ChatGPT login required")
            check_limit(request(3, "account/rateLimits/read")["rateLimits"])
            if MODEL not in {m["id"] for m in request(4, "model/list", {})["data"]}:
                raise RuntimeError(f"{MODEL} is unavailable")
        finally:
            timeout.cancel()
            server.kill()


def classify(prompt, schema):
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "USER", "CODEX_HOME") if k in os.environ}
    with TemporaryDirectory() as folder:
        preflight(folder, env)
        path = Path(folder) / "format.json"
        path.write_text(json.dumps(schema))
        args = ["codex", "exec", "--ephemeral", "--ignore-user-config",
                "--skip-git-repo-check", "--sandbox", "read-only", "--model", MODEL,
                "-c", f'model_reasoning_effort="{EFFORT}"', *OPTIONS,
                "--json", "--output-schema", str(path), "-"]
        run = subprocess.run(args, cwd=folder, env=env, input=prompt, capture_output=True,
                             text=True, timeout=300)
        events = [json.loads(line) for line in run.stdout.splitlines() if line.strip()]
        if run.returncode or not events or events[-1]["type"] != "turn.completed":
            raise RuntimeError(f"Codex classification failed ({run.returncode}). "
                               f"{run.stderr[-300:] or 'No completed turn'}")
        items = [e["item"] for e in events if e["type"] == "item.completed"]
        if any(item["type"] not in ("agent_message", "reasoning") for item in items):
            raise RuntimeError("Unexpected tool activity. Discarding result.")
        message = [i["text"] for i in items if i["type"] == "agent_message"][-1]
        return json.loads(message), events[-1]["usage"]


def cached(path, prompt, schema, run=False, validate=None):
    """Reuse an identical classification. Offline scoring never starts Codex."""
    request = json.dumps([MODEL, EFFORT, prompt, schema]).encode()
    key = hashlib.sha256(request).hexdigest()
    if path.exists():
        record = json.loads(path.read_text())
        if (record["sha256"], record["model"], record["effort"]) != (key, MODEL, EFFORT):
            raise ValueError(f"{path}: inputs changed, use another --results folder")
        return record["answers"]
    if not run:
        return None
    print(path.name, flush=True)
    answers, usage = classify(prompt, schema)
    if validate:
        validate(answers)
    record = dict(model=MODEL, effort=EFFORT, sha256=key, usage=usage, answers=answers)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x") as stream:
        json.dump(record, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
    return answers
