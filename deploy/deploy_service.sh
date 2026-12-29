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
MODEL_SECRET="ci-model-key"
PUBLIC_SECRET="ci-public-key"   # opens only the /v1 and /v2 endpoints, for o11, never your data
SELLER_ID="${SELLER_ID:-commercial-intelligence-engine}"   # the seller ID on o11, for engine accounts
ACCOUNT_PRICE_USD="${ACCOUNT_PRICE_USD:-19.00}"            # monthly price of an engine account
O11_WEBSITE_CHECK="${O11_WEBSITE_CHECK:-/.well-known/o11-seller.txt|o11-seller-3faacd3c-62c3-4f71-8df9-a0dc49e5a049}"   # o11 reads this to verify the website
# Optional: let a model explain why customers are at risk (see ci_engine/reader.py), e.g.
#   MODEL=gemini MODEL_NAME=gemini-2.5-flash bash deploy/deploy_service.sh
# Leave MODEL out to use the word list. Running without MODEL turns a model off again.
MODEL="${MODEL:-}"
MODEL_NAME="${MODEL_NAME:-}"
MODEL_URL="${MODEL_URL:-}"

if [[ -z "${PROJECT_ID}" ]]; then
  echo "No project set. Run: gcloud config set project YOUR_PROJECT_ID"; exit 1
fi
echo "Project: ${PROJECT_ID}   Region: ${REGION}   Bucket: gs://${BUCKET}"

echo "1/6 Turning on the services it uses"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  secretmanager.googleapis.com storage.googleapis.com firestore.googleapis.com --project "${PROJECT_ID}"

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
# A second key for marketplaces such as o11: it opens only the /v1 endpoints, where each call brings its
# own data, never the MCP tools that read your data.
if ! gcloud secrets describe "${PUBLIC_SECRET}" --project "${PROJECT_ID}" >/dev/null 2>&1; then
  python3 -c "import secrets; print(secrets.token_urlsafe(32), end='')" | \
    gcloud secrets create "${PUBLIC_SECRET}" --data-file=- --project "${PROJECT_ID}"
fi
gcloud secrets add-iam-policy-binding "${PUBLIC_SECRET}" --member "serviceAccount:${SA}" \
  --role roles/secretmanager.secretAccessor --project "${PROJECT_ID}" >/dev/null

# Which data the service reads. Default: the synthetic sample. For your own data, put your exports,
# mappings, sources file and target in the bucket and name the sources file, e.g.
#   SOURCES=sources.json bash deploy/deploy_service.sh
# (the path is inside the bucket; the service then judges from today's date)
if [[ -n "${SOURCES:-}" ]]; then
  ENV_VARS="CI_DATA=/data,CI_SOURCE=/data/${SOURCES},CI_LEARN=/data/learning,CI_USAGE=/data/usage/usage.jsonl"
else
  ENV_VARS="CI_DATA=/data/data,CI_SOURCE=/app/sources/synthetic_csv.json,CI_AS_OF=2026-12-08,CI_LEARN=/data/learning,CI_USAGE=/data/usage/usage.jsonl"
fi
SECRETS="CI_API_KEY=${KEY_SECRET}:latest,CI_API_PUBLIC_KEY=${PUBLIC_SECRET}:latest"
if [[ -n "${MODEL}" ]]; then
  if [[ -z "${MODEL_NAME}" ]]; then echo "MODEL is set, so MODEL_NAME is needed too"; exit 1; fi
  echo "    Model: ${MODEL} ${MODEL_NAME}"
  ENV_VARS="${ENV_VARS},CI_MODEL=${MODEL},CI_MODEL_NAME=${MODEL_NAME}"
  [[ -n "${MODEL_URL}" ]] && ENV_VARS="${ENV_VARS},CI_MODEL_URL=${MODEL_URL}"
  if [[ "${MODEL}" != "openai" || -z "${MODEL_URL}" ]]; then
    if ! gcloud secrets describe "${MODEL_SECRET}" --project "${PROJECT_ID}" >/dev/null 2>&1 || [[ "${NEW_MODEL_KEY:-0}" == "1" ]]; then
      read -r -s -p "    Paste the ${MODEL} key (it won't show as you paste), then press Enter: " MODEL_KEY; echo
      if gcloud secrets describe "${MODEL_SECRET}" --project "${PROJECT_ID}" >/dev/null 2>&1; then
        printf '%s' "${MODEL_KEY}" | gcloud secrets versions add "${MODEL_SECRET}" --data-file=- --project "${PROJECT_ID}"
      else
        printf '%s' "${MODEL_KEY}" | gcloud secrets create "${MODEL_SECRET}" --data-file=- --project "${PROJECT_ID}"
      fi
      unset MODEL_KEY
    fi
    gcloud secrets add-iam-policy-binding "${MODEL_SECRET}" --member "serviceAccount:${SA}" \
      --role roles/secretmanager.secretAccessor --project "${PROJECT_ID}" >/dev/null
    SECRETS="${SECRETS},CI_MODEL_KEY=${MODEL_SECRET}:latest"
  fi
