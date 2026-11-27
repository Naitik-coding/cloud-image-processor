#!/usr/bin/env bash
#
# Redeploy application code to an already running EC2 instance.
# Excludes local venv, database, cache, and secrets.
#
set -e
cd "$(dirname "$0")/.."

if [[ ! -f "deploy/.aws_state" ]]; then
  echo "ERROR: deploy/.aws_state not found. Run aws_provision.sh first."
  exit 1
fi

source deploy/.aws_state
PEM="$PWD/deploy/${KEY_NAME:-imageproc-key}.pem"
OPTS=(-i "$PEM" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null)

rm -rf /tmp/image-processor /tmp/app.tgz && mkdir /tmp/image-processor
rsync -a --exclude venv --exclude .env --exclude jobs.db --exclude __pycache__ \
  --exclude '*.pyc' --exclude .aws_state --exclude '*.pem' ./ /tmp/image-processor/
tar czf /tmp/app.tgz -C /tmp image-processor

echo "Waiting for SSH connection to $IP..."
until ssh -n "${OPTS[@]}" -o ConnectTimeout=5 ubuntu@$IP true 2>/dev/null; do sleep 5; done
scp "${OPTS[@]}" /tmp/app.tgz ubuntu@$IP:~/app.tgz

echo "Updating application on server..."
ssh -n "${OPTS[@]}" ubuntu@$IP "tar xzf app.tgz && cd image-processor && bash deploy/setup.sh"
ssh -n "${OPTS[@]}" ubuntu@$IP "printf 'BUCKET_NAME=%s\nAWS_REGION=%s\nQUEUE_URL=%s\n' '$BUCKET' '$REGION' '$QUEUE_URL' > ~/image-processor/.env && sudo systemctl restart imageproc && sudo systemctl restart nginx"

echo ""
echo "DONE. Updated application is live at: http://$IP"
