"""AI Radar settings (kv `radar_settings`): the sources, the user's interests, the schedule and who writes the digests.
The model endpoint and its API key are Repo Insights' (insights ⚙)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..errors import ApiError
from ..kv import kv_get, kv_put

KEY = "radar_settings"
TYPES = ("arxiv", "hf_papers", "hf_models", "hf_datasets", "hf_spaces", "gh_releases", "gh_new", "hn", "rss", "page")
KINDS = ("paper", "model", "dataset", "space", "release", "repo", "blog", "community")
ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
REPO = re.compile(r"^[\w.-]+/[\w.-]+$")

DEFAULT_INTERESTS = (
    "All of deep learning: LLMs and foundation models (architectures, pre-training, post-training / RL, reasoning, agents), "
    "multimodal and vision, generative models (diffusion, video, audio), efficient training and inference (kernels, compilers, "
    "quantization, distributed systems, serving), evaluation and safety, open models and datasets, and the tools around them.")


def _rss(id_: str, name: str, url: str, kind: str = "blog", enabled: bool = True) -> dict[str, Any]:
    return {"id": id_, "name": name, "type": "rss", "kind": kind, "url": url, "enabled": enabled}


DEFAULT_SOURCES: list[dict[str, Any]] = [
    {"id": "arxiv", "name": "arXiv", "type": "arxiv", "kind": "paper", "enabled": True,
     "categories": ["cs.LG", "cs.CL", "cs.CV", "cs.AI", "stat.ML"]},
    {"id": "hf-papers", "name": "Hugging Face Daily Papers", "type": "hf_papers", "kind": "paper", "enabled": True},
    {"id": "hf-models", "name": "Hugging Face trending models", "type": "hf_models", "kind": "model", "enabled": True, "limit": 30},
    {"id": "hf-datasets", "name": "Hugging Face trending datasets", "type": "hf_datasets", "kind": "dataset", "enabled": True, "limit": 20},
    {"id": "hf-spaces", "name": "Hugging Face trending Spaces", "type": "hf_spaces", "kind": "space", "enabled": False, "limit": 20},
    {"id": "gh-releases", "name": "GitHub releases", "type": "gh_releases", "kind": "release", "enabled": True,
     "repos": ["pytorch/pytorch", "vllm-project/vllm", "sgl-project/sglang", "huggingface/transformers", "huggingface/diffusers",
               "triton-lang/triton", "NVIDIA/TensorRT-LLM", "deepspeedai/DeepSpeed", "jax-ml/jax", "ollama/ollama",
               "huggingface/trl", "flashinfer-ai/flashinfer", "pytorch/ao", "Dao-AILab/flash-attention", "unslothai/unsloth"]},
    {"id": "gh-new", "name": "New GitHub repositories", "type": "gh_new", "kind": "repo", "enabled": True,
     "topics": ["llm", "deep-learning", "machine-learning", "generative-ai", "ai-agents"], "min_stars": 300},
    {"id": "hn", "name": "Hacker News front page (AI)", "type": "hn", "kind": "community", "enabled": True, "min_points": 80},
    _rss("openai", "OpenAI", "https://openai.com/news/rss.xml"),
    {"id": "anthropic", "name": "Anthropic", "type": "page", "kind": "blog", "enabled": True, "url": "https://www.anthropic.com/news",
     "pattern": "/news/"},
    _rss("deepmind", "Google DeepMind", "https://deepmind.google/blog/rss.xml"),
    _rss("google-research", "Google Research", "https://research.google/blog/rss/"),
    {"id": "meta-ai", "name": "Meta AI", "type": "page", "kind": "blog", "enabled": True, "url": "https://ai.meta.com/blog/", "pattern": "/blog/"},
    _rss("meta-eng", "Engineering at Meta", "https://engineering.fb.com/feed/", enabled=False),
    _rss("msr", "Microsoft Research", "https://www.microsoft.com/en-us/research/feed/"),
    _rss("apple-ml", "Apple Machine Learning Research", "https://machinelearning.apple.com/rss.xml"),
    _rss("nvidia-dev", "NVIDIA Technical Blog", "https://developer.nvidia.com/blog/feed"),
    _rss("nvidia", "NVIDIA Blog", "https://blogs.nvidia.com/feed/", enabled=False),
    _rss("aws-ml", "AWS Machine Learning", "https://aws.amazon.com/blogs/machine-learning/feed/", enabled=False),
    _rss("pytorch", "PyTorch", "https://pytorch.org/blog/feed/"),
    _rss("hf-blog", "Hugging Face", "https://huggingface.co/blog/feed.xml"),
    _rss("qwen", "Qwen", "https://qwenlm.github.io/blog/index.xml"),
    _rss("together", "Together AI", "https://www.together.ai/blog/rss.xml"),
    _rss("databricks", "Databricks", "https://www.databricks.com/feed", enabled=False),
    _rss("ollama", "Ollama", "https://ollama.com/blog/rss.xml", enabled=False),
    _rss("bair", "Berkeley AI Research", "https://bair.berkeley.edu/blog/feed.xml"),
    _rss("lilian-weng", "Lil'Log (Lilian Weng)", "https://lilianweng.github.io/index.xml"),
    _rss("karpathy", "Andrej Karpathy", "https://karpathy.bearblog.dev/feed/"),
    _rss("raschka", "Ahead of AI (Sebastian Raschka)", "https://magazine.sebastianraschka.com/feed"),
    _rss("interconnects", "Interconnects (Nathan Lambert)", "https://www.interconnects.ai/feed"),
    _rss("import-ai", "Import AI (Jack Clark)", "https://importai.substack.com/feed"),
    _rss("latent-space", "Latent Space", "https://www.latent.space/feed"),
    _rss("simon-willison", "Simon Willison", "https://simonwillison.net/atom/everything/", kind="community"),
    _rss("the-gradient", "The Gradient", "https://thegradient.pub/rss/"),
]
BUILTIN = {s["id"] for s in DEFAULT_SOURCES}
REPORTS = {"week": True, "month": True, "quarter": False, "year": False}  # the scheduled reports (made once the period has ended)


def defaults(state_dir: Path) -> dict[str, Any]:
    return {
        "data_dir": str(Path(state_dir) / "radar"),
        "interests": DEFAULT_INTERESTS,
        "sources": [dict(s) for s in DEFAULT_SOURCES],
        # the daily fetch and digest of what is new, and (once a period has ended) its report: off until turned on
        "schedule": {"enabled": False, "time": "07:30", "reports": dict(REPORTS)},
        "timezone_offset": 8,  # the schedule's time and the days are in UTC+8
        "llm": {"mode": "api", "provider": None, "model": None, "variant": None},
    }


def load(ctx: Any) -> dict[str, Any]:
    d = defaults(ctx.settings.state_dir)
    s = kv_get(ctx, KEY, {}) or {}
    out = {**d, **{k: v for k, v in s.items() if k in d}}
    sc = s.get("schedule") or {}
    rep = {**REPORTS, **({"week": sc["weekly"]} if "weekly" in sc else {}), **(sc.get("reports") or {})}  # ("weekly": before reports)
    out["schedule"] = {"enabled": bool(sc.get("enabled", False)), "time": sc.get("time") or d["schedule"]["time"],
                       "reports": {k: bool(rep[k]) for k in REPORTS}}
    out["llm"] = {**d["llm"], **(s.get("llm") or {})}
    saved = [x for x in s.get("sources") or [] if isinstance(x, dict) and x.get("id")]
    have = {x["id"] for x in saved}
    base = {x["id"]: x for x in DEFAULT_SOURCES}
    # a built-in source keeps its type (and its defaults for what was not saved); new built-ins appear at their place
    merged = [{**base[x["id"]], **x, "type": base[x["id"]]["type"]} if x["id"] in base else x for x in saved]
    for i, x in enumerate(DEFAULT_SOURCES):
        if x["id"] not in have:
            merged.insert(min(i, len(merged)), dict(x))
    out["sources"] = [{**x, "builtin": x["id"] in BUILTIN} for x in merged] if s.get("sources") is not None else \
        [{**x, "builtin": True} for x in d["sources"]]
    return out


def _str_list(v: Any, pat: re.Pattern[str] | None, what: str, n: int = 60) -> list[str]:
    out = []
    for x in v or []:
        x = str(x).strip()
        if not x:
            continue
        if pat is not None and not pat.match(x):
            raise ApiError(400, "INVALID_SOURCE", f"{what}: {x!r} is not valid")
        out.append(x[:100])
    return list(dict.fromkeys(out))[:n]


def _source(x: Any) -> dict[str, Any]:
    if not isinstance(x, dict):
        raise ApiError(400, "INVALID_SOURCE", "a source is an object")
    sid = str(x.get("id") or "").strip().lower()
    if not ID.match(sid):
        raise ApiError(400, "INVALID_SOURCE", f"{sid!r}: an id is lower-case letters, digits, - and _")
    base = next((b for b in DEFAULT_SOURCES if b["id"] == sid), None)
    typ = base["type"] if base else str(x.get("type") or "rss")
    if typ not in TYPES or (base is None and typ not in ("rss", "page")):
        raise ApiError(400, "INVALID_SOURCE", f"{sid}: a source you add is an RSS / Atom feed or a page of links")
    kind = str(x.get("kind") or (base or {}).get("kind") or "blog")
    if kind not in KINDS:
        raise ApiError(400, "INVALID_SOURCE", f"{sid}: kind is one of {', '.join(KINDS)}")
    out: dict[str, Any] = {"id": sid, "name": str(x.get("name") or (base or {}).get("name") or sid).strip()[:80], "type": typ, "kind": kind,
                           "enabled": bool(x.get("enabled", True))}
    if typ in ("rss", "page"):
        url = str(x.get("url") or (base or {}).get("url") or "").strip()
        if not re.match(r"^https?://\S+$", url):
            raise ApiError(400, "INVALID_SOURCE", f"{out['name']}: give the feed's http(s) address")
        out["url"] = url[:500]
        if typ == "page":
            out["pattern"] = str(x.get("pattern") or (base or {}).get("pattern") or "/")[:200]
    if typ == "arxiv":
        out["categories"] = _str_list(x.get("categories", (base or {}).get("categories")), re.compile(r"^[a-z-]+(\.[A-Za-z-]+)?$"), "arXiv category", 20)
    if typ == "gh_releases":
        out["repos"] = _str_list(x.get("repos", (base or {}).get("repos")), REPO, "repository (owner/name)", 80)
    if typ == "gh_new":
        out["topics"] = _str_list(x.get("topics", (base or {}).get("topics")), re.compile(r"^[a-z0-9][a-z0-9-]{0,49}$"), "topic", 10)
        out["min_stars"] = max(1, min(100_000, int(x.get("min_stars", (base or {}).get("min_stars", 300)))))
    if typ == "hn":
        out["min_points"] = max(1, min(5000, int(x.get("min_points", (base or {}).get("min_points", 80)))))
    if typ in ("hf_models", "hf_datasets", "hf_spaces"):
        out["limit"] = max(1, min(100, int(x.get("limit", (base or {}).get("limit", 30)))))
    return out


def save(ctx: Any, patch: dict[str, Any]) -> dict[str, Any]:
    cur = load(ctx)
    if patch.get("data_dir"):
        p = Path(str(patch["data_dir"])).expanduser()
        if not p.is_absolute():
            raise ApiError(400, "INVALID_PATH", "give an absolute folder")
        try:
            p.mkdir(parents=True, exist_ok=True, mode=0o700)
        except OSError as exc:
            raise ApiError(400, "NOT_WRITABLE", f"cannot use {p}: {exc}")
        cur["data_dir"] = str(p)
    if "interests" in patch:
        cur["interests"] = str(patch["interests"] or "").strip()[:4000] or DEFAULT_INTERESTS
    if "sources" in patch:
        srcs = [_source(x) for x in patch["sources"] or []]
        if len({x["id"] for x in srcs}) != len(srcs):
            raise ApiError(400, "INVALID_SOURCE", "two sources have the same id")
        cur["sources"] = srcs[:200]
    if "schedule" in patch:
        sc = patch["schedule"] or {}
        t = str(sc.get("time", cur["schedule"]["time"]))
        if not TIME.match(t):
            raise ApiError(400, "INVALID_TIME", "the time as HH:MM")
        rep = sc.get("reports") or {}
        cur["schedule"] = {"enabled": bool(sc.get("enabled", cur["schedule"]["enabled"])), "time": t,
                           "reports": {k: bool(rep.get(k, cur["schedule"]["reports"][k])) for k in REPORTS}}
    if "timezone_offset" in patch:
        cur["timezone_offset"] = max(-12, min(14, int(patch["timezone_offset"])))
    if "llm" in patch:
        v = patch["llm"] or {}
        if v.get("mode", "api") not in ("api", "agent"):
            raise ApiError(400, "INVALID_MODE", "mode is api or agent")
        cur["llm"] = {"mode": v.get("mode", "api"), **{k: (str(v[k])[:300] if v.get(k) else None) for k in ("provider", "model", "variant")}}
    cur["sources"] = [{k: v for k, v in x.items() if k != "builtin"} for x in cur["sources"]]
    kv_put(ctx, KEY, cur)
    return load(ctx)


def data_dir(ctx: Any) -> Path:
    p = Path(load(ctx)["data_dir"]).expanduser()
    p.mkdir(parents=True, exist_ok=True)
    return p
