"""Print the llama-server command line the LocalAI app would use for a model (JSON list).

Usage: python server_args.py <model substring> <port> <ctx or 0> <alias>
"""
import json
import sys

sys.path.insert(0, r"C:\LocalAI\src\app")
from localai import model_scan, paths  # noqa: E402
from localai.server_manager import LlamaServer  # noqa: E402
from localai.settings_store import Settings  # noqa: E402

needle, port, ctx, alias = sys.argv[1].lower(), int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
s = Settings()
hits = [m for m in model_scan.scan(s.get("models", "scan_folders")) if needle in m["id"].lower()]
if not hits:
    sys.exit(f"No model matching '{needle}'")
m = hits[0]
prof = s.profile(m["id"], m["filename"])
if ctx > 0:
    prof["ctx"] = ctx
srv = LlamaServer()
srv.port = port
args = srv.build_args(m["path"], prof)
args[0] = str(paths.engine_dir() / "llama-server.exe")
args += ["--alias", alias]
print(json.dumps({"model": m["filename"], "ctx": prof["ctx"], "args": args}))
