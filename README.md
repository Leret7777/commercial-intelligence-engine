# Commercial intelligence engine

Start from the revenue target and work back to the actions.

You point the engine at a folder of data and a target. It cleans the data itself, sorts every account into a stage, works out where the business stands, tests the routes to the target against the hours available, and gives a verdict as one plain message.

This is version 1.2: the reality check, experience in place of churn, and a slot for any model to explain why. It runs on synthetic data while the core is proven.

## Run it

```
python3 -m ci_engine --data synthetic/data --source sources/synthetic_csv.json --as-of 2026-12-08
```

Options:

- `--json` prints the full result as JSON, for other systems and agents.
- `--out runs/` keeps a copy of every run. That history is what later versions learn from.
- `--send email` delivers the message by email. Settings are environment variables, listed in `ci_engine/senders.py`; any provider with SMTP works.
- Leave out `--as-of` to judge from today.

Only the Python standard library is used.

Example output:

```
Target: £100,000 in 2027. Verdict: too ambitious on current evidence.
From what you already have, expect about £43,880 (recurring £35,880, one-off £8,000). Gap: £56,120.
Hours: 10 a week; 192 of 520 a year already go to current clients, leaving 328.
Warning: Ferro Dynamics has said they are ending their consulting retainer (£33,000 a year). It is left out of the expected revenue.
Experience: 7 customers sliding, 1 breaking (of 49 scored). A further £2,034 a year is at risk beyond any client already leaving. Biggest slide: Lumen Tech, paying, but no engagement or replies in the last three months.
Start with: 30 more paid subscription (+£2,880, 0 h); 35 more template pack (+£3,500, 0 h); 3 more newsletter sponsorship (+£4,500, 3 h); 1 more consulting retainer (+£33,000, 192 h).
That leaves £12,240 the evidence can't cover.
Untested routes that could each fill it in the hours left: 2 × advising (96 h); 3 × freelance project (120 h); 5 × brand partnership (50 h). Test one small before relying on it; their prices are placeholders.
Basket: 1211 accounts reached, worth £49 each a year now; the target needs £83 each. Stages: audience 1107, customer 51, former customer 26, not yet reached 21, prospect 27.
```

## Check it

```
python3 verify.py
```

Compares the engine's answers with the planted cases in `synthetic/truth/`, which the engine never reads, and checks its revenue against a separate sum of the raw file. Current result: 43 of 43 checks pass. `python3 tests/check_server.py` checks the live service's actions (9 of 9 pass). `python3 tests/check_model_slot.py` checks the model slot with stand-in models (14 of 14 pass).

## How it works

| Step | File | What it does |
| --- | --- | --- |
| Data in | `ci_engine/normalise.py` | Reads any source through a mapping file. Parses amounts in mixed formats, estimates missing times from arrival times, maps platform event names onto standard kinds, sorts out-of-order rows, merges people who appear twice, ignores future-dated events. Reports everything it fixed. |
| Mapping | `sources/synthetic_csv.json` | Says which column means what for one source. A new source needs a new mapping, not new engine code. |
| Basket | `ci_engine/basket.py` | Gives every account a stage from its behaviour (not yet reached, audience, prospect, customer, former customer), flags CRM labels that disagree, tells a pause from an exit for former customers, reads feeling from what people wrote, and passes evidence between people, agents and their companies. |
| Reality check | `ci_engine/reality.py` | Works out revenue, recurring run rate and committed hours; leaves out recurring customers who have said they are leaving; tests every route in the catalogue; builds the mix from routes the data has evidence for; names untested routes that could fill what is left; gives the verdict and the message. |
| Experience | `ci_engine/experience.py` | Scores each customer's experience from facts (engagement now against its own early months, reply times and tone, delivery and support problems where a source has them), tells a slow slide from a sudden break, treats a paying customer gone silent as a slide, and ranks revenue at risk against the target without double counting clients already leaving. |
| Actions out | `ci_engine/senders.py` | Emails the message, with the full result attached as JSON. |
| Live service | `ci_engine/server.py` | Runs the engine as an MCP server for agents, with seven read-only actions behind an access key. |

## What is public and what is private

