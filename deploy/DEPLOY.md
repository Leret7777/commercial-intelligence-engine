# Running the engine on Google Cloud

The engine runs as a scheduled job: every Monday at 07:00 it reads the data in a storage bucket, runs the reality check, saves the full result and emails you the message. Nothing runs between those times.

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

## Stopping it

- Pause the weekly runs: `gcloud scheduler jobs pause ci-engine-weekly --location europe-west2`
- Remove everything: delete the scheduler job, the Cloud Run job, the secret and the bucket from the Cloud console.
