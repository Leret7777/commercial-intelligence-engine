# Commercial intelligence engine

Start from the revenue target and work back to the actions.

A model is the brain; the code is everything around it. The code reads every account and every action, the business's own included, and works out where the business stands against its target: one amount per account with a confidence level, what each account is primed for, where it is positioning itself, how relevant the business and its audience are to each other over time, and every gap with its reason. The brain reads all of that and decides the actions. The code checks each choice, prices it in money against the target and in hours, and records it. Later runs judge whether it worked, and those results become the learned weights the next decisions lean on.

Bring your own brain. Someone using the engine through their own agent (Claude Code, for example) is the brain already: the MCP server gives their model the context and takes its choices back. Running the engine on its own, on a schedule, you plug a model in with a setting.

This is version 2. It runs on synthetic data while the core is proven.

## Run it

```
python3 -m ci_engine --data synthetic/data --source sources/synthetic_csv.json --as-of 2026-12-08
```

Options:

- `--learn <folder>` keeps the learning record between runs: recommendations, results, learned weights, relevance over time. Keep the folder private.
- `--send email,webhook` delivers the message. Settings are environment variables, listed in `ci_engine/senders.py`.
- `--mode alerts` sends only new sudden breaks, at once. Run it daily; run the full message weekly.
- `--json` prints everything for other systems; `--out runs/` keeps a copy of every run.
- `python3 -m ci_engine.tell --learn <folder>` lists open recommendations; add an id with `--done yes|no --worked yes|no --note "..."` to say what happened where the data can't show it.
- Leave out `--as-of` to judge from today.

The engine needs only the Python standard library.

What a person receives: the actions first, then where the business stands, which is the reason for them. Where it stands:

```
Target: £100,000 in 2027. Verdict: too ambitious on current evidence (not reachable with what the data shows sells today).
From what you already have, expect about £43,880 (recurring £35,880, one-off £8,000). Gap: £56,120.
Hours: you set no limit, so they are measured from what you did in the last 12 weeks: about 8 a week (4 on clients, 4 on content and your audience). The plan below needs about 7 a week for clients and sales, plus your content: about 12 in all.
Warning: Ferro Dynamics has said they are ending their consulting retainer (£33,000 a year). It is left out of the expected revenue.
Experience: 7 customers sliding, 1 breaking (of 49 scored). A further £2,034 a year is at risk beyond any client already leaving. Biggest slide: Lumen Tech, paying, but no engagement or replies in the last three months.
Start with: 30 more paid subscription (+£2,880, 0 h); 35 more template pack (+£3,500, 0 h); 3 more newsletter sponsorship (+£4,500, 3 h); 1 more consulting retainer (+£33,000, 192 h).
That leaves £12,240 the evidence can't cover.
To make the target reachable, one of these has to become true: 2 × advising (about 2 hours a week); 2 × build tool for company (about 3 hours a week); 3 × freelance project (about 2 hours a week). None has sold yet, so the first step is one small sale of one of them. Their prices are placeholders.
Basket: 1211 accounts reached, worth £49 each a year now; the target needs £83 each. Stages: audience 1107, customer 51, former customer 26, not yet reached 21, prospect 27.
```

The actions, which come first in the message. With no model plugged in, the engine says it has decided nothing and lists what a brain would decide from. With a brain, it lists what to do next. A verdict such as "too ambitious" is never the answer on its own: the brain must give the step that makes the target reachable. This example comes from the stand-in brain the checks use, not a real model:

```
Do next (decided by stand-in brain, checked and priced by the code):
1. Pursue route: consulting_retainer. The route that adds most. (worth about £16,500 a year; 192 hours a year)
2. Fix the cause: Ferro Dynamics. Largest revenue at risk. (worth about £13,200 a year; 2 hours a year)
3. Ask for introduction: Aurora Robotics 1. A close tie works there. (worth about £4,950 a year; 29 hours a year)
4. Reach out: QuantaTech 11. Evidence points to an offer. (worth about £4,422 a year; 33 hours a year)
5. Start posting: revenue operations. The audience is moving there. (worth about £702 a year; 36 hours a year)
6. Engage back: Zane Jones, Noah Mensah, Bola Fofana and 5 more. They engage; you never reply. (worth about £619 a year; 19 hours a year)
7. Keep value coming: Rosa Khan. A pause, not an exit. (worth about £58 a year; 0 hours a year)
The code turned down 3 of the brain's choices; they are in the JSON with the reasons.
```

