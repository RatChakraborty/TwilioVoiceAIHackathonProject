"""Average two models trained from the same start: `python blend.py FIRST_DIR SECOND_DIR OUT_DIR`.

It costs no training. The average often keeps the strengths of both and is steadier than either.
"""

import shutil
import sys

import torch
from safetensors.torch import load_file, save_file

first, second, out = sys.argv[1:]
a, b = (load_file(f"{folder}/model.safetensors") for folder in (first, second))
if a.keys() != b.keys():
    raise SystemExit("These two models have different parts.")
shutil.copytree(second, out)
save_file(
    {k: ((a[k].float() + b[k].float()) / 2).to(a[k].dtype).contiguous() for k in a},
    f"{out}/model.safetensors",
    metadata={"format": "pt"},
)
print(f"averaged {len(a)} parts, {sum(not torch.equal(a[k], b[k]) for k in a)} of them different")
