"""Group the point chips 4 per image (2 x 2) per work zone and batch, so a labeller reads ~35 images, not ~140.

Writes data/work/labelling/sheets/<batch>/sheet_NNN.png and <batch>.json (sheet -> point ids, in reading order:
top-left, top-right, bottom-left, bottom-right). Batches: zaid_1, zaid_2 (West zone), fatimah_1, fatimah_2 (East zone).

    pipeline/.venv/bin/python tools/ai_labelling/make_sheets.py [--extra]

--extra: only the top-up points (G-0331 and up), one new batch per zone: zaid_3, fatimah_3. Existing batches are not touched.
"""
import json
from pathlib import Path

from PIL import Image

WORK = Path(__file__).resolve().parents[2] / "data" / "work" / "labelling"
WHO = {"West zone": "zaid", "East zone": "fatimah"}


def main():
    import sys
    manifest = json.loads((WORK / "manifest.json").read_text())
    extra = "--extra" in sys.argv[1:]  # top-up: only the sample_ids G-0331.. as one new batch per zone (zaid_3, fatimah_3)
    if extra:
        new = {p["id"] for p in json.loads((WORK / "points.json").read_text()) if p["sample_id"] >= "G-0331"}
        manifest = [m for m in manifest if m["id"] in new]
    for zone, who in WHO.items():
        ids = [m["id"] for m in manifest if m["zone"] == zone]
        half = (len(ids) + 1) // 2
        for b, part in ([(3, ids)] if extra else enumerate((ids[:half], ids[half:]), start=1)):
            name = f"{who}_{b}"
            out = WORK / "sheets" / name
            out.mkdir(parents=True, exist_ok=True)
            index = {}
            for s in range(0, len(part), 4):
                group = part[s:s + 4]
                chips = [Image.open(WORK / "chips" / f"{i}.png") for i in group]
                w, h = chips[0].size
                sheet = Image.new("RGB", (2 * w + 10, 2 * h + 10), (90, 90, 90))
                for k, c in enumerate(chips):
                    sheet.paste(c, ((k % 2) * (w + 10), (k // 2) * (h + 10)))
                fn = f"sheet_{s // 4 + 1:03d}.png"
                sheet.save(out / fn)
                index[str(out / fn)] = group
            (WORK / "sheets" / f"{name}.json").write_text(json.dumps(index, indent=1))
            print(name, len(part), "points,", len(index), "sheets")


if __name__ == "__main__":
    main()
