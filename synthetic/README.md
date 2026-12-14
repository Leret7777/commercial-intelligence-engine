# Commercial intelligence engine: synthetic data

Made-up data for building and testing the engine before any real data is connected.

The business is a creator who publishes on LinkedIn, Substack and GitHub, and earns from paid subscriptions, consulting, templates and sponsorships. The target is £100,000 for 2027. No hours are set: the engine measures them from what the creator does. In 2026 it earned about £59,000, most of it from two consulting clients.

## Run it

```
python3 generate.py
```

It uses only the Python standard library. The same seed always gives the same data, so test results can be repeated.

## What's in it

`data/` is what the engine is allowed to read.

| File | What it holds |
| --- | --- |
| `accounts.csv` | 1,244 accounts: people, companies, one agent, and the creator's own account (`self`). People link to the company they work for; the agent links to the company it acts for. `crm_stage` is the business's own label, and it is sometimes wrong. `added_via` says whether the account arrived through an interaction, a target list or a relationship. |
| `events.csv` | About 16,400 events: follows, likes, comments, email opens, payments, cancellations, GitHub activity, emails received (with reply times), purchases. |
| `self_activity.csv` | What the creator themselves watched, listened to, liked, read and shared, and on which topic. This is the business reading itself. |
| `relationships.csv` | Who knows whom: the creator's close friends and wider connections, plus ties between other people. This is the route for warm introductions. |
| `posts.csv` | The 114 posts the events refer to, each with a topic. |
| `audience_posts.csv` | About 5,700 posts by the people who comment on the creator's posts: what they post about themselves, and whether the creator reacted. This is the audience's own positioning. It is made from a separate random stream, so adding it changed none of the other files. |
| `record.csv` | 80 outreach actions and what happened, including no replies. |
| `target.json` | The target, the consulting limit, and an open catalogue of 13 revenue routes (subscriptions, sponsorships, brand partnerships, UGC, affiliate, templates, speaking, modelling, collaborations, advising, consulting, freelance projects, building tools), each with a price and the hours it takes, and `offer_hints`: the business's own description of what each offer is for (the subjects it serves and the words people use when they want it). The prices are placeholders: replace them with market data before trusting a result. |

`truth/` holds the answers. The engine must never read it; it is only for checking the engine's output.

| File | What it holds |
| --- | --- |
| `planted_cases.csv` | 20 situations with a known right answer: the expected stage, flag, cause, action and what the account is primed for. |
| `accounts_truth.csv` | Each account's hidden persona, and which accounts are duplicates of which. |

## Messy on purpose

Real exports are untidy, so this data is too:

- Events arrive out of order, and about 8% arrive days late (`ingested_at` after `occurred_at`).
- About 60 events have no time.
- Payment amounts come in mixed formats ("8.00", "£8.00", "8") with mixed currency labels, and a few are blank.
- Eleven people appear twice under different emails or name formatting.
- Some companies have no industry, size or funding stage.
- Some CRM labels are out of date: people marked "customer" who have cancelled.
- Some outreach outcomes were never filled in.

## The planted cases

| Case | Situation | The engine should say |
| --- | --- | --- |
| C01 | Paying subscriber whose opens and comments fade from May | Slow slide |
| C02 | Consulting client sends a termination notice after a healthy year | Sudden break |
| C03 | Cancels the paid subscription three times but engages every week | Pause, not exit |
| C04 | Engagement fades, negative comment, cancels, then silence | Real exit |
| C05 | Employee at a funded, hiring deep tech company asks how to set it up | Consulting opportunity |
| C06 | Likes and comments on almost everything, no company, never buys | Admirer |
| C07 | A company's agent keeps reading the repos | Agent research for that company |
| C08 | Pays for sponsorships, but nobody there engages | Evidence conflicts |
| C09 | The same person as two accounts | Duplicate, merge |
| C10 | CRM says customer, but they cancelled in May | Stale label |
| C11 | Comments often, always negatively | Hater, still attention |
| C12 | Four employees engage, nothing known about the company | Not enough known |
| C13 | 50 people at deep tech companies engage with one topic | Topic pattern |
| C14 | Healthy consulting client | Nothing (control case) |
| C15 | 20 funded, hiring deep tech companies added from a target list, with no interaction at all | Not yet reached: bring them into the audience |
| C16 | A close friend works at one of those 20 companies | Warm introduction route |
| C17 | 50 deep tech people engage with deep tech commercialisation, while the creator spends under 10% of their own attention on it | Alignment gap between the business and its audience |
| C18 | From August, commenters post more and more about revenue operations; the creator never posts about it or reacts | Positioning the business can't serve yet: what to build next |
| C19 | The audience reacts to the creator's privacy posts, but none of them post about privacy themselves | Reaction without positioning: keep it as content, don't build an offer on it |
| C20 | Eight commenters at deep tech companies post every week; the creator never reacts to them | One-way relationship: engage back |

The engine passes when it finds every case, names the cause, and leaves C14 alone.

## Primed for

Each planted case also says what the account is ready for: acquire, upsell, cross-sell, renew, warm introduction, at risk or not now. The engine has to work this out from behaviour alone.

## Stages

Not yet reached, audience, prospect, customer, former customer. Selling starts at audience, so accounts that fit but have never seen the business are part of the basket too.

## What it can't prove

Synthetic data shows the engine runs correctly and finds patterns that were planted. Only real data shows whether its recommendations make money.