## Connect your own data

1. Put each platform's export in its own folder, for example `linkedin/` and `substack/`.
2. Run `python3 -m ci_engine.inspect substack/`. It shows the files and their columns, without any values, and drafts `substack/mapping.draft.json`.
3. Check the draft and save it as the source's mapping. Then list the sources and the target in a sources file:
   ```
   {"sources": [{"name": "substack", "data": "substack", "mapping": "mappings/substack.json"},
                {"name": "linkedin", "data": "linkedin", "mapping": "mappings/linkedin.json"}],
    "target": "target.json"}
   ```
4. Run the engine with `--data <the folder holding them> --source sources.json`, or on Google Cloud with `SOURCES=sources.json bash deploy/deploy_service.sh`.

`tests/fixtures/many_sources/` has two made-up platforms connected this way. `sources/substack.json` is a ready mapping for Substack's own export, which has the same shape for every publication.

## Plug in the brain

```
CI_MODEL=gemini CI_MODEL_NAME=gemini-2.5-flash CI_MODEL_KEY=your-key python3 -m ci_engine --data ... --source ... --learn private/learning
```

`CI_MODEL` can be `anthropic`, `gemini` or `openai`. `openai` also covers any service that copies OpenAI's format, including a model on your own machine (add `CI_MODEL_URL=http://localhost:11434/v1` for Ollama). The brain's standing instructions are in `ci_engine/brain/INSTRUCTIONS.md`, the same ones an agent gets through MCP.

What the model does, and what it never does:

- It decides which actions are worth the hours, and explains each one, citing evidence the code gave it.
- It names what unlabelled messages are about, and explains why at-risk customers are at risk, quoting their words.
- It never produces a number that reaches the target. The code works out every amount, chance and hour.
- Every choice is checked. An action that isn't allowed, cites evidence that doesn't exist, or doesn't fit the hours is turned down, and the reason is shown.

## Check it

```
python3 verify.py                  # 85 of 85
python3 tests/check_brain.py       # 18 of 18
python3 tests/check_server.py      # 18 of 18
python3 tests/check_model_slot.py  # 14 of 14
python3 tests/check_many_sources.py # 20 of 20
```

`verify.py` compares the engine with the 20 planted cases in `synthetic/truth/`, which the engine never reads: stages, pause or exit, experience, what each account is primed for, amounts and confidence, every gap with its reason, patterns, relevance between the business and its audience, and revenue against a separate sum of the raw file. The other checks use a stand-in brain, with no real model and no network: good choices are accepted and priced, bad ones refused, and a run on a later date judges what an earlier run recommended and moves the learned weights to a new version.

## How it works

| Part | File | What it does |
| --- | --- | --- |
| Data in | `ci_engine/normalise.py`, `sources/` | Reads any number of sources through their mapping files, cleans them, combines them and matches the same person across them (same email or profile link merges; same name only is flagged). A mapping can read files inside zips, CSV, JSON or JSON lines, rows below notes, names split over columns, many date formats, and snapshot lists (who is on which plan) turned into events. A new source needs a new mapping, not new code. |
| Look inside | `ci_engine/inspect.py` | `python3 -m ci_engine.inspect <folder>` lists every data file in a folder of exports with its columns and what kind of values each holds (never the values), and drafts the mapping. |
| Basket | `ci_engine/basket.py` | Gives every account a stage from behaviour (not yet reached, audience, prospect, customer, former customer), tells a pause from an exit, reads feeling, and passes evidence between people, agents and their companies. |
| Reality check | `ci_engine/reality.py` | Revenue, run rate and committed hours; the routes to the target and the mix the evidence supports; the verdict. |
| Experience | `ci_engine/experience.py` | Experience in place of churn: a score from facts, slow slide or sudden break, and revenue at risk. |
| Actions | `ci_engine/actions.py` | One log of every action, by the business and by everyone else: who, what kind, big or small, what it is about, what it reacts to. |
| Signals and relevance | `ci_engine/signals.py` | The business's positioning and its audience's, read from what each side does, subject by subject; how much they overlap now and window by window; who engages but never hears back. |
| Accounts | `ci_engine/accounts.py` | For every account: one amount with a confidence level, the evidence behind it (agreeing evidence raises confidence, disagreeing evidence is a flag), what it is primed for, its positioning and relevance to the business, any "no" on record, and the hours to win and deliver it. |
| Ask why | `ci_engine/gaps.py` | Every gap with its reason and what to do: not enough known, hasn't moved, experience falling, evidence disagrees, too few in the basket, demand ahead of delivery, own data missing, patterns across the basket, positioning the business can't serve, the business and its audience heading different ways, warm introductions. |
| The brain | `ci_engine/helm.py`, `ci_engine/brain/INSTRUCTIONS.md`, `ci_engine/reader.py` | Gives the model everything above and the actions it may choose; checks and prices what it chooses. |
| Hours | `ci_engine/capacity.py` | The hours the business has really been giving, from its posts, replies and client work, when it sets no limit of its own. |
| Learning | `ci_engine/learning.py` | Records every recommendation, judges it once its check date passes (including whether it was done at all), takes what people say happened (a "no" is evidence), and keeps learned weights that shift with every result, each change kept as a version. Outreach starts from the business's own record. |
| One run | `ci_engine/think.py` | Puts the parts together in order. |
| Actions out | `ci_engine/senders.py` | Email and webhook. Sudden breaks go out at once; everything else weekly. A webhook can feed a CRM, a WhatsApp or SMS gateway, Slack or Teams. |
| Live service | `ci_engine/server.py` | The MCP server. |

