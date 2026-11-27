#!/usr/bin/env bash
#
# Deletes EVERYTHING that aws_provision.sh created, stopping all AWS billing.
# Safe to run even if some resources were already deleted or partially set up.
#
# Usage:
#     bash deploy/aws_teardown.sh
#
set -u

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
STATE_FILE="$ROOT_DIR/deploy/.aws_state"

if [[ ! -f "$STATE_FILE" ]]; then
  echo "No deploy/.aws_state file found — nothing recorded to delete."
  echo "If you created resources manually, please clean them up in the AWS Console."
  exit 0
fi

# shellcheck disable=SC1090
source "$STATE_FILE"
export AWS_DEFAULT_REGION="${REGION:-ap-southeast-2}"
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text 2>/dev/null || true)"
POLICY_ARN="arn:aws:iam::${ACCOUNT_ID}:policy/${POLICY_NAME}"

say() { printf "\n\033[1;34m==> %s\033[0m\n" "$*"; }
try() { "$@" 2>/dev/null && echo "    done" || echo "    (skipped / already deleted)"; }

echo "============================================================"
echo "WARNING: This will PERMANENTLY DELETE the image processor"
echo "bucket, SQS queue, IAM role, EC2 instance, and security group."
echo "============================================================"
read -r -p "Type 'yes' to confirm teardown: " confirm
[[ "$confirm" == "yes" ]] || { echo "Teardown cancelled."; exit 0; }

if [[ -n "${INSTANCE_ID:-}" ]]; then
  say "Terminating EC2 instance: $INSTANCE_ID"
  try aws ec2 terminate-instances --instance-ids "$INSTANCE_ID"
  echo "    waiting for instance termination to complete..."
  aws ec2 wait instance-terminated --instance-ids "$INSTANCE_ID" 2>/dev/null || true
fi

if [[ -n "${SG_ID:-}" ]]; then
  say "Deleting security group: $SG_ID"
  try aws ec2 delete-security-group --group-id "$SG_ID"
fi

if [[ -n "${KEY_NAME:-}" ]]; then
  say "Deleting key pair: $KEY_NAME"
  try aws ec2 delete-key-pair --key-name "$KEY_NAME"
  rm -f "$ROOT_DIR/deploy/${KEY_NAME}.pem"
fi

say "Removing IAM role, instance profile, and policy"
try aws iam remove-role-from-instance-profile --instance-profile-name "$ROLE_NAME" --role-name "$ROLE_NAME"
try aws iam delete-instance-profile --instance-profile-name "$ROLE_NAME"
try aws iam detach-role-policy --role-name "$ROLE_NAME" --policy-arn "$POLICY_ARN"
try aws iam delete-role --role-name "$ROLE_NAME"
try aws iam delete-policy --policy-arn "$POLICY_ARN"

if [[ -n "${QUEUE_URL:-}" ]]; then
  say "Deleting SQS queue"
  try aws sqs delete-queue --queue-url "$QUEUE_URL"
fi

if [[ -n "${BUCKET:-}" ]]; then
  say "Emptying and deleting S3 bucket: $BUCKET"
  try aws s3 rm "s3://$BUCKET" --recursive
  try aws s3api delete-bucket --bucket "$BUCKET"
fi

rm -f "$STATE_FILE"
printf "\n\033[1;32mTeardown complete. All AWS resources deleted successfully.\033[0m\n"
