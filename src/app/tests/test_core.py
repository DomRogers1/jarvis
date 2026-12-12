import os
import socket
import sys
import tempfile
from pathlib import Path

os.environ["LOCALAI_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from localai import netguard, paths, router  # noqa: E402
from localai.settings_store import Settings  # noqa: E402
from localai.storage import Store  # noqa: E402

paths.ensure_dirs()

MODELS = [
    {"id": "qwen", "filename": "Qwen4-35B-A3B-abliterated-Mix-31G.gguf", "tags": ["coding", "general"], "size_bytes": 31e9, "tok_s": None},
    {"id": "devstral", "filename": "Huihui-Devstral-Small-2-24B-Q4_K_M.gguf", "tags": ["coding"], "size_bytes": 14e9, "tok_s": None},
    {"id": "gptoss", "filename": "Huihui-gpt-oss-20b-v2-Q4_K_M.gguf", "tags": ["general"], "size_bytes": 15.8e9, "tok_s": None},
    {"id": "gemma", "filename": "Huihui-gemma-4-31B-i1-Q4_K_M.gguf", "tags": ["general"], "size_bytes": 18.7e9, "tok_s": None},
]

CODING = [
    "Why does this throw?\n```python\nfor i in range(10) print(i)\n```",
    "Write a Rust function that parses a CSV file and returns a Vec of structs",
    "Traceback (most recent call last):\n  File \"app.py\", line 3, in <module>\nKeyError: 'x'",
    "How do I fix a segfault in my C++ program when I delete a pointer twice?",
    "refactor src/server.ts to use async/await instead of callbacks",
]
GENERAL = [
    "What's the capital of Australia?",
    "Give me three ideas for a birthday dinner",
    "Explain why the sky is blue in two sentences",
    "Summarise the plot of Hamlet",
]

fails = 0
for p in CODING:
    c, s = router.classify(p)
    ok = c == "coding"
    fails += not ok
    print(("OK  " if ok else "FAIL"), "coding ", s, repr(p[:50]))
for p in GENERAL:
    c, s = router.classify(p)
    ok = c == "general"
    fails += not ok
    print(("OK  " if ok else "FAIL"), "general", s, repr(p[:50]))

d = router.decide(CODING[1], MODELS, None)
print("coding, nothing loaded ->", d)
assert d["model_id"] in ("devstral", "qwen")
d = router.decide(CODING[1], MODELS, "qwen")
assert d["model_id"] == "qwen", d
d = router.decide(GENERAL[0], MODELS, "devstral")
assert d["model_id"] == "devstral", d          # loaded model, no reload
d = router.decide(GENERAL[0], MODELS, None)
print("general, nothing loaded ->", d)
assert d["model_id"] in ("gptoss", "gemma")
MODELS[3]["tok_s"] = 500
assert router.decide(GENERAL[0], MODELS, None)["model_id"] == "gemma"  # measured speed wins

# storage
st = Store()
c = st.create_chat()
st.add_message(c["id"], "user", "hello world")
st.add_message(c["id"], "assistant", "hi", "thinking", {"tok_s": 10})
assert [m["role"] for m in st.messages(c["id"])] == ["user", "assistant"]
st.delete_last_assistant(c["id"])
assert len(st.messages(c["id"])) == 1
assert st.list_chats("world") and not st.list_chats("zzz")
st.rename_chat(c["id"], "Renamed")
assert st.get_chat(c["id"])["title"] == "Renamed"
st.delete_chat(c["id"])
assert not st.list_chats()

# settings + presets
s = Settings()
p = s.profile("Huihui-Devstral-Small-2-24B-Instruct-2512-abliterated-Q4_K_M")
assert p["display_name"].startswith("Devstral") and "coding" in p["tags"], p
s.update_profile("x", {"temperature": 0.3, "evil": 1})
assert s.profile("x")["temperature"] == 0.3 and "evil" not in s.profile("x")
s.update("voice", {"engine": "future"})          # unknown section is kept
assert Settings().get("voice", "engine") == "future"

# netguard
netguard.set_blocked(True)
try:
    socket.create_connection(("1.1.1.1", 443), timeout=2)
    print("FAIL netguard allowed 1.1.1.1"); fails += 1
except netguard.OutboundBlocked:
    print("OK   netguard blocked 1.1.1.1")
try:
    socket.getaddrinfo("example.com", 443)
    print("FAIL netguard allowed DNS"); fails += 1
except netguard.OutboundBlocked:
    print("OK   netguard blocked DNS")
srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
socket.create_connection(srv.getsockname(), timeout=2).close()
print("OK   loopback still allowed")

print("\nFAILURES:", fails)
sys.exit(1 if fails else 0)
