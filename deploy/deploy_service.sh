#!/usr/bin/env bash
# Put the engine on Google Cloud as a live service (an MCP server) that agents can call.
# Run it in Cloud Shell (shell.cloud.google.com) from the repo folder:  bash deploy/deploy_service.sh
# Safe to run again: it updates what already exists. It shares the bucket and the service account
# with the weekly email job (deploy/deploy.sh), so the two can run side by side on the same data.
set -euo pipefail

PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-europe-west2}"          # London
SERVICE="${SERVICE:-ci-engine-service}"
BUCKET="${BUCKET:-${PROJECT_ID}-ci-engine}"
SA_NAME="ci-engine-runner"
SA="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
KEY_SECRET="ci-api-key"

if [[ -z "${PROJECT_ID}" ]]; then
  echo "No project set. Run: gcloud config set project YOUR_PROJECT_ID"; exit 1
fi
echo "Project: ${PROJECT_ID}   Region: ${REGION}   Bucket: gs://${BUCKET}"

echo "1/6 Turning on the services it uses"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  secretmanager.googleapis.com storage.googleapis.com --project "${PROJECT_ID}"

echo "2/6 Creating the data bucket (if it isn't there yet)"
if ! gcloud storage buckets describe "gs://${BUCKET}" >/dev/null 2>&1; then
  gcloud storage buckets create "gs://${BUCKET}" --location "${REGION}" --project "${PROJECT_ID}"
  echo "    Uploading the synthetic data (replace it with your own later)"
  gcloud storage cp synthetic/data/* "gs://${BUCKET}/data/"
fi

echo "3/6 Creating the account the service runs as (if it isn't there yet)"
gcloud iam service-accounts describe "${SA}" --project "${PROJECT_ID}" >/dev/null 2>&1 || \
  gcloud iam service-accounts create "${SA_NAME}" --display-name "Commercial intelligence engine" --project "${PROJECT_ID}"
gcloud storage buckets add-iam-policy-binding "gs://${BUCKET}" \
  --member "serviceAccount:${SA}" --role roles/storage.objectAdmin >/dev/null

echo "4/6 Making the access key (kept in Secret Manager, never in the code)"
if ! gcloud secrets describe "${KEY_SECRET}" --project "${PROJECT_ID}" >/dev/null 2>&1; then
  python3 -c "import secrets; print(secrets.token_urlsafe(32), end='')" | \
    gcloud secrets create "${KEY_SECRET}" --data-file=- --project "${PROJECT_ID}"
elif [[ "${NEW_KEY:-0}" == "1" ]]; then
  python3 -c "import secrets; print(secrets.token_urlsafe(32), end='')" | \
    gcloud secrets versions add "${KEY_SECRET}" --data-file=- --project "${PROJECT_ID}"
  echo "    Made a new key; the old one stops working once the service restarts."
fi
gcloud secrets add-iam-policy-binding "${KEY_SECRET}" --member "serviceAccount:${SA}" \
  --role roles/secretmanager.secretAccessor --project "${PROJECT_ID}" >/dev/null

echo "5/6 Building and deploying the service (a few minutes the first time)"
# Open to the internet so agents can reach it; the access key is what keeps it private.
gcloud run deploy "${SERVICE}" --source . --region "${REGION}" --project "${PROJECT_ID}" \
  --service-account "${SA}" --allow-unauthenticated \
  --command python --args="-m,ci_engine.server" \
  --min-instances 0 --max-instances 2 --memory 512Mi \
  --add-volume name=data,type=cloud-storage,bucket="${BUCKET}" \
  --add-volume-mount volume=data,mount-path=/data \
  --set-env-vars "CI_DATA=/data/data,CI_SOURCE=/app/sources/synthetic_csv.json,CI_AS_OF=2026-12-08" \
  --set-secrets "CI_API_KEY=${KEY_SECRET}:latest"

echo "6/6 Checking it answers"
URL="$(gcloud run services describe "${SERVICE}" --region "${REGION}" --project "${PROJECT_ID}" --format 'value(status.url)')"
curl -fsS "${URL}/health" && echo

KEY="$(gcloud secrets versions access latest --secret "${KEY_SECRET}" --project "${PROJECT_ID}")"
echo
echo "Done. The engine is live."
echo "  Address for agents:  ${URL}/mcp"
echo "  Access key:          ${KEY}"
echo "Agents send the key as:  Authorization: Bearer <access key>"
echo "Keep the key private. To replace it: NEW_KEY=1 bash deploy/deploy_service.sh"
