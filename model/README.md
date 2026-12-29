# Training Hagglebot's own model

One small open model does the language work of a call. It is
[Qwen3-0.6B](https://huggingface.co/Qwen/Qwen3-0.6B) (Apache 2.0) with further training by us. It runs
on an ordinary processor inside the server and has six jobs.

| Job | It is shown | It answers with |
| --- | --- | --- |
| Brief | One answer from the person | A short code, such as `limit=230` |
| Whisper | One private remark | A short code, such as `want=tonight` |
| Talk | One sentence from a person who haggles with the agent directly | The same kind of code |
| Question | A question and the facts this agent may give | The letter of the fact that answers it, or `none` |
| Tactic | Public offers and one word for how much room is left | A name from a menu that code has priced |
| Line | The move, the item and the last line spoken | The sentence to say, with `PRICE` for the amount |

Every answer is checked. If one fails, the written rules, the engine's own plan or a written line take
over.

## Run it

```bash
./pipeline.sh /path/to/work
```

It takes about eleven hours on four processor cores with 15 GB of memory, without a graphics card.

1. **Listening** (`make_data.py`, `more_words.py`) builds 34,000 briefs and whispers with the right answer
   for each. One in five of the phrases in `more_words.py` is kept out, to test on unseen wording.
2. **Self-play** (`tactics.py`) plays thousands of haggles, tries every open tactic at random points
   and keeps the one that ended best.
3. **Debate** (`lines.py`) has agents argue over how to say each move. A larger open model, Qwen3-4B
   (Apache 2.0), plays two writers. Two drafts from our own phrase bank compete with theirs. Drafts that
   break a rule are thrown out, then three critics with different priorities vote.
4. **Public conversations** (`outside.py`) prepares two public datasets for a comparison run.
5. **Training** (`mix.py`, `train.py`) teaches listening first and then all four jobs together.
   It saves its progress as it goes. If it stops, run the same command again and it carries on. Allow
   about 11 GB of memory.
6. **Averaging** (`blend.py`) takes the mean of two trained models. The final model averages one trained
   on the first set of lines and one trained on the larger set with the extra phrases.
7. **Real calls** (`talk.py`, `over_the_phone.py`, `mix.py --calls`) is a second course for the averaged model.
   `talk.py` writes what people say when they haggle with the agent themselves, and questions with their facts.
   `over_the_phone.py` reads 6,000 examples out in several synthetic voices, adds noise, squeezes them into 8 kHz phone
   sound and has a speech recognizer write them down again. The model then learns from the text a phone line
   really delivers, such as "2-10" for 210. An example is dropped if its amount didn't survive.
8. **Scoring** uses `python -m hagglebot.exam` for listening, with `--spoken` for the same exam over a phone line and
   `--talk` for people without an agent. `check.py` scores lines and tactics.
9. **Publishing** (`publish.py`) uploads the finished file to Hugging Face and writes its exact version
   and checksum to `backend/hagglebot/model.json`. Once that change is on GitHub, the Model check
   downloads the file, runs the practice exam with minimum scores and rehearses whole calls. Docker
   builds with the same file.

## Results

| | Written rules | First model | Second model | Average (published first) | After real calls (final) |
| --- | --- | --- | --- | --- | --- |
| Practice exam, 207 cases, right | 54.6% | 87.9% | 87.4% | 89.4% | 91.3% |
| Practice exam, wrong without asking | 24.2% | 3.9% | 5.8% | 4.8% | 2.4% |
| The same over a phone line, right | 49.8% | not run | not run | 83.1% | 84.1% |
| The same over a phone line, wrong without asking | 25.1% | not run | not run | 6.3% | 5.3% |
| People without an agent, 46 cases, right | 95.7% | not run | not run | 73.9% | 91.3% |
| Questions answered from known facts, 18, right | 100% | not run | not run | 55.6% | 100% |
| Phrases kept out of training, 95, right | not run | 77.9% | 76.8% | 77.9% | 80.0% |
| Tactics that match self-play | 52% to 59% (always steady) | 81.3% | 84.7% | 81.3% | 85.8% |
| Final exam, 77 cases, right | 55.8% | not run | not run | 89.6% | 90.9% |
| Final exam, wrong without asking | 19.5% | not run | not run | 0% | 0% |
| Final exam for people without an agent, 40 cases, right | 50.0% | not run | not run | 67.5% | 82.5% |
| The same, wrong without asking | 10.0% | not run | not run | 7.5% | 7.5% |

The first three models are too close for the practice exam to separate them. We chose the average because it
had the best practice score and spoke well. The second model repeated itself about an item's flaws.

The final model starts from that average and learns real calls on top. Averaging it with its own starting point was no
better, with 80.4% for people without an agent.

**The written rules look best on the 46 practice cases for people without an agent, and that is misleading.** We wrote
those rules after reading the cases. On the 40 final cases, written afterwards and scored once, the rules fell to 50% and
the model held at 82.5%. The server uses the model first and the rules as a check on it.

A model that also learned from the public conversations below scored 88.9% on the practice exam and
77.9% on the unseen phrases, which is no real gain, so the final model doesn't use them.

## Public data

| Data | Used for | Licence |
| --- | --- | --- |
| [CaSiNo](https://github.com/kushalchawla/CaSiNo), people negotiating over camping supplies (Chawla et al., NAACL 2021) | Comparison run | CC BY 4.0 |
| [DEBATE](https://huggingface.co/datasets/Multi-Agent-LLMs/DEBATE), language models debating and voting | Comparison run | Apache 2.0, with text written by Llama 3.3, whose licence has its own terms for models trained on it |

We left out bargaining transcripts whose licence was unclear, or in which agents lie about what an item
is worth.

## What to keep in mind

- We wrote both the training examples and the exams, so the scores show how the model compares with our
  rules. They don't predict accuracy with real callers.
- The practice exams guided our choices along the way. The cases behind `--final` do not. Each published
  version is scored on them once.
- The phone line is simulated, with synthetic voices and our own speech recognizer. Twilio's recognizer and real voices will
  make different mistakes.
- Four of the 95 kept-out phrases are short ones that turned up again in the later training data.
- The debate let through a few dozen lines that describe a condition the listing never mentions. The
  server's speech check now stops such lines.
- The phrase bank and the debate share a style, and the model picks that style up. `check.py --trained`
  shows how many openings are its own.
- We also had the larger model reword the instructions. It misjudged too many of its own sentences, so
  that step was dropped.
- Self-play improved results by only a small amount over the engine's own plan. Its value is variety.
