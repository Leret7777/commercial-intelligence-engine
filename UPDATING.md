# Updating the engine

The engine gets better in two places. The public side is the code in this repo. The private side is the data the code reads, kept on Google Cloud and never committed here.

## Public side: the code

Every change follows the same loop:

1. **Change the code.** A new feature, a converter for a new platform, a fixed rule, a new sender.
2. **Run the checks.** `python3 verify.py` must still pass. Every bug found becomes a new planted case in `synthetic/`, so it can never quietly come back.
3. **Save it as a version.** Merge it and label it (for example v1.1) with a short note on what changed.
4. **Redeploy.** Run `bash deploy/deploy.sh` again, or have Google Cloud rebuild when new code lands on GitHub.

Others can propose changes too, such as a converter for a platform the maintainer doesn't use. Changes are reviewed and must pass `verify.py` before they're accepted.

## Private side: the data the code reads

| What | How it is updated | How often |
| --- | --- | --- |
| Weights | A scheduled job recounts outcomes and builds a new weights file. It is tested against the previous one on past data and only switched in if it predicts better. Old versions are kept for rollback. | Monthly, once there are clients |
| Benchmarks | Rebuilt from pooled, anonymised counts, never from fewer than a minimum number of clients | Monthly |
| Market rates | Replaced when new price data arrives | When it changes |
| Client connections | Mapping files fixed when a platform changes its format | When something breaks |
| Targets | Changed by the business itself | Whenever it likes |

Each run already reports what it had to clean. An alert on top of that (a source that suddenly sends nothing, changed columns, a jump in cleaning problems) means nobody has to watch the data by hand.

## The rule that connects them

Code and data files each carry a version, and every run records which ones it used (for example "code 1.3 with weights 7"). Change one at a time: new code with the old weights, or new weights with the old code. Change both at once and a worse result can't be traced to either.
