#!/usr/bin/env bash
#
# One-command AWS provisioner for the Cloud Image Processor.
#
# It creates all required AWS resources and deploys the application:
#   1. Private S3 bucket (+ CORS + 1-day auto-expiry lifecycle)
#   2. SQS Standard queue (visibility timeout 300s)
#   3. Least-privilege IAM policy + role + instance profile (keyless EC2 access)
#   4. Security group (SSH from your IP only, HTTP 80 public)
#   5. Key pair saved to deploy/imageproc-key.pem
#   6. Ubuntu 24.04 EC2 instance (t3.small)
#   7. Code upload and automated setup via systemd & Nginx
#
# PREREQUISITES:
#   1. AWS CLI installed
#   2. Run `aws configure` beforehand with credentials for region ap-southeast-2
#   3. Run this from inside the project directory: bash deploy/aws_provision.sh
#
# To clean up everything later: bash deploy/aws_teardown.sh
#
set -euo pipefail

# ---- Settings you can change ----------------------------------------
REGION="${AWS_REGION:-$(aws configure get region 2>/dev/null || true)}"
if [[ -z "$REGION" ]]; then
  REGION="ap-southeast-2"
fi
INSTANCE_TYPE="t3.small"         # Light CPU/RAM footprint for Pillow
QUEUE_NAME="imageproc-jobs"
ROLE_NAME="imageproc-ec2-role"   # Also used as instance-profile name
POLICY_NAME="imageproc-policy"
SG_NAME="imageproc-sg"
KEY_NAME="imageproc-key"
VISIBILITY_TIMEOUT="300"         # 300s (5 min), matches worker

# ---------------------------------------------------------------------
ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
APP_DIR="$(basename "$ROOT_DIR")"
STATE_FILE="$ROOT_DIR/deploy/.aws_state"
PEM="$ROOT_DIR/deploy/${KEY_NAME}.pem"

say()  { printf "\n\033[1;34m==> %s\033[0m\n" "$*"; }
ok()   { printf "    \033[32m%s\033[0m\n" "$*"; }

trap 'echo; echo "!! An error occurred. Review the output, run bash deploy/aws_teardown.sh to clean up, and retry."; exit 1' ERR

# ---- 0. Preflight Checks --------------------------------------------
say "Checking AWS CLI and authentication"
if ! command -v aws >/dev/null 2>&1; then
  echo "ERROR: AWS CLI not found on your system."
  echo "Please install it: https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html"
  exit 1
fi

if ! ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text 2>/dev/null)"; then
  echo "ERROR: AWS credentials are not configured or expired."
  echo "Please run 'aws configure' in your terminal and configure your AWS credentials."
  echo "Never write or paste access keys into code or chat."
  exit 1
fi

ok "Authenticated with AWS Account: $ACCOUNT_ID (Region: $REGION)"
export AWS_DEFAULT_REGION="$REGION"

# Globally unique bucket name
BUCKET="imageproc-${ACCOUNT_ID}-$(date +%s | tail -c 5)"

: > "$STATE_FILE"
echo "REGION=$REGION"           >> "$STATE_FILE"
echo "BUCKET=$BUCKET"           >> "$STATE_FILE"
echo "ROLE_NAME=$ROLE_NAME"     >> "$STATE_FILE"
echo "POLICY_NAME=$POLICY_NAME" >> "$STATE_FILE"
echo "SG_NAME=$SG_NAME"         >> "$STATE_FILE"
echo "KEY_NAME=$KEY_NAME"       >> "$STATE_FILE"

# ---- 1. S3 Bucket Provisioning --------------------------------------
say "Creating private S3 bucket: $BUCKET"
if [[ "$REGION" == "us-east-1" ]]; then
  aws s3api create-bucket --bucket "$BUCKET" >/dev/null
else
  aws s3api create-bucket --bucket "$BUCKET" \
    --create-bucket-configuration LocationConstraint="$REGION" >/dev/null
fi

aws s3api put-public-access-block --bucket "$BUCKET" \
  --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true

aws s3api put-bucket-cors --bucket "$BUCKET" --cors-configuration '{
  "CORSRules":[{"AllowedHeaders":["*"],"AllowedMethods":["PUT","GET","HEAD"],
  "AllowedOrigins":["*"],"ExposeHeaders":["ETag"],"MaxAgeSeconds":3000}]}'

