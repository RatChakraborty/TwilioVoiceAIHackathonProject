#!/bin/sh
# The whole training pipeline: ./pipeline.sh FOLDER
# Takes about four hours on four processor cores with 15 GB of memory. No graphics card is needed.
# Run it with a Python that has torch, transformers, pydantic, pydantic-settings and httpx.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
work=$(mkdir -p "$1" && cd "$1" && pwd)
"$here/get_data.sh" "$work"

python "$here/make_data.py" "$work/hear.jsonl" 34000                     # briefs and whispers
python "$here/tactics.py" "$work/tactics.jsonl" --haggles 24000          # self-play
python "$here/outside.py" "$work/public" "$work/outside.jsonl"           # public conversations
python "$here/lines.py" "$work/teacher" "$work/lines.jsonl" --minutes 50 # agents debate each line
python "$here/mix.py" "$work"

# First only listening, then all four jobs together.
python "$here/train.py" "$work/base" "$work/hear.jsonl" "$work/stage1" --batch 16 --minutes 40
python "$here/train.py" "$work/stage1" "$work/mixed.jsonl" "$work/stage2" \
  --held "$work/held.jsonl" --batch 16 --rate 6e-5
echo "Now convert $work/stage2 with llama.cpp's convert_hf_to_gguf.py --outtype q8_0, then run"
echo "LOCAL_MODEL_PATH=... python -m hagglebot.exam"
