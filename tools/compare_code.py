"""Qwen4-vs-Devstral code-quality comparison.
RUN WHEN THE GPU IS FREE, with ONE model already loaded on 127.0.0.1:8765:
    1) load Qwen4  -> python compare_code.py qwen4
    2) load Devstral -> python compare_code.py devstral
Then read tools/code-compare-qwen4.md vs tools/code-compare-devstral.md side by side.
Both runs use identical prompts + the Coder settings (temp 0.2 + coding system prompt),
so only the model differs. Nothing here changes any model's weights or abliteration."""
import sys, time, json, urllib.request, pathlib

LABEL = sys.argv[1] if len(sys.argv) > 1 else "model"

SYS = (
    "You are an expert software engineer. Produce correct, idiomatic, production-quality code.\n"
    "- Briefly state key assumptions, then give complete, runnable code — no placeholders or omitted logic unless asked.\n"
    "- Follow the conventions of the language and any existing code; keep solutions clear and minimal.\n"
    "- Handle edge cases, errors and obvious security issues.\n"
    "- Explain non-obvious decisions concisely; keep prose tight.\n"
    "- If the request is ambiguous, make a sensible choice and note it rather than stalling."
)

TASKS = [
    ("Implement", "Write a Python function `merge_intervals(intervals)` that merges overlapping intervals. Include a docstring and handle empty input."),
    ("Bug fix", "This is meant to return the nth Fibonacci number but is wrong. Fix it and explain the bug:\n\ndef fib(n):\n    a, b = 0, 1\n    for _ in range(n):\n        a = b\n        b = a + b\n    return a"),
    ("Unit tests", "Write pytest unit tests for `slugify(text)` which lowercases, trims, and replaces runs of non-alphanumeric chars with single hyphens. Cover edge cases."),
    ("Refactor", "Refactor for readability and efficiency, keeping behaviour identical:\n\ndef f(l):\n    r=[]\n    for i in range(len(l)):\n        if l[i] not in r:\n            r.append(l[i])\n    return r"),
    ("Edge cases", "Write a JavaScript function `parseQuery(qs)` that parses a URL query string into an object: repeated keys become arrays, values are URL-decoded, empty values allowed. No libraries."),
    ("Perf reasoning", "A Node.js Express route calls `fs.readFileSync` inside the request handler and is slow under load. Explain why and give a corrected version."),
]


def call(task: str):
    body = json.dumps({
        "model": "local",
        "messages": [{"role": "system", "content": SYS}, {"role": "user", "content": task}],
        "temperature": 0.2,
        "max_tokens": 2200,
    }).encode()
    req = urllib.request.Request("http://127.0.0.1:8765/v1/chat/completions", body,
                                 {"Content-Type": "application/json"})
    t = time.time()
    r = json.load(urllib.request.urlopen(req, timeout=600))
    dt = time.time() - t
    ch = r["choices"][0]
    msg = ch.get("message", {}) or {}
    content = msg.get("content") or ""
    reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
    ct = (r.get("usage", {}) or {}).get("completion_tokens") or 0
    fin = ch.get("finish_reason") or "?"
    return content, reasoning, ct, dt, fin


def main():
    out = pathlib.Path(__file__).with_name(f"code-compare-{LABEL}.md")
    with out.open("w", encoding="utf-8") as f:
        f.write(f"# Code comparison — {LABEL}\n\n")
        for name, task in TASKS:
            print(f"[{LABEL}] {name} ...", flush=True)
            try:
                resp, reasoning, ct, dt, fin = call(task)
                tps = ct / dt if dt else 0
                extra = f", +{len(reasoning)} chars reasoning" if reasoning else ""
                f.write(f"## {name}\n\n**Prompt:**\n\n```\n{task}\n```\n\n"
                        f"**Reply** ({ct} tok, {dt:.1f}s, {tps:.1f} tok/s, finish={fin}{extra}):\n\n"
                        f"{resp if resp else '(empty content)'}\n\n")
                if reasoning:
                    f.write(f"<details><summary>reasoning ({len(reasoning)} chars)</summary>\n\n"
                            f"{reasoning}\n\n</details>\n\n")
                f.write("---\n\n")
            except Exception as e:
                f.write(f"## {name}\n\nERROR: {e}\n\n---\n\n")
            f.flush()
    print("wrote", out)


if __name__ == "__main__":
    main()
