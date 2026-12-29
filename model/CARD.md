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
where an agent haggles for a person over a live phone call, with another agent or with a person. It runs on an ordinary processor in about 1 GB
of memory.

It has six narrow jobs. It understands what a person tells their agent before the call, their
private remarks during it, and what the other person says when they have no agent. It finds which known fact answers a
question, picks a tactic by name from a menu that code has priced, and words the line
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
| Practice exam, 207 cases, right | 91.3% | 54.6% |
| Practice exam, wrong without asking first | 2.4% | 24.2% |
| The same, heard over a simulated phone line, right | 84.1% | 49.8% |
| The same, wrong without asking first | 5.3% | 25.1% |
| Final exam, 77 cases, right | 90.9% | 55.8% |
| Final exam, wrong without asking first | 0 of 77 | 15 of 77 |
| Final exam for people without an agent, 40 cases, right | 82.5% | 50.0% |
| The same, wrong without asking first | 3 of 40 | 4 of 40 |
| Phrases kept out of the first training, 95, right | 80.0% | not run |

The final exams were scored once on this version. The 77 cases were also scored once on the version before it. We wrote the training data and the exams, so
expect lower scores with real callers. Hints are the weakest area, such as "my neighbor has a flatbed he
never uses".

## Training

This is [Qwen3-0.6B](https://huggingface.co/Qwen/Qwen3-0.6B) by the Qwen team (Apache 2.0), changed by
further training of its upper 14 layers. The examples come from our own phrase bank, self-play between
two agents, and lines that agents running on Qwen3-4B (Apache 2.0) wrote and debated. No real calls or
personal data were used. A last course used 5,787 examples
that synthetic voices read out over a simulated phone line and a speech recognizer wrote down again. It started from the average
of two earlier training runs. The weights are stored in 8-bit form.
[The pipeline](https://github.com/RatChakraborty/TwilioVoiceAIHackathonProject/tree/hagglebot/model) is
public.

## Limits

- English only, and trained on second-hand sales between two people.
- It can misread slang and hints. Below a set confidence, Hagglebot asks the person what they meant.
- It can describe an item in ways the listing doesn't. Hagglebot's checks stop the kinds we know about.

SHA-256 of `hagglebot-0.6b-q8.gguf`: `SHA256`