aws s3api put-bucket-lifecycle-configuration --bucket "$BUCKET" --lifecycle-configuration '{
  "Rules":[{"ID":"delete-after-1-day","Status":"Enabled","Filter":{"Prefix":""},
  "Expiration":{"Days":1}}]}'
ok "S3 bucket created (Private, CORS enabled, 1-day auto-delete lifecycle)"

# ---- 2. SQS Standard Queue Provisioning -----------------------------
say "Creating SQS standard queue: $QUEUE_NAME"
QUEUE_URL="$(aws sqs create-queue --queue-name "$QUEUE_NAME" \
  --attributes VisibilityTimeout="$VISIBILITY_TIMEOUT" --query QueueUrl --output text)"
QUEUE_ARN="$(aws sqs get-queue-attributes --queue-url "$QUEUE_URL" \
  --attribute-names QueueArn --query Attributes.QueueArn --output text)"
echo "QUEUE_URL=$QUEUE_URL" >> "$STATE_FILE"
ok "SQS Queue ready: $QUEUE_URL"

# ---- 3. IAM Policy & Role (Keyless EC2 Access) -----------------------
say "Creating IAM policy and role for keyless EC2 access"
POLICY_ARN="arn:aws:iam::${ACCOUNT_ID}:policy/${POLICY_NAME}"

