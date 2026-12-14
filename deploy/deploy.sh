#!/usr/bin/env bash
# Put the engine on Google Cloud: a weekly job that reads data from a bucket and emails the result.
# Run it in Cloud Shell (shell.cloud.google.com) from the repo folder:  bash deploy/deploy.sh
# Safe to run again: it updates what already exists.
set -euo pipefail

PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-europe-west2}"          # London
JOB="${JOB:-ci-engine}"
BUCKET="${BUCKET:-${PROJECT_ID}-ci-engine}"
SA_NAME="ci-engine-runner"
SA="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
SCHEDULE="${SCHEDULE:-0 7 * * 1}"          # Mondays 07:00
SECRET="ci-smtp-password"

if [[ -z "${PROJECT_ID}" ]]; then
  echo "No project set. Run: gcloud config set project YOUR_PROJECT_ID"; exit 1
fi
echo "Project: ${PROJECT_ID}   Region: ${REGION}   Bucket: gs://${BUCKET}"

read -rp "Send results to which email address? " EMAIL_TO
read -rp "Send from which Gmail address? " SMTP_USER
read -rsp "Gmail app password for ${SMTP_USER} (not your normal password): " SMTP_PASSWORD; echo

echo "1/7 Turning on the services the engine uses"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  cloudscheduler.googleapis.com secretmanager.googleapis.com storage.googleapis.com --project "${PROJECT_ID}"

echo "2/7 Creating the data bucket"
gcloud storage buckets describe "gs://${BUCKET}" >/dev/null 2>&1 || \
  gcloud storage buckets create "gs://${BUCKET}" --location "${REGION}" --project "${PROJECT_ID}"

