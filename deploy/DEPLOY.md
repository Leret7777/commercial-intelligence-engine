# Running the engine on Google Cloud

There are two ways to run it. They share the same private data bucket, so you can use either or both.

| | Live service | Weekly email job |
| --- | --- | --- |
| What it is | An MCP server agents call whenever they need it | A job that runs every Monday and emails you |
| Who it's for | Agents: yours, clients', or a tool catalogue | You |
| Script | `bash deploy/deploy_service.sh` | `bash deploy/deploy.sh` |

## The live service

1. Open Cloud Shell at shell.cloud.google.com and pick your project: `gcloud config set project YOUR_PROJECT_ID`
2. Get the code: `git clone https://github.com/Leret7777/commercial-intelligence-engine && cd commercial-intelligence-engine`
3. Run: `bash deploy/deploy_service.sh`

When it finishes, it prints the address agents use (ending in `/mcp`) and the access key. The service keeps its learning record in the bucket's `learning/` folder and counts calls in `usage/`. Agents send the key as `Authorization: Bearer <key>`. Keep the key private; to replace it, run `NEW_KEY=1 bash deploy/deploy_service.sh`.

The service is open to the internet so agents can reach it; the key is what keeps it private. It only runs while it is being called, so it costs nothing while idle. If your Google Cloud organisation blocks public services, the deploy step will say so; a personal project usually doesn't.

## The weekly email job

The job runs on a schedule. Every Monday at 07:00 it reads the data in the storage bucket, runs the whole engine, saves the full result and the learning record, and emails you the message. Every day at 08:00 the same job checks for sudden breaks only, and emails you at once if there is a new one. Nothing runs between those times.

With a brain plugged in (`MODEL=gemini MODEL_NAME=gemini-2.5-flash bash deploy/deploy.sh`, after storing the model's key with the service script), the Monday message lists the actions it decided. Without one, it lists the findings.

## What you need

- A Google Cloud project with billing turned on.
- A Gmail address to send from, with 2-Step Verification turned on, and an **app password** for it (a separate 16-character password Google generates for one app). Never use your normal password.

## Steps

1. Open Cloud Shell at shell.cloud.google.com. It is already signed in to your Google account.
2. Pick your project: `gcloud config set project YOUR_PROJECT_ID`
3. Get the code: `git clone https://github.com/Leret7777/commercial-intelligence-engine && cd commercial-intelligence-engine`
4. Run: `bash deploy/deploy.sh`
5. Answer three questions: where to send results, which Gmail to send from, and its app password.

The first run takes a few minutes while Google builds the job. When it finishes, the first message should be in your inbox.

## What it creates

| Part | What it is for |
| --- | --- |
| Storage bucket `PROJECT-ci-engine` | `data/` holds the input files; `runs/` keeps every run's full result, the history later versions learn from |
| Cloud Run job `ci-engine` | Runs the engine, then stops |
| Cloud Scheduler job `ci-engine-weekly` | Starts it every Monday at 07:00 London time |
| Secret `ci-smtp-password` | Holds the email password, so it never sits in the code |
| Service account `ci-engine-runner` | The identity the job runs as, with access to only the bucket and the secret |

At this size (one short run a week) the cost is small, but check your billing page after the first week.

## Using your own data

1. Write a mapping file for your source in `sources/`, like `sources/synthetic_csv.json`.
2. Upload your files to `gs://PROJECT-ci-engine/data/` (or a new folder).
3. In `deploy/deploy.sh`, change `CI_SOURCE` to your mapping file, remove `CI_AS_OF` so the engine judges from today, and run the script again.

## Adding a model

To let a model explain why customers are at risk, run the service script with the model's name:

```
MODEL=gemini MODEL_NAME=gemini-2.5-flash bash deploy/deploy_service.sh
```

The first time, it asks you to paste the model's key. Your typing doesn't show, and the key goes straight into Secret Manager as `ci-model-key`, never into code or your shell history. To replace it later, add `NEW_MODEL_KEY=1`. `MODEL` can be `anthropic`, `gemini` or `openai` (with `MODEL_URL` for a model you host yourself).

Running the script again without `MODEL` turns the model off, so include it every time you redeploy.

## Stopping it

- Pause the weekly runs: `gcloud scheduler jobs pause ci-engine-weekly --location europe-west2`
- Remove everything: delete the scheduler job, the Cloud Run job, the secret and the bucket from the Cloud console.
