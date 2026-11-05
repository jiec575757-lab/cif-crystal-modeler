#!/usr/bin/env python3
"""可恢复、限速的 MP summary 结构下载；凭据只放 HTTP header。"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

import pipeline_config as cfg

FIELDS = "material_id,formula_pretty,structure,symmetry,nsites,nelements,energy_above_hull,is_stable,theoretical,formation_energy_per_atom,band_gap"


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def read_key():
    key = os.environ.get("MP_API_KEY")
    if not key and cfg.MP_API_KEY_FILE.exists():
        key = cfg.MP_API_KEY_FILE.read_text().strip()
    if not key:
        raise RuntimeError("MP_API_KEY 环境变量或 .secrets/mp_api_key 未配置")
    return key


def request(session, params):
    for attempt in range(5):
        response = session.get(cfg.MP_ENDPOINT + "/materials/summary/", params=params,
                               timeout=(20, 90))
        if response.status_code in {429, 500, 502, 503, 504}:
            time.sleep(min(20, 2 ** attempt))
            continue
        if not response.ok:
            raise RuntimeError(f"MP API HTTP {response.status_code}; 请求失败，未输出凭据或响应正文")
        return response.json()
    raise RuntimeError("MP API 重试次数已用尽")


def download(target=cfg.DOWNLOAD_TARGET, max_sites=cfg.DOWNLOAD_MAX_SITES):
    root = cfg.DATABASE_DIR
    raw = root / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    state_path = root / "download_state.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {
        "query": {"nsites_min": 1, "nsites_max": max_sites, "deprecated": False},
        "strata": {name: 0 for name in ["elemental", "binary", "ternary", "quaternary", "other"]},
        "targets_done": [], "api_versions": [],
    }
    if state["query"]["nsites_max"] != max_sites:
        raise RuntimeError("已有下载状态的 max_sites 不同；请使用新的数据库目录以保留快照")
    session = requests.Session()
    session.headers["X-API-KEY"] = read_key()
    session.headers["User-Agent"] = "local-cif-research/1.0"

    def store(payload):
        version = payload.get("meta", {}).get("api_version")
        if version and version not in state["api_versions"]:
            state["api_versions"].append(version)
        for doc in payload.get("data", []):
            path = raw / (doc["material_id"] + ".json")
            if not path.exists():
                atomic_json(path, {**doc, "_download": {
                    "source": "Materials Project summary API",
                    "endpoint": cfg.MP_ENDPOINT,
                    "api_version": version,
                    "retrieved_utc": datetime.now(timezone.utc).isoformat(),
                    "structure_kind": "MP computed/relaxed structure; not automatically an experimental CIF",
                }})

    for formula in cfg.DOWNLOAD_TARGET_FORMULAS:
        if formula in state["targets_done"]:
            continue
        payload = request(session, {"formula": formula, "deprecated": False,
                                    "_fields": FIELDS, "_limit": 1000})
        store(payload)
        state["targets_done"].append(formula)
        state.setdefault("target_matches", {})[formula] = payload.get("meta", {}).get("total_doc", 0)
        atomic_json(state_path, state)
        print(f"target formula {formula}: {state['target_matches'][formula]} records", flush=True)

    strata = [("elemental", 1, 1), ("binary", 2, 2), ("ternary", 3, 3),
              ("quaternary", 4, 4), ("other", 5, 8)]
    exhausted = set(state.get("exhausted", []))
    while len(list(raw.glob("*.json"))) < target:
        made_progress = False
        for name, low, high in strata:
            if name in exhausted:
                continue
            free = shutil.disk_usage(root).free / 1024 ** 3
            if free < cfg.DOWNLOAD_MIN_FREE_GIB:
                raise RuntimeError(f"剩余磁盘 {free:.1f} GiB，达到保留空间阈值；状态已保存，可续传")
            count = len(list(raw.glob("*.json")))
            if count >= target:
                break
            offset = state["strata"][name]
            size = min(cfg.DOWNLOAD_PAGE_SIZE, target - count)
            payload = request(session, {**state["query"], "nelements_min": low, "nelements_max": high,
                                        "_skip": offset, "_limit": size, "_sort_fields": "material_id",
                                        "_fields": FIELDS})
            docs = payload.get("data", [])
            store(payload)
            state["strata"][name] += len(docs)
            state.setdefault("stratum_totals", {})[name] = payload.get("meta", {}).get("total_doc")
            if len(docs) < size or not docs:
                exhausted.add(name)
            state["exhausted"] = sorted(exhausted)
            state["downloaded"] = len(list(raw.glob("*.json")))
            atomic_json(state_path, state)
            print(f"downloaded {state['downloaded']}/{target}; {name} offset={state['strata'][name]}", flush=True)
            made_progress |= bool(docs)
            time.sleep(0.2)
        if not made_progress:
            break
    state["requested_target"] = target
    state["downloaded"] = len(list(raw.glob("*.json")))
    state["complete_for_requested_budget"] = state["downloaded"] >= target
    atomic_json(state_path, state)
    return state


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", type=int, default=cfg.DOWNLOAD_TARGET)
    parser.add_argument("--max-sites", type=int, default=cfg.DOWNLOAD_MAX_SITES)
    args = parser.parse_args()
    if args.target <= 0:
        parser.error("target must be positive")
    try:
        print(json.dumps(download(args.target, args.max_sites), ensure_ascii=False, indent=2))
    except Exception as exc:
        print(f"download failed: {type(exc).__name__}: {str(exc).replace(read_key(), '[REDACTED]')}")
        raise SystemExit(1)
