"""Submit labels from data/work/labelling/labels_<who>_<n>.jsonl through the app's REST API, as that interpreter.

Each line: {"id": 12, "class_2020": "crop", "conf_2020": "high", "class_2024": "built", "conf_2024": "medium", "comment": "..."}
Goes through POST /api/v1/reference-points/<id>/interpretations/ like the Label page does, so the zone rule, validation,
row-level security and the audit log all apply. Points already labelled for a year are skipped (the API refuses doubles).
The comment records that the label came from the AI prototype run.

    LULC_LABEL_PASSWORD=... pipeline/.venv/bin/python tools/ai_labelling/submit_labels.py zaid_1 [zaid_2 ...]
"""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

WORK = Path(__file__).resolve().parents[2] / "data" / "work" / "labelling"
API = os.environ.get("LULC_API", "http://127.0.0.1:8000/api/v1")
CLASSES = {"built", "crop", "veg", "bare", "water"}
PREFIX = "[AI-assisted label, prototype run] "


def call(method, path, body=None, token=None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", "Accept": "application/json",
                                          **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def main():
    dates = {m["id"]: m for m in json.loads((WORK / "manifest.json").read_text())}
    password = os.environ["LULC_LABEL_PASSWORD"]
    tokens = {}
    for batch in sys.argv[1:]:
        who = batch.rsplit("_", 1)[0]
        if who not in tokens:
            st, body = call("POST", "/auth/token/", {"username": who, "password": password})
            if st != 200:
                sys.exit(f"token for {who}: {st} {body}")
            tokens[who] = body.get("token") or body.get("access")
        counts = {}
        for line in (WORK / f"labels_{batch}.jsonl").read_text().splitlines():
            if not line.strip():
                continue
            lab = json.loads(line)
            for year in (2020, 2024):
                cls = lab[f"class_{year}"]
                if cls not in CLASSES:
                    counts["bad class"] = counts.get("bad class", 0) + 1
                    continue
                st, body = call("POST", f"/reference-points/{lab['id']}/interpretations/", {
                    "year": year, "reference_class": cls, "imagery_source": "wayback",
                    "imagery_date": dates[lab["id"]][f"date_{year}"], "confidence": lab.get(f"conf_{year}", "medium"),
                    "comment": PREFIX + lab.get("comment", ""),
                }, tokens[who])
                key = "created" if st == 201 else ("already labelled" if st == 400 and "already" in json.dumps(body) else f"{st} {json.dumps(body)[:120]}")
                counts[key] = counts.get(key, 0) + 1
        print(batch, counts)


if __name__ == "__main__":
    main()
