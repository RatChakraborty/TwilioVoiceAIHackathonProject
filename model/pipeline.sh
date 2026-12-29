#!/bin/sh
# The whole training pipeline: ./pipeline.sh FOLDER
# Takes about eleven hours on four processor cores with 15 GB of memory. No graphics card is needed.
# Run it with a Python that has torch, transformers, pydantic, pydantic-settings and httpx, and for the phone
# speech piper-tts, faster-whisper and scipy, with a few English Piper voices in FOLDER/voices.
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

# A second model with more debated lines, then the average of the two.
python "$here/lines.py" "$work/teacher" "$work/lines.jsonl" --minutes 75 --seed 12
python "$here/mix.py" "$work"
python "$here/train.py" "$work/stage1" "$work/mixed.jsonl" "$work/stage2b" \
  --held "$work/held.jsonl" --batch 16 --rate 6e-5
python "$here/blend.py" "$work/stage2" "$work/stage2b" "$work/blend"

# Then real calls: people who talk to the agent, questions, and speech with a phone line's mistakes in it.
python "$here/talk.py" "$work/talk.jsonl" 12000
python "$here/over_the_phone.py" "$work" 6000
python "$here/mix.py" "$work" --calls
python "$here/train.py" "$work/blend" "$work/mixed_calls.jsonl" "$work/final" \
  --held "$work/held_calls.jsonl" --batch 16 --rate 5e-5
echo "Now convert $work/final with llama.cpp's convert_hf_to_gguf.py --outtype q8_0, then run"
echo "LOCAL_MODEL_PATH=... python -m hagglebot.exam        # and again with --spoken and with --talk"
echo "When the scores are good, upload it with: python $here/publish.py FILE.gguf OWNER/NAME"