fi

# Engine accounts on o11 keep their purchase records in Firestore: the container's own disk is wiped on
# restart, and o11 can refund a buyer whose purchase can't be found. Free at this size.
if ! gcloud firestore databases describe --database="(default)" --project "${PROJECT_ID}" >/dev/null 2>&1; then
  echo "    Creating the Firestore database for engine accounts"
  gcloud firestore databases create --database="(default)" --location="${REGION}" --type=firestore-native --project "${PROJECT_ID}"
fi
gcloud projects add-iam-policy-binding "${PROJECT_ID}" --member "serviceAccount:${SA}" --role roles/datastore.user \
  --condition=None >/dev/null
URL_NOW="$(gcloud run services describe "${SERVICE}" --region "${REGION}" --project "${PROJECT_ID}" --format 'value(status.url)' 2>/dev/null || true)"
if [[ -n "${URL_NOW}" ]]; then
  ENV_VARS="${ENV_VARS},SELLER_ID=${SELLER_ID},SELLER_URL=${URL_NOW}/o11,O11_STORE=firestore,BUYERS_DIR=/data/buyers,ACCOUNT_PRICE_USD=${ACCOUNT_PRICE_USD}"
else
  echo "    First deploy: run this script once more afterwards to switch on engine accounts (it needs the address)."
fi
if [[ -n "${O11_WEBSITE_CHECK}" ]]; then ENV_VARS="${ENV_VARS},O11_WEBSITE_CHECK=${O11_WEBSITE_CHECK}"; fi

echo "5/6 Building and deploying the service (a few minutes the first time)"
# Open to the internet so agents can reach it; the access key is what keeps it private.
gcloud run deploy "${SERVICE}" --source . --region "${REGION}" --project "${PROJECT_ID}" \
  --service-account "${SA}" --allow-unauthenticated \
  --command python --args="-m,ci_engine.server" \
  --min-instances 0 --max-instances 2 --memory 512Mi \
  --add-volume name=data,type=cloud-storage,bucket="${BUCKET}" \
  --add-volume-mount volume=data,mount-path=/data \
  --set-env-vars "${ENV_VARS}" \
  --set-secrets "${SECRETS}"

echo "6/6 Checking it answers"
URL="$(gcloud run services describe "${SERVICE}" --region "${REGION}" --project "${PROJECT_ID}" --format 'value(status.url)')"
curl -fsS "${URL}/health" && echo

echo
echo "Done. The engine is live."
echo "  Address for agents:  ${URL}/mcp"
echo "  Access key:          not shown. To read it when you need it:"
echo "                       gcloud secrets versions access latest --secret ${KEY_SECRET}"
echo "Agents send the key as:  Authorization: Bearer <access key>"
echo "Key for o11 (opens only /v1 and /v2, never your data): gcloud secrets versions access latest --secret ${PUBLIC_SECRET}"
echo "o11 checkout address for engine accounts: ${URL}/o11   (seller ID ${SELLER_ID}, \$${ACCOUNT_PRICE_USD} a month)"
echo "Keep the key private. To replace it: NEW_KEY=1 bash deploy/deploy_service.sh"
if [[ -n "${MODEL}" ]]; then echo "Brain: ${MODEL} ${MODEL_NAME}"; else echo "Brain: none. Add MODEL=... MODEL_NAME=... to plug one in; running without them turns it off."; fi
