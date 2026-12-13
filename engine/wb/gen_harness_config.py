"""Sinh cordis.patch.yml cho harness từ danh sách model thật của hub.

Chạy:  python gen_harness_config.py [--url http://127.0.0.1:8788] [--dry]
Ghi đè C:\\Users\\<user>\\.dsh\\profiles\\t3-harness\\cordis.patch.yml
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HUB = "http://127.0.0.1:8788"
HUB_DIR = pathlib.Path(r"C:\Users\<user>\Apps\DeepSeekWorkflow\hub\wb-proxy")
TARGET = pathlib.Path(r"C:\Users\<user>\.dsh\profiles\t3-harness\cordis.patch.yml")

# model mặc định cho agent + acp
DEFAULT_MODEL = "deepseek-v4.1-flash"
REASONING_MODELS = {"deepseek-v4.1-flash", "deepseek-v4.1-flash-sg", "max-model"}


def api_key() -> str:
    s = json.loads((HUB_DIR / "accounts" / "settings.json").read_text(encoding="utf-8"))
    return s["api_keys"][0]["key"]


def fetch_models(url: str) -> list[dict]:
    req = urllib.request.Request(url + "/v1/models",
                                 headers={"Authorization": "Bearer " + api_key()})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))["data"]


def yaml_escape(s: str) -> str:
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def build(models: list[dict]) -> str:
    out = []
    out.append("- id: llm-pi-ai")
    out.append("  config:")
    out.append("    providers:")
    out.append("      workbuddy:")
    out.append('        displayName: "WorkBuddy International"')
    out.append("        apiKeyEnv: WORKBUDDY_API_KEY")
    out.append("        api: openai-completions")
    out.append(f"        baseURL: {HUB}/v1")
    out.append("        compat:")
    out.append("          supportsDeveloperRole: false")
    out.append("          maxTokensField: max_tokens")
    out.append("          thinkingFormat: deepseek")
    # KHÔNG đặt `reasoning:` ở cấp provider: nó áp effort cho MỌI model, và model
    # không khai reasoningEfforts sẽ lỗi "does not support reasoning effort".
    # Effort được khai theo từng model từ dữ liệu /v1/models.
    out.append("        models:")

    for m in models:
        mid = m["id"]
        name = m.get("name") or mid
        ctx = int(m.get("context_length") or m.get("max_input_tokens") or 128000)
        max_out = int(m.get("max_output_tokens") or m.get("max_completion_tokens") or 32000)
        vision = bool(m.get("vision"))
        efforts = [str(e) for e in (m.get("reasoning_efforts") or []) if str(e).strip()]
        out.append(f"          - id: {mid}")
        out.append(f"            name: {yaml_escape(name)}")
        out.append(f"            contextWindow: {ctx}")
        out.append(f"            maxTokens: {max_out}")
        out.append("            input:")
        out.append("              - text")
        if vision:
            out.append("              - image")
        if efforts:
            out.append("            reasoningEfforts:")
            for e in efforts:
                out.append(f"              {e}: {e}")

    out.append("- id: agent-default-model")
    out.append('  name: "@deepseek-ai/dsh-agent-default-model"')
    out.append("  config:")
    out.append("    provider: workbuddy")
    out.append(f"    model: {DEFAULT_MODEL}")
    out.append("    reasoningEffort: max")
    out.append("- id: acp")
    out.append("  config:")
    out.append("    provider: workbuddy")
    out.append(f"    model: {DEFAULT_MODEL}")
    return "\n".join(out) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=HUB)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--out", default=str(TARGET))
    a = ap.parse_args()

    models = fetch_models(a.url)
    text = build(models)
    print(f"models: {len(models)}")

    import yaml
    data = yaml.safe_load(text)
    prov = data[0]["config"]["providers"]["workbuddy"]
    print(f"yaml ok | provider models: {len(prov['models'])} | baseURL {prov['baseURL']}")

    if a.dry:
        print(text[:800])
        return 0

    out = pathlib.Path(a.out)
    if out.exists():
        bak = out.with_suffix(".yml.bak")
        bak.write_text(out.read_text(encoding="utf-8"), encoding="utf-8")
        print("backup:", bak)
    out.write_text(text, encoding="utf-8")
    print("wrote:", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
