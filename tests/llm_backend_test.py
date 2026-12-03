#!/usr/bin/env python3
"""Offline checks of the hosted-API back end (no request is sent): message conversion for the Responses API, path scrubbing,
key lookup order, token budget.   tests/llm_backend_test.py [--live]   (--live adds one tiny tool-calling episode on the API)"""
import json, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, llm as L

fails = []
def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)

# ---- scrubbing
t = L.scrub(f'{{"image": "{C.ROOT}/runs/x/render.png", "pdk": "/home/someone/pdks/sky130A"}}')
check("project folder and home folders are rewritten", C.ROOT not in t and "/home/someone" not in t and L.ALIAS + "/runs/x/render.png" in t)
check("paths the model sends back are mapped to the real folder", L.unscrub(L.ALIAS + "/runs/x") == C.ROOT + "/runs/x")

# ---- Responses API conversion
png = os.path.join(tempfile.mkdtemp(), "a.png")
open(png, "wb").write(b"\x89PNG")
msgs = [{"role": "system", "content": "sys " + C.ROOT},
        {"role": "user", "content": "task"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "f", "arguments": "{}"}}],
         "items": [{"type": "reasoning", "id": "rs1", "encrypted_content": "xxx", "summary": []},
                   {"type": "function_call", "call_id": "c1", "name": "f", "arguments": "{}"}]},
        {"role": "tool", "tool_call_id": "c1", "content": json.dumps({"ok": True, "file": C.ROOT + "/a"})},
        {"role": "assistant", "content": "note", "tool_calls": [{"id": "c2", "type": "function", "function": {"name": "g", "arguments": '{"a": 1}'}}]},
        {"role": "tool", "tool_call_id": "c2", "content": "{}"},
        {"role": "user", "content": [{"type": "text", "text": "image:"}, {"type": "image_path", "path": png}]}]
instr, items = L.LLM._wire_responses(msgs)
check("system prompt becomes instructions, scrubbed", instr == "sys " + L.ALIAS)
check("the model's own items are replayed unchanged", items[1]["type"] == "reasoning" and items[1]["encrypted_content"] == "xxx" and items[2]["call_id"] == "c1")
check("tool results become function_call_output, scrubbed", items[3] == {"type": "function_call_output", "call_id": "c1", "output": json.dumps({"ok": True, "file": L.ALIAS + "/a"})})
check("a turn without stored items is rebuilt from its tool calls", items[4] == {"role": "assistant", "content": "note"} and items[5]["type"] == "function_call" and items[5]["name"] == "g")
check("images are sent inline", items[-1]["content"][1]["type"] == "input_image" and items[-1]["content"][1]["image_url"].startswith("data:image/png;base64,"))
check("no request item carries a local path", C.ROOT not in json.dumps(items))

# ---- key lookup: OLA_API_KEY, then the key file, then OPENAI_API_KEY
kf = os.path.join(tempfile.mkdtemp(), "k")
open(kf, "w").write("from-file\n")
old = {k: os.environ.pop(k, None) for k in ("OLA_API_KEY", "OPENAI_API_KEY")}
keep = C.API_KEY_FILE
C.API_KEY_FILE = kf
os.environ["OPENAI_API_KEY"] = "from-generic-variable"
check("the key file comes before a generic OPENAI_API_KEY", C.api_key() == "from-file")
os.environ["OLA_API_KEY"] = "from-ola-variable"
check("OLA_API_KEY comes first", C.api_key() == "from-ola-variable")
C.API_KEY_FILE = keep
for k, v in old.items():
    os.environ.pop(k, None)
    if v is not None:
        os.environ[k] = v

# ---- budget
L.set_budget(100)
L.BUDGET["used"] = 99
a = L.over_budget()
L.BUDGET["used"] = 100
check("the token budget stops further calls", not a and L.over_budget())
L.set_budget(None), L.BUDGET.update(used=0)

if "--live" in sys.argv:
    from ola.runlog import RunLog
    C.use_provider("openai", os.environ.get("OLA_MODEL_NAME") if os.environ.get("OLA_PROVIDER") else "gpt-6.2-sol")
    err = L.check()
    check(f"key and model accepted ({err})", err is None)
    if err is None:
        class TB:
            def call(self, role, name, args):
                return {"ok": True, "w": {"A": 3.2, "B": 4.4, "C": 1.1}.get(args.get("block"), 0)}
        tools = [{"type": "function", "function": {"name": "measure", "description": "width of a block in um",
                                                   "parameters": {"type": "object", "properties": {"block": {"type": "string"}}, "required": ["block"]}}},
                 {"type": "function", "function": {"name": "submit", "description": "final answer",
                                                   "parameters": {"type": "object", "properties": {"order": {"type": "array", "items": {"type": "string"}}},
                                                                  "required": ["order"]}}}]
        out, _ = L.run_episode(L.LLM(), RunLog(tempfile.mkdtemp()), TB(), "worker", "test", "r1", "Act only through tools.",
                               "Blocks A, B, C: measure each, then submit them narrowest first.", tools,
                               {"submit": lambda a: (a.get("order") == ["C", "A", "B"], {"ok": True})}, max_steps=8)
        check("live tool-calling episode ends with the right answer", out["ended"] == "submit")
        print(json.dumps(L.status()))

print(f"{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
