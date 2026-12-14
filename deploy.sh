#!/usr/bin/env bash
# Deploys to Google Cloud Run (serverless containers).
#   usage: PROJECT_ID=my-gcp-project ./deploy.sh
set -euo pipefail

PROJECT_ID="${PROJECT_ID:?set PROJECT_ID}"
REGION="${REGION:-asia-south1}"           # Mumbai
IMAGE="$REGION-docker.pkg.dev/$PROJECT_ID/jobhunt/app:latest"
SCHEDULER_SA="jobhunt-scheduler@$PROJECT_ID.iam.gserviceaccount.com"

gcloud config set project "$PROJECT_ID"

echo "== 1. Enable APIs"
gcloud services enable run.googleapis.com cloudscheduler.googleapis.com artifactregistry.googleapis.com \
  cloudbuild.googleapis.com secretmanager.googleapis.com

echo "== 2. Store .env values as secrets"
RUNTIME_SA="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')-compute@developer.gserviceaccount.com"
SECRET_ARGS=""
while IFS='=' read -r key value; do
  [[ -z "$key" || "$key" == \#* || -z "$value" ]] && continue
  name="jobhunt-$(echo "$key" | tr '[:upper:]_' '[:lower:]-')"
  gcloud secrets describe "$name" >/dev/null 2>&1 || gcloud secrets create "$name" --replication-policy=automatic
  printf '%s' "$value" | gcloud secrets versions add "$name" --data-file=-
  gcloud secrets add-iam-policy-binding "$name" --member="serviceAccount:$RUNTIME_SA" \
    --role=roles/secretmanager.secretAccessor >/dev/null
  SECRET_ARGS+="$key=$name:latest,"
done < .env
SECRET_ARGS="${SECRET_ARGS%,}"

echo "== 3. Build image with Cloud Build"
gcloud artifacts repositories describe jobhunt --location "$REGION" >/dev/null 2>&1 || \
  gcloud artifacts repositories create jobhunt --repository-format=docker --location "$REGION"
gcloud builds submit --tag "$IMAGE" .

echo "== 4. Deploy the review UI (service, scales to zero)"
gcloud run deploy jobhunt-review --image "$IMAGE" --region "$REGION" --allow-unauthenticated \
  --set-secrets "$SECRET_ARGS" --max-instances 1 --memory 512Mi
REVIEW_URL="$(gcloud run services describe jobhunt-review --region "$REGION" --format='value(status.url)')"
gcloud run services update jobhunt-review --region "$REGION" --update-env-vars "REVIEW_URL=$REVIEW_URL"

echo "== 5. Deploy the daily pipeline (job)"
gcloud run jobs deploy jobhunt-daily --image "$IMAGE" --region "$REGION" \
  --command python --args=-m,app.pipeline \
  --set-secrets "$SECRET_ARGS" --set-env-vars "REVIEW_URL=$REVIEW_URL" \
  --max-retries 1 --task-timeout 30m --memory 2Gi --cpu 1

echo "== 6. Schedule: 7:00 AM IST every day"
gcloud iam service-accounts describe "$SCHEDULER_SA" >/dev/null 2>&1 || \
  gcloud iam service-accounts create jobhunt-scheduler
gcloud run jobs add-iam-policy-binding jobhunt-daily --region "$REGION" \
  --member "serviceAccount:$SCHEDULER_SA" --role roles/run.invoker >/dev/null
JOB_URI="https://run.googleapis.com/v2/projects/$PROJECT_ID/locations/$REGION/jobs/jobhunt-daily:run"
gcloud scheduler jobs delete jobhunt-7am --location "$REGION" --quiet 2>/dev/null || true
gcloud scheduler jobs create http jobhunt-7am --location "$REGION" \
  --schedule "0 7 * * *" --time-zone "Asia/Kolkata" \
  --uri "$JOB_URI" --http-method POST --oauth-service-account-email "$SCHEDULER_SA"

echo "== 7. Extra check of your target companies every 6 hours (no LLM spend on old listings)"
gcloud run jobs deploy jobhunt-companies --image "$IMAGE" --region "$REGION" \
  --command python --args=-m,app.pipeline,--companies-only \
  --set-secrets "$SECRET_ARGS" --set-env-vars "REVIEW_URL=$REVIEW_URL" \
  --max-retries 1 --task-timeout 15m --memory 2Gi --cpu 1
gcloud run jobs add-iam-policy-binding jobhunt-companies --region "$REGION" \
  --member "serviceAccount:$SCHEDULER_SA" --role roles/run.invoker >/dev/null
gcloud scheduler jobs delete jobhunt-companies-6h --location "$REGION" --quiet 2>/dev/null || true
gcloud scheduler jobs create http jobhunt-companies-6h --location "$REGION" \
  --schedule "0 */6 * * *" --time-zone "Asia/Kolkata" \
  --uri "https://run.googleapis.com/v2/projects/$PROJECT_ID/locations/$REGION/jobs/jobhunt-companies:run" \
  --http-method POST --oauth-service-account-email "$SCHEDULER_SA"

echo
echo "Done. Review UI: $REVIEW_URL"
echo "Test the daily run now:  gcloud run jobs execute jobhunt-daily --region $REGION --wait"
