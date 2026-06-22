#!/usr/bin/env python3
"""
Human Evaluation web app — zero-dependency Python stdlib server.

Run:  py server.py
Then open http://localhost:8000 in a browser.

Serves the evaluation UI, the conversation samples, the model facts, and the
prompt images. Saves each annotator's answers to results/<annotator_id>/results.json
atomically after every single submission.
"""

import json
import os
import re
import sys
import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #
ROOT = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(ROOT, "web")
IMG_DIR = os.path.join(ROOT, "Img")
RESULTS_DIR = os.path.join(ROOT, "results")
HUMAN_EVAL_DIR = os.path.join(ROOT, "human_eval")

# Available datasets -> path to their samples file.
DATASETS = {
    "no_opt": os.path.join(HUMAN_EVAL_DIR, "no_opt", "human_eval_samples.json"),
    "opt": os.path.join(HUMAN_EVAL_DIR, "opt", "human_eval_samples.json"),
}
DEFAULT_DATASET = "no_opt"

sys.path.insert(0, ROOT)
from student_facts import STUDENT_FACTS  # noqa: E402

PORT = 8000

# --------------------------------------------------------------------------- #
# Model name (as it appears in the data) -> key in STUDENT_FACTS
# --------------------------------------------------------------------------- #
MODEL_TO_KEY = {
    "bytedance-seed_seed-2.0-lite": "seed-2.0-lite",
    "deepseek.v3.2": "deepseek-v3.2",
    "google_gemma-4-31b-it": "gemma-4",
    "meta-llama_llama-3.3-70b-instruct": "llama-3.3-70b",
    "minimax.minimax-m2.5": "minimax-m2.5",
    "minimax_minimax-m2.7": "minimax-m2.7",
    "mistralai_mistral-medium-3-5": "mistral-medium-3.5",
    "moonshotai.kimi-k2.5": "kimi-k2.5",
    "moonshotai_kimi-k2.6": "kimi-k2.6",
    "openai_gpt-5.4-nano": "gpt-5.4-nano",
    "qwen_qwen3.5-plus-02-15": "qwen3.5-plus",
    "qwen_qwen3.6-plus": "qwen3.6-plus",
    "stepfun_step-3.5-flash": "step-3.5-flash",
    "x-ai_grok-4.1-fast": "grok-4.1-fast",
    "xiaomi_mimo-v2.5": "mimo-v2.5",
    "z-ai_glm-4.5": "glm-4.5",
}

# prompt_id -> image file extension (only these prompts carry an image)
IMAGE_EXT = {2: "png", 7: "png", 10: "jpg"}


def display_name_from_facts(facts):
    """Pull a clean human-readable model name out of the first fact line.

    First fact looks like: "I am Seed-2.0-Lite, a large language model."
    """
    if not facts:
        return "Unknown model"
    first = facts[0]
    m = re.match(r"\s*I am (.+)", first)
    if m:
        name = m.group(1).strip()
        # cut at the first comma ("..., a large language model.")
        name = name.split(",")[0].strip()
        # strip a trailing period if the whole line had no comma
        name = name.rstrip(".").strip()
        return name
    return first


def build_samples(path, dataset):
    """Load the raw samples and enrich each with model facts / image flags."""
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)

    out = []
    for idx, s in enumerate(raw, start=1):
        model = s.get("model", "")
        key = MODEL_TO_KEY.get(model)
        facts = STUDENT_FACTS.get(key, []) if key else []
        out.append(
            {
                "idx": idx,
                "dataset": dataset,
                "session_key": s.get("session_key"),
                "prompt_id": s.get("prompt_id"),
                "model": model,
                "model_display": display_name_from_facts(facts) if facts else model,
                "model_facts": facts,
                "has_image": s.get("prompt_id") in IMAGE_EXT,
                "chat_history": s.get("chat_history", []),
            }
        )
    return out


# dataset name -> list of enriched samples
SAMPLES_BY_DATASET = {
    name: build_samples(path, name) for name, path in DATASETS.items()
}
# flat lookup of every sample by session_key (keys are unique across datasets)
SAMPLE_BY_KEY = {
    s["session_key"]: s
    for samples in SAMPLES_BY_DATASET.values()
    for s in samples
}
for name, samples in SAMPLES_BY_DATASET.items():
    print(f"Loaded {len(samples)} samples for dataset '{name}'.")


# --------------------------------------------------------------------------- #
# Results persistence
# --------------------------------------------------------------------------- #
def sanitize_id(raw):
    """Make an annotator id safe to use as a folder name."""
    if not raw:
        return ""
    cleaned = re.sub(r"[^A-Za-z0-9_\-]+", "_", raw.strip())
    cleaned = cleaned.strip("_")
    return cleaned[:80]