aws iam create-policy --policy-name "$POLICY_NAME" --policy-document "{
  \"Version\":\"2012-10-17\",\"Statement\":[
   {\"Effect\":\"Allow\",\"Action\":[\"s3:PutObject\",\"s3:GetObject\",\"s3:DeleteObject\"],\"Resource\":\"arn:aws:s3:::${BUCKET}/*\"},
   {\"Effect\":\"Allow\",\"Action\":[\"s3:ListBucket\"],\"Resource\":\"arn:aws:s3:::${BUCKET}\"},
   {\"Effect\":\"Allow\",\"Action\":[\"sqs:SendMessage\",\"sqs:ReceiveMessage\",\"sqs:DeleteMessage\",\"sqs:GetQueueAttributes\"],\"Resource\":\"${QUEUE_ARN}\"}
  ]}" >/dev/null

aws iam create-role --role-name "$ROLE_NAME" --assume-role-policy-document '{
  "Version":"2012-10-17","Statement":[{"Effect":"Allow",
  "Principal":{"Service":"ec2.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null

aws iam attach-role-policy --role-name "$ROLE_NAME" --policy-arn "$POLICY_ARN"
aws iam create-instance-profile --instance-profile-name "$ROLE_NAME" >/dev/null
aws iam add-role-to-instance-profile --instance-profile-name "$ROLE_NAME" --role-name "$ROLE_NAME"
ok "IAM role & instance profile ready; waiting 15s for propagation"
sleep 15

# ---- 4. Security Group ----------------------------------------------
say "Configuring security group firewall"
VPC_ID="$(aws ec2 describe-vpcs --filters Name=isDefault,Values=true --query 'Vpcs[0].VpcId' --output text)"
SG_ID="$(aws ec2 create-security-group --group-name "$SG_NAME" \
  --description "Image processor web and ssh" --vpc-id "$VPC_ID" --query GroupId --output text)"
echo "SG_ID=$SG_ID" >> "$STATE_FILE"

MY_IP="$(curl -s https://checkip.amazonaws.com || true)"
if [[ -n "$MY_IP" ]]; then
  aws ec2 authorize-security-group-ingress --group-id "$SG_ID" \
    --protocol tcp --port 22 --cidr "${MY_IP}/32" >/dev/null
  ok "SSH (port 22) locked down to your IP: $MY_IP"
else
  aws ec2 authorize-security-group-ingress --group-id "$SG_ID" \
    --protocol tcp --port 22 --cidr 0.0.0.0/0 >/dev/null
  ok "SSH (port 22) allowed from 0.0.0.0/0"
fi

aws ec2 authorize-security-group-ingress --group-id "$SG_ID" \
  --protocol tcp --port 80 --cidr 0.0.0.0/0 >/dev/null
ok "HTTP (port 80) open to public"

# ---- 5. SSH Key Pair ------------------------------------------------
say "Generating SSH key pair"
aws ec2 create-key-pair --key-name "$KEY_NAME" \
  --query KeyMaterial --output text > "$PEM"
chmod 400 "$PEM" 2>/dev/null || true
if command -v icacls.exe >/dev/null 2>&1; then
  icacls.exe "$(cygpath -w "$PEM" 2>/dev/null || echo "$PEM")" /inheritance:r /grant:r "%USERNAME%:(R)" >/dev/null 2>&1 || true
fi
ok "Private key securely saved to deploy/${KEY_NAME}.pem"

# ---- 6. Launch EC2 Instance -----------------------------------------
say "Locating latest official Ubuntu 24.04 LTS AMI"
AMI="$(aws ssm get-parameter \
  --name /aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id \
  --query Parameter.Value --output text 2>/dev/null || true)"
if [[ -z "$AMI" || "$AMI" == "None" ]]; then
  AMI="$(aws ec2 describe-images \
    --owners 099720109477 \
    --filters "Name=name,Values=ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*" "Name=state,Values=available" \
    --query 'reverse(sort_by(Images, &CreationDate))[0].ImageId' --output text 2>/dev/null || true)"
fi
ok "AMI ID: $AMI"

say "Launching EC2 instance ($INSTANCE_TYPE in $REGION)"
INSTANCE_ID="$(aws ec2 run-instances --image-id "$AMI" --instance-type "$INSTANCE_TYPE" \
  --key-name "$KEY_NAME" --security-group-ids "$SG_ID" \
  --iam-instance-profile Name="$ROLE_NAME" \
  --block-device-mappings 'DeviceName=/dev/sda1,Ebs={VolumeSize=20,VolumeType=gp3}' \
  --tag-specifications 'ResourceType=instance,Tags=[{Key=Name,Value=imageproc}]' \
  --query 'Instances[0].InstanceId' --output text)"
echo "INSTANCE_ID=$INSTANCE_ID" >> "$STATE_FILE"

aws ec2 wait instance-status-ok --instance-ids "$INSTANCE_ID"
IP="$(aws ec2 describe-instances --instance-ids "$INSTANCE_ID" \
  --query 'Reservations[0].Instances[0].PublicIpAddress' --output text)"
echo "IP=$IP" >> "$STATE_FILE"
ok "Instance online at public IP: $IP"

# ---- 7. Deploy Application Code -------------------------------------
say "Packaging and transferring code to EC2"
TARBALL="/tmp/${APP_DIR}.tgz"
tar czf "$TARBALL" -C "$(dirname "$ROOT_DIR")" "$APP_DIR" \
  --exclude venv --exclude .env --exclude jobs.db \
  --exclude '__pycache__' --exclude '*.pyc' --exclude 'deploy/.aws_state' --exclude '*.pem'

SSH="ssh -i $PEM -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null"
say "Waiting for SSH service to become available"
until $SSH -o ConnectTimeout=5 "ubuntu@$IP" true 2>/dev/null; do printf "."; sleep 5; done
echo

scp -i "$PEM" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
  "$TARBALL" "ubuntu@$IP:~/app.tgz"

say "Executing remote server setup (Python, venv, Nginx, systemd)"
$SSH "ubuntu@$IP" "tar xzf app.tgz && cd $APP_DIR && bash deploy/setup.sh"

say "Configuring environment variables and launching service"
$SSH "ubuntu@$IP" "cat > ~/$APP_DIR/.env <<EOF
BUCKET_NAME=$BUCKET
AWS_REGION=$REGION
QUEUE_URL=$QUEUE_URL
EOF
sudo systemctl restart imageproc && sudo systemctl restart nginx"

# ---- Summary --------------------------------------------------------
printf "\n\033[1;32m============================================================\033[0m\n"
printf "  DONE. Open your Cloud Image Processor: \033[1mhttp://%s\033[0m\n" "$IP"
printf "  S3 Bucket: %s\n" "$BUCKET"
printf "  SQS Queue: %s\n" "$QUEUE_URL"
printf "  SSH:       ssh -i deploy/%s.pem ubuntu@%s\n" "$KEY_NAME" "$IP"
printf "\n  When finished with your lab, tear down everything to avoid charges:\n"
printf "      bash deploy/aws_teardown.sh\n"
printf "\033[1;32m============================================================\033[0m\n"