## Run it as a live service for agents

`ci_engine/server.py` runs the engine as an MCP server. Fifteen actions, every call behind an access key:

- **Be the brain:** `get_brain_context` (the instructions and everything the code worked out), `submit_actions` (your model's choices, checked, priced and recorded), `record_outcome` (what happened, where the data can't show it), `get_learning` (the learned weights and results).
- **Ask the engine:** `run_reality_check`, `judge_ambition`, `plan_routes`, `get_gaps`, `get_accounts`, `get_account`, `get_relevance`, `get_experience`, `get_basket`, `data_quality`.
- **For the owner:** `get_usage` counts calls per tool, per day and per key. It never keeps what was asked.

```
pip install -r requirements.txt
CI_DATA=synthetic/data CI_SOURCE=sources/synthetic_csv.json CI_API_KEY=choose-a-key CI_LEARN=private/learning python3 -m ci_engine.server
```

It listens on port 8080 at `/mcp`.

## Run it on Google Cloud

- `deploy/deploy_service.sh` puts the live service on Google Cloud and gives you its address and access key. Add `MODEL=... MODEL_NAME=...` to plug in a brain; it asks for the model's key without showing it.
- `deploy/deploy.sh` sets up the weekly job (the full message) and a daily check for sudden breaks.

See `deploy/DEPLOY.md`.

## What is public and what is private

The code and the synthetic sample are public. A real business's target, prices, data, run results, learning record and usage counts live in its private bucket on Google Cloud (or a local `data/` or `private/` folder, which git ignores) and are never committed.

## Rules it follows

- Every number is calculated, never guessed. The model chooses; the code counts.
- Evidence explains an amount; it never adds to it. Different sales do add up.
- A person's or agent's push toward a purchase is evidence for their company's amount, not a second amount.
- Positioning is read from actions, and big actions count more than small ones (a setting, until results set it).
- A route only counts toward the plan if the data shows it already sells. Untested routes are suggested, never counted.
- The only target is the money. Hours are part of the resource stack: if the business sets them in the target file they are a hard limit; if it doesn't, the engine measures the hours it has been giving from what it did (`ci_engine/capacity.py`) and sets every plan against them.
- Not acting on a recommendation is recorded, and read as part of the business's own positioning.
- Every setting is stated in the output, and the starting chances are replaced by results as they come in.

## Skills

[commercial-intelligence-skills](https://github.com/Leret7777/commercial-intelligence-skills) holds the skills that teach an agent the engine's method. Most work in any Claude without the engine; with it, their numbers are exact, and one of them teaches an agent to be the engine's brain.

## Not built yet

- Converters for real sources (LinkedIn, Substack, GitHub). They need the exports.
- The delivery check for physical products: capacity, stock and work in progress.
- A price on each point of experience. It needs history of how experience related to how long customers stayed.
- Paid positioning data from data providers.
- A key for each client of the live service.

## Updating

How the code and the private data each get better: see `UPDATING.md`.

## Licence

Apache License 2.0. See `LICENSE`.

## Synthetic data

`synthetic/` holds the generator and its data. See `synthetic/README.md`.
