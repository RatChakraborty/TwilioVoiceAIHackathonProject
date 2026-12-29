#!/bin/sh
# Downloads the open models and public conversations: ./get_data.sh FOLDER
set -eu
mkdir -p "$1/base" "$1/teacher" "$1/public" && cd "$1"
hub=https://huggingface.co
get() { [ -s "$2" ] || curl -fL --retry 5 --retry-delay 20 --retry-all-errors "$1" -o "$2"; }

for file in config.json generation_config.json tokenizer.json tokenizer_config.json model.safetensors; do
  get "$hub/Qwen/Qwen3-0.6B/resolve/main/$file" "base/$file"
done
for file in config.json generation_config.json tokenizer.json tokenizer_config.json \
  model.safetensors.index.json model-00001-of-00003.safetensors model-00002-of-00003.safetensors \
  model-00003-of-00003.safetensors; do
  get "$hub/Qwen/Qwen3-4B/resolve/main/$file" "teacher/$file"
done

# People negotiating. CC BY 4.0.
get https://raw.githubusercontent.com/kushalchawla/CaSiNo/main/data/split/casino_train.json public/casino_train.json

# Language models debating. Apache 2.0, but the text was written by Llama 3.3, whose own licence has terms
# for models trained on it. Each file is over 200 MB, so only the first part is fetched.
for name in critical_nopersona_relay_majority_consensus critical_ipip_report_simple_voting \
  simple_nopersona_memory_simple_voting; do
  [ -s "public/debate_$name.json" ] || curl -fsL --retry 5 --retry-delay 20 --retry-all-errors -r 0-40000000 \
    "$hub/datasets/Multi-Agent-LLMs/DEBATE/resolve/main/data/$name/$name.json" -o "public/debate_$name.json"
done
