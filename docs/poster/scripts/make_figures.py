"""Build the small poster images in docs/poster/img/ from the project outputs (originals are never modified).
Run: pipeline/.venv/bin/python docs/poster/scripts/make_figures.py"""
import json, sys
from pathlib import Path
import numpy as np
from PIL import Image
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "data" / "outputs"
IMG = ROOT / "docs" / "poster" / "img"
IMG.mkdir(parents=True, exist_ok=True)
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 24})
NAVY, GOLD = "#1F2A55", "#E0A526"

def crop_white(im, pad=8, thr=250):
    a = np.asarray(im.convert("RGB")).astype(int)
    m = (a < thr).any(axis=2)
    ys, xs = np.where(m)
    return im.crop((max(xs.min()-pad, 0), max(ys.min()-pad, 0), xs.max()+pad, ys.max()+pad))

def save_small(im, name, width, quant=True):
    im = im.convert("RGB")
    h = round(im.height * width / im.width)
    im = im.resize((width, h), Image.LANCZOS)
    if quant:
        im = im.quantize(colors=128, method=Image.MEDIANCUT, dither=Image.NONE)
    im.save(IMG / name, optimize=True)

# --- 1. existing figures (cropped and downscaled copies) ---
fig = OUT / "figures"
for y in (2020, 2024):
    save_small(crop_white(Image.open(fig / f"class_map_{y}.png").convert("RGBA").convert("RGB")), f"class_{y}.png", 700)
save_small(crop_white(Image.open(fig / "change_map.png").convert("RGB")), "change_map.png", 1000)
chips = Image.open(fig / "patch_chips.png").convert("RGB")
chips.crop((0, 15, 1135, 345)).save(IMG / "patch_chips_top2.jpg", quality=84)  # patches #1 and #2, 2020 + 2024
def web(src, box, name, width=1100):
    im = Image.open(IMG / src).convert("RGB").crop(box)
    im.resize((width, round(im.height*width/im.width)), Image.LANCZOS).save(IMG / name, quality=80)
web("raw_map.png", (0, 52, 1500, 900), "web_map.jpg", 1300)
web("raw_explore.png", (0, 52, 1500, 560), "web_explore.jpg", 1300)
web("raw_validation.png", (240, 122, 1248, 590), "web_validation.jpg", 1100)

# --- 2. model comparison (poster-only, large type) ---
tr = json.load(open(ROOT / "data/work/train_results.json"))
DROP = {"Majority class", "Decision Tree (entropy)", "Random Forest (gini)", "Logistic regression (L1)", "RBF SVM (raw features)", "XGBoost (scaled features)"}
rows = [(m["name"], m["cv_macro_f1_mean"], m["test_macro_f1"]) for m in tr["models"] if m["name"] not in DROP]
rows.sort(key=lambda r: r[1])
fig_, ax = plt.subplots(figsize=(10.5, 7.2))
y = np.arange(len(rows))
ax.barh(y+0.2, [r[1] for r in rows], 0.4, color="#2a7de1", label="Tested on unseen 2 km squares")
ax.barh(y-0.2, [r[2] for r in rows], 0.4, color="#e8862a", label="Final test, locked-away squares")
ax.set_yticks(y); ax.set_yticklabels([r[0] for r in rows], fontsize=22)
ax.set_xlim(0.78, 0.93); ax.set_xlabel("Accuracy score (axis starts at 0.78)")
for i, r in enumerate(rows):
    if r[0] in ("XGBoost (tuned)", "Voting ensemble"):
        ax.get_yticklabels()[i].set_fontweight("bold")
ax.legend(loc="upper center", bbox_to_anchor=(0.35, -0.16), ncol=1, fontsize=20, frameon=False)
ax.spines[["top", "right"]].set_visible(False)
fig_.tight_layout(); fig_.savefig(IMG / "models.png", dpi=100); plt.close(fig_)

# --- 3. validation schemes (poster-only) ---
vs = {s["scheme"]: s for s in tr["validation_schemes"]}
items = [("Tested on its own\ntraining data", vs["In-sample"]["macro_f1_mean"], "#9aa0ab"),
         ("Random 20% of pixels", vs["Random holdout"]["macro_f1_mean"], "#9aa0ab"),
         ("Random pixels,\n5 rounds", vs["Random k-fold"]["macro_f1_mean"], "#9aa0ab"),
         ("Unseen 2 km squares,\n5 rounds", vs["Spatial block k-fold"]["macro_f1_mean"], "#2a7de1"),
         ("Locked-away squares", vs["Locked test blocks"]["macro_f1_mean"], "#2a7de1"),
         ("One square at a time\n(all together)", vs["Leave-one-block-out"]["pooled_macro_f1"], "#2a7de1"),
         ("One square at a time\n(average)", vs["Leave-one-block-out"]["macro_f1_mean"], "#c0392b")]
fig_, ax = plt.subplots(figsize=(10.5, 6.4))
yy = np.arange(len(items))[::-1]
ax.barh(yy, [i[1] for i in items], color=[i[2] for i in items], height=0.7)
sd = vs["Leave-one-block-out"]["macro_f1_std"]
for yv, it in zip(yy, items):
    if it is items[-1]:
        ax.text(0.02, yv, f"{it[1]:.3f}", va="center", fontsize=21, fontweight="bold", color="white")
    else:
        ax.text(it[1]+0.008, yv, f"{it[1]:.3f}", va="center", fontsize=21, fontweight="bold")
ax.set_yticks(yy); ax.set_yticklabels([i[0] for i in items], fontsize=22)
ax.set_xlim(0, 1.12); ax.set_xlabel("Accuracy score (macro-F1) of XGBoost")
ax.spines[["top", "right"]].set_visible(False)
fig_.tight_layout(); fig_.savefig(IMG / "validation.png", dpi=100); plt.close(fig_)

# --- 4. study area + reference points (poster-only locator) ---
aoi = json.load(open(ROOT / "data/raw/aoi.geojson"))["features"][0]["geometry"]
dist = json.load(open(ROOT / "data/raw/lahore_district.geojson"))
def rings(g):
    if g["type"] == "Polygon": return [g["coordinates"][0]]
    return [p[0] for p in g["coordinates"]]
fig_, ax = plt.subplots(figsize=(8.5, 8.5))
for r in rings(aoi):
    r = np.array(r); ax.fill(r[:, 0], r[:, 1], color="#eef1f7", ec=NAVY, lw=3, zorder=1)
for f in dist["features"]:
    for r in rings(f["geometry"]):
        r = np.array(r); ax.plot(r[:, 0], r[:, 1], color="#7a7a7a", lw=1.5, ls="--", zorder=2)
ax.plot([74.15, 74.50, 74.50, 74.15, 74.15], [31.35, 31.35, 31.65, 31.65, 31.35], color=GOLD, lw=4, zorder=3)
core = json.load(open(ROOT / "data/work/core_reference_points.json"))
ring = json.load(open(OUT / "reference_points.geojson"))["features"]
ax.scatter([p["lon"] for p in core], [p["lat"] for p in core], s=26, c="#c0392b", zorder=4, label=None)
ax.scatter([f["geometry"]["coordinates"][0] for f in ring], [f["geometry"]["coordinates"][1] for f in ring], s=26, c="#1E7F7A", zorder=4, label=None)
ax.set_aspect(1/np.cos(np.radians(31.5))); ax.axis("off")
fig_.tight_layout(); fig_.savefig(IMG / "study_area.png", dpi=100, bbox_inches="tight", pad_inches=0.05); plt.close(fig_)
print({k: len(core) for k in ["core"]}, len(ring))