The code and the synthetic sample (including its sample target) are public. A real business's target, prices, data and run results are data, not code: they live in the private bucket on Google Cloud (or a local `data/` or `private/` folder, which git ignores) and are never committed. The engine only reads the target file it is pointed at.

## Skills

[commercial-intelligence-skills](https://github.com/Leret7777/commercial-intelligence-skills) holds 49 skills that teach an AI agent to use this engine's method: setting the target, the reality check, positioning, experience, signals, delivery and more. 43 of them work in any Claude even without this engine; with it, their numbers are exact.

## Build your own view

The engine has no interface, on purpose. It sends its message to channels people already use (email today), and it gives everything else as JSON (`--json`, or the `result.json` attached to every email). If you want a dashboard, build it on the JSON.

## Run it as a live service for agents

`ci_engine/server.py` runs the engine as an MCP server: a service AI agents can call. It offers seven actions, all read-only: `run_reality_check`, `judge_ambition`, `plan_routes`, `data_quality`, `get_basket`, `get_account` and `get_experience`. Every call needs an access key.

```
pip install -r requirements.txt
CI_DATA=synthetic/data CI_SOURCE=sources/synthetic_csv.json CI_API_KEY=choose-a-key python3 -m ci_engine.server
```

It listens on port 8080 at `/mcp`. Check it with `python3 tests/check_server.py`. The engine itself still needs only the standard library; the packages are for the service.

## Plug in your own model

The code works out the facts. A model, if you plug one in, reads each at-risk customer's facts and messages and says why they are at risk, quoting the exact words it relied on. Bring whichever model you like: Claude, Gemini, OpenAI, or one you run yourself.

```
CI_MODEL=gemini CI_MODEL_NAME=gemini-2.5-flash CI_MODEL_KEY=your-key python3 -m ci_engine ...
```

`CI_MODEL` can be `anthropic`, `gemini` or `openai`. `openai` also covers any service that copies OpenAI's format, including a model on your own machine (add `CI_MODEL_URL=http://localhost:11434/v1` for Ollama). Settings are in `ci_engine/reader.py`.

Every answer is checked before it is used. It must be the right shape, and every quote must really appear in that customer's messages. An answer that fails is dropped and the word list answers instead, with the reason it was dropped. No model set means the word list answers, as before. Only customers already flagged at risk are sent, at most 20 a run (`CI_MODEL_MAX`), and each prompt holds only that customer's own facts and messages.

## Run it on Google Cloud

Two ways, sharing the same private data bucket:

- `deploy/deploy_service.sh` puts the live service on Google Cloud and gives you its address and access key.
- `deploy/deploy.sh` sets up a weekly job that runs the engine and emails you the message.

See `deploy/DEPLOY.md`.

## Rules it follows

- Every number is calculated, never guessed.
- A model explains; it never counts. Its quotes are checked against the data, and an answer that fails the check is not used.
- A route only counts toward the plan if the data shows it already sells. Untested routes are suggested, never counted.
- A tested route is assumed able to grow to at most twice today's volume. This is a setting (`GROWTH_CAP`), stated in the output.
- Hours are a hard limit. A route that doesn't fit the hours left is not in the plan.
- Prices come from the target file and are placeholders until market data is plugged in.

## Not built yet

- Learned weights. The experience score's weights and chances are settings for now, stated in the output. Learned weights will come from the outcomes record: what really happened to each customer the engine flagged. That needs months of real customers, so it can't come from test data.
- More jobs for the model slot. Today it explains why customers are at risk. Next: what each customer is primed for, tone and positioning read from text, why there is a gap to the target, and how the business's own behaviour lines up with its customers'.
- Warm-introduction routes. The data for these is already in `synthetic/relationships.csv`.
- Senders beyond email: WhatsApp alerts, CRM tasks and webhooks.

Until each of these is built, the [skills repo](https://github.com/Leret7777/commercial-intelligence-skills) has a skill that guides an agent through it.

## Updating

How the code and the private data each get better: see `UPDATING.md`.

## Licence

Apache License 2.0. See `LICENSE`.

## Synthetic data

`synthetic/` holds the generator and its data. See `synthetic/README.md`.
