#!/usr/bin/env bash
# Build the dashboard and deploy it to AWS Amplify Hosting ("deploy without Git").
# Usage (macOS / Linux / Codespaces):  ./dashboard/deploy.sh [app-name] [branch] [region]
set -euo pipefail

APP_NAME="${1:-agent-time-machine-dashboard}"
BRANCH="${2:-main}"
REGION="${3:-us-east-1}"
cd "$(dirname "$0")"

echo "Building..."
npm run build

rm -f dist.zip
(cd dist && zip -qr ../dist.zip .)

APP_ID=$(aws amplify list-apps --region "$REGION" --query "apps[?name=='$APP_NAME'].appId | [0]" --output text)
if [ -z "$APP_ID" ] || [ "$APP_ID" = "None" ]; then
  echo "Creating Amplify app $APP_NAME..."
  APP_ID=$(aws amplify create-app --name "$APP_NAME" --region "$REGION" --query "app.appId" --output text)
  aws amplify create-branch --app-id "$APP_ID" --branch-name "$BRANCH" --region "$REGION" > /dev/null
fi

read -r JOB_ID UPLOAD_URL < <(aws amplify create-deployment --app-id "$APP_ID" --branch-name "$BRANCH" --region "$REGION" \
  --query "[jobId, zipUploadUrl]" --output text)
curl -sS --fail -X PUT -H "Content-Type: application/zip" --data-binary @dist.zip "$UPLOAD_URL" > /dev/null
aws amplify start-deployment --app-id "$APP_ID" --branch-name "$BRANCH" --job-id "$JOB_ID" --region "$REGION" > /dev/null
rm -f dist.zip

echo
echo "Deployed. Live in about a minute at:  https://$BRANCH.$APP_ID.amplifyapp.com"
