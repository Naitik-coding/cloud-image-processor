#!/usr/bin/env bash
#
# Diagnostic script: checks S3 CORS, server configuration, service status, and upload preflight.
#
set -e
cd "$(dirname "$0")/.."

if [[ ! -f "deploy/.aws_state" ]]; then
  echo "ERROR: deploy/.aws_state not found. Run aws_provision.sh first."
  exit 1
fi

source deploy/.aws_state
KEY_FILE="deploy/${KEY_NAME:-imageproc-key}.pem"

echo "============================================================"
echo " Diagnostic Check: Cloud Image Processor"
echo " Bucket: $BUCKET ($REGION) | Server: $IP"
echo "============================================================"

echo ""
echo "== 1. S3 Bucket CORS Configuration =="
aws s3api get-bucket-cors --bucket "$BUCKET" --region "$REGION" 2>&1 | head -25

echo ""
echo "== 2. Remote Server Config (.env) & App Journal Logs =="
ssh -n -i "$KEY_FILE" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null ubuntu@$IP \
  "cat ~/image-processor/.env; echo '--- systemd journal: ---'; sudo journalctl -u imageproc -n 15 --no-pager" 2>&1

echo ""
echo "== 3. S3 Pre-signed Upload Preflight (OPTIONS) Verification =="
URL=$(curl -s -X POST "http://$IP/api/upload-url" -H 'Content-Type: application/json' \
  -d '{"filename":"test.png","content_type":"image/png","size":1000}' | python3 -c 'import sys,json; print(json.load(sys.stdin).get("upload_url",""))')

if [[ -n "$URL" ]]; then
  echo "Upload URL generated: ${URL%%\?*}"
  curl -s -i -X OPTIONS "$URL" \
    -H "Origin: http://$IP" \
    -H "Access-Control-Request-Method: PUT" \
    -H "Access-Control-Request-Headers: content-type" | head -15
else
  echo "Failed to generate pre-signed upload URL."
fi