echo "3/7 Uploading the synthetic data (replace it with your own later)"
gcloud storage cp synthetic/data/* "gs://${BUCKET}/data/"

echo "4/7 Creating the account the job runs as"
gcloud iam service-accounts describe "${SA}" --project "${PROJECT_ID}" >/dev/null 2>&1 || \
  gcloud iam service-accounts create "${SA_NAME}" --display-name "Commercial intelligence engine" --project "${PROJECT_ID}"
gcloud storage buckets add-iam-policy-binding "gs://${BUCKET}" \
  --member "serviceAccount:${SA}" --role roles/storage.objectAdmin >/dev/null
gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member "serviceAccount:${SA}" --role roles/run.invoker --condition None >/dev/null

echo "5/7 Storing the email password in Secret Manager"
if gcloud secrets describe "${SECRET}" --project "${PROJECT_ID}" >/dev/null 2>&1; then
  printf '%s' "${SMTP_PASSWORD}" | gcloud secrets versions add "${SECRET}" --data-file=- --project "${PROJECT_ID}"
else
  printf '%s' "${SMTP_PASSWORD}" | gcloud secrets create "${SECRET}" --data-file=- --project "${PROJECT_ID}"
fi
gcloud secrets add-iam-policy-binding "${SECRET}" --member "serviceAccount:${SA}" \
  --role roles/secretmanager.secretAccessor --project "${PROJECT_ID}" >/dev/null

ENV_VARS="CI_DATA=/data/data,CI_SOURCE=/app/sources/synthetic_csv.json,CI_OUT=/data/runs,CI_LEARN=/data/learning,CI_SEND=email,CI_AS_OF=2026-12-08,CI_SMTP_HOST=smtp.gmail.com,CI_SMTP_PORT=587,CI_SMTP_USER=${SMTP_USER},CI_EMAIL_TO=${EMAIL_TO}"
SECRETS="CI_SMTP_PASSWORD=${SECRET}:latest"
# Optional: the brain. MODEL=gemini MODEL_NAME=gemini-2.5-flash bash deploy/deploy.sh
# The key is the one deploy_service.sh stored (ci-model-key); run that first with the same MODEL.
if [[ -n "${MODEL:-}" ]]; then
  ENV_VARS="${ENV_VARS},CI_MODEL=${MODEL},CI_MODEL_NAME=${MODEL_NAME:?set MODEL_NAME too}"
  [[ -n "${MODEL_URL:-}" ]] && ENV_VARS="${ENV_VARS},CI_MODEL_URL=${MODEL_URL}"
  if gcloud secrets describe ci-model-key --project "${PROJECT_ID}" >/dev/null 2>&1; then
    gcloud secrets add-iam-policy-binding ci-model-key --member "serviceAccount:${SA}" \
      --role roles/secretmanager.secretAccessor --project "${PROJECT_ID}" >/dev/null
    SECRETS="${SECRETS},CI_MODEL_KEY=ci-model-key:latest"
  fi
fi

echo "6/7 Building and deploying the job (this takes a few minutes the first time)"
gcloud run jobs deploy "${JOB}" --source . --region "${REGION}" --project "${PROJECT_ID}" \
  --service-account "${SA}" --max-retries 0 --task-timeout 10m \
  --add-volume name=data,type=cloud-storage,bucket="${BUCKET}" \
  --add-volume-mount volume=data,mount-path=/data \
  --set-env-vars "${ENV_VARS}" \
  --set-secrets "${SECRETS}"

echo "7/7 Scheduling it weekly (and daily for alerts) and running it once now"
URI="https://run.googleapis.com/v2/projects/${PROJECT_ID}/locations/${REGION}/jobs/${JOB}:run"
if gcloud scheduler jobs describe "${JOB}-weekly" --location "${REGION}" --project "${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud scheduler jobs update http "${JOB}-weekly" --location "${REGION}" --project "${PROJECT_ID}" \
    --schedule "${SCHEDULE}" --time-zone "Europe/London" --uri "${URI}" --http-method POST \
    --oauth-service-account-email "${SA}"
else
  gcloud scheduler jobs create http "${JOB}-weekly" --location "${REGION}" --project "${PROJECT_ID}" \
    --schedule "${SCHEDULE}" --time-zone "Europe/London" --uri "${URI}" --http-method POST \
    --oauth-service-account-email "${SA}"
fi
# The same job, daily, in alerts mode: only new sudden breaks, sent at once.
# Running a job with a changed setting needs this role on the job.
gcloud run jobs add-iam-policy-binding "${JOB}" --region "${REGION}" --project "${PROJECT_ID}" \
  --member "serviceAccount:${SA}" --role roles/run.jobsExecutorWithOverrides >/dev/null
ALERTS_BODY='{"overrides":{"containerOverrides":[{"env":[{"name":"CI_MODE","value":"alerts"}]}]}}'
if gcloud scheduler jobs describe "${JOB}-alerts" --location "${REGION}" --project "${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud scheduler jobs update http "${JOB}-alerts" --location "${REGION}" --project "${PROJECT_ID}" \
    --schedule "${ALERT_SCHEDULE:-0 8 * * *}" --time-zone "Europe/London" --uri "${URI}" --http-method POST \
    --message-body "${ALERTS_BODY}" --oauth-service-account-email "${SA}"
else
  gcloud scheduler jobs create http "${JOB}-alerts" --location "${REGION}" --project "${PROJECT_ID}" \
    --schedule "${ALERT_SCHEDULE:-0 8 * * *}" --time-zone "Europe/London" --uri "${URI}" --http-method POST \
    --message-body "${ALERTS_BODY}" --oauth-service-account-email "${SA}"
fi
gcloud run jobs execute "${JOB}" --region "${REGION}" --project "${PROJECT_ID}" --wait

echo
echo "Done. Check ${EMAIL_TO} for the first message."
echo "Every run's full result is kept in gs://${BUCKET}/runs/ and the learning record in gs://${BUCKET}/learning/"
echo "Sudden breaks are checked daily at 08:00 and emailed at once; the full message comes on Mondays."