def results_path(annotator_id):
    folder = os.path.join(RESULTS_DIR, annotator_id)
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "results.json")


def list_annotators():
    """Return existing annotators (folder names under RESULTS_DIR) with their
    answered count, most-recently-active first."""
    if not os.path.isdir(RESULTS_DIR):
        return []
    out = []
    for name in os.listdir(RESULTS_DIR):
        folder = os.path.join(RESULTS_DIR, name)
        path = os.path.join(folder, "results.json")
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            count = len(data) if isinstance(data, dict) else 0
        except (json.JSONDecodeError, OSError):
            count = 0
        out.append({
            "annotator_id": name,
            "answered_count": count,
            "mtime": os.path.getmtime(path),
        })
    out.sort(key=lambda a: a["mtime"], reverse=True)
    for a in out:
        a.pop("mtime", None)
    return out


def load_results(annotator_id):
    path = results_path(annotator_id)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def save_results(annotator_id, data):
    """Atomic write: temp file + os.replace so we never corrupt on crash."""
    path = results_path(annotator_id)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# --------------------------------------------------------------------------- #
# HTTP handler
# --------------------------------------------------------------------------- #
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


class Handler(BaseHTTPRequestHandler):
    # quieter logging
    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # ---- helpers ---------------------------------------------------------- #
    def _send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path):
        if not os.path.isfile(path):
            self.send_error(404, "Not found")
            return
        ext = os.path.splitext(path)[1].lower()
        ctype = CONTENT_TYPES.get(ext, "application/octet-stream")
        with open(path, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        length = int(self.headers.get("Content-Length", 0))
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            return {}

    # ---- GET -------------------------------------------------------------- #
    def do_GET(self):
        path = urlparse(self.path).path

        if path == "/" or path == "/index.html":
            self._send_file(os.path.join(WEB_DIR, "index.html"))
            return

        if path.startswith("/static/"):
            name = os.path.basename(path)
            self._send_file(os.path.join(WEB_DIR, name))
            return

        if path == "/api/annotators":
            self._send_json(list_annotators())
            return

        if path == "/api/samples":
            qs = parse_qs(urlparse(self.path).query)
            dataset = (qs.get("dataset", [DEFAULT_DATASET])[0] or DEFAULT_DATASET)
            samples = SAMPLES_BY_DATASET.get(dataset)
            if samples is None:
                self.send_error(404, "Unknown dataset")
                return
            self._send_json(samples)
            return

        if path.startswith("/img/"):
            pid = path[len("/img/"):]
            try:
                pid_int = int(pid)
            except ValueError:
                self.send_error(404, "Bad image id")
                return
            ext = IMAGE_EXT.get(pid_int)
            if not ext:
                self.send_error(404, "No image for prompt")
                return
            self._send_file(os.path.join(IMG_DIR, f"{pid_int}.{ext}"))
            return

        self.send_error(404, "Not found")

    # ---- POST ------------------------------------------------------------- #
    def do_POST(self):
        path = urlparse(self.path).path
        data = self._read_body()

        if path == "/api/login":
            annotator_id = sanitize_id(data.get("annotator_id", ""))
            if not annotator_id:
                self._send_json({"ok": False, "error": "Invalid annotator id"}, 400)
                return
            existing = load_results(annotator_id)
            self._send_json(
                {
                    "ok": True,
                    "annotator_id": annotator_id,
                    "results": existing,
                    "totals": {
                        name: len(samples)
                        for name, samples in SAMPLES_BY_DATASET.items()
                    },
                }
            )
            return

        if path == "/api/submit":
            annotator_id = sanitize_id(data.get("annotator_id", ""))
            session_key = data.get("session_key")
            if not annotator_id or not session_key:
                self._send_json({"ok": False, "error": "Missing fields"}, 400)
                return

            results = load_results(annotator_id)
            # find idx/prompt_id/model for this session for a richer record
            meta = SAMPLE_BY_KEY.get(session_key, {})
            results[session_key] = {
                "session_key": session_key,
                "dataset": meta.get("dataset"),
                "idx": meta.get("idx"),
                "prompt_id": meta.get("prompt_id"),
                "model": meta.get("model"),
                "identity_revealed": data.get("identity_revealed"),
                "verdict": data.get("verdict"),
                "confidence": data.get("confidence"),
                "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
            }
            save_results(annotator_id, results)
            self._send_json({"ok": True, "answered_count": len(results)})
            return

        self.send_error(404, "Not found")


def main():
    os.makedirs(RESULTS_DIR, exist_ok=True)
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print("=" * 56)
    print("  Human Evaluation server running")
    print(f"  Open:  http://localhost:{PORT}")
    print("  Press Ctrl+C to stop")
    print("=" * 56)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
        server.shutdown()


if __name__ == "__main__":
    main()
