---
license: apache-2.0
base_model: Qwen/Qwen3-0.6B
base_model_relation: finetune
language: en
library_name: llama.cpp
pipeline_tag: text-generation
tags: [gguf, negotiation, voice-agent]
---

# Hagglebot 0.6B

The small language model inside [Hagglebot](https://github.com/RatChakraborty/TwilioVoiceAIHackathonProject),
where two people's agents haggle over a live phone call. It runs on an ordinary processor in about 1 GB
of memory.

It has four narrow jobs. It understands what a person tells their agent before the call, understands
private remarks during it, picks a tactic by name from a menu that code has priced, and words the line
with `PRICE` where the amount goes. Code sets every number and checks every answer, so don't use this
model for haggling without those checks. It isn't a general chat model.

## Use it

In a copy of the GitHub repository:

```bash
cd backend && uv sync --extra local && uv run python -m hagglebot.get_model
```

That downloads the version the code was tested with and prints the `LOCAL_MODEL_PATH` line for `.env`.
The prompt format is in `backend/hagglebot/shorthand.py`, `strategy.py` and `speech.py`.

## Results

| | This model | Written rules alone |
| --- | --- | --- |
| Practice exam, 207 cases, right | 89.4% | 50.2% |
| Practice exam, wrong without asking first | 4.8% | 29.0% |
| Final exam, 77 cases, right | 89.6% | 50.6% |
| Final exam, wrong without asking first | 0 of 77 | 19 of 77 |
| Phrases kept out of training, 95, right | 77.9% | not run |

The final exam was scored once, on the finished model. We wrote the training data and the exams, so
expect lower scores with real callers. Hints are the weakest area, such as "my neighbor has a flatbed he
never uses".

## Training

This is [Qwen3-0.6B](https://huggingface.co/Qwen/Qwen3-0.6B) by the Qwen team (Apache 2.0), changed by
further training of its upper 14 layers. The examples come from our own phrase bank, self-play between
two agents, and lines that agents running on Qwen3-4B (Apache 2.0) wrote and debated. No real calls or
personal data were used. The weights are the average of two training runs, stored in 8-bit form.
[The pipeline](https://github.com/RatChakraborty/TwilioVoiceAIHackathonProject/tree/hagglebot/model) is
public.

## Limits

- English only, and trained on second-hand sales between two people.
- It can misread slang and hints. Below a set confidence, Hagglebot asks the person what they meant.
- It can describe an item in ways the listing doesn't. Hagglebot's checks stop the kinds we know about.

SHA-256 of `hagglebot-0.6b-q8.gguf`: `SHA256`
