# Deployment Guide (AWS Console Walkthrough)

This guide walks you step-by-step through deploying the **Cloud Image Processor** using the AWS Management Console. Every step is detailed for a cloud computing lab demonstration.

> **Region:** Use **Asia Pacific (Sydney) `ap-southeast-2`** consistently for all resources. Check the region selector in the top-right corner of the AWS Console.

---

## Step 1 — Account Setup, MFA, and Budget Warning

1. Log into your AWS Console at <https://aws.amazon.com/>.
2. Under **Billing and Cost Management** → **Budgets**, create a simple monthly cost budget (e.g. $5 USD / 500 INR) with an email notification.

---

## Step 2 — Create the S3 Bucket

1. Search for **S3** → click **Create bucket**.
2. **Bucket name**: `imageproc-<your-account-id>-<random-digits>` (must be globally unique). Note down this name for `.env`.
3. **AWS Region**: `ap-southeast-2` (Asia Pacific Sydney).
4. **Block Public Access**: Keep **Block all public access = ON** checked. All browser uploads and downloads use short-lived pre-signed URLs, so files remain private.
5. Click **Create bucket**.

### 2a. Configure CORS (Allows direct browser upload)
1. Open your new bucket → navigate to the **Permissions** tab.
2. Scroll to **Cross-origin resource sharing (CORS)** → click **Edit**.
3. Paste the following JSON configuration and save:
```json
[
  {
    "AllowedHeaders": ["*"],
    "AllowedMethods": ["PUT", "GET", "HEAD"],
    "AllowedOrigins": ["*"],
    "ExposeHeaders": ["ETag"],
    "MaxAgeSeconds": 3000
  }
]
```

### 2b. Configure Lifecycle Rule (Auto-delete files after 1 day)
1. Open the **Management** tab of your bucket → click **Create lifecycle rule**.
2. **Rule name**: `delete-after-1-day`.
3. Select **Apply to all objects in the bucket** and acknowledge the prompt.
4. Check **Expire current versions of objects** → enter **1** day.
5. Click **Create rule**.

---

## Step 3 — Create SQS Queue and IAM Role

### 3a. Create SQS Standard Queue
1. Search for **SQS** → click **Create queue**.
2. **Type**: **Standard**.
3. **Name**: `imageproc-jobs`.
4. **Configuration**: Set **Visibility timeout = 5 minutes (300 seconds)**.
   *(Images process in <5 seconds. 300s allows immediate worker failover if EC2 reboots).*
5. Click **Create queue**.
6. Copy both the **Queue URL** and **ARN** from the queue overview.

### 3b. Create IAM Policy
1. Search for **IAM** → **Policies** → click **Create policy** → switch to **JSON**.
2. Paste the policy below, replacing `<YOUR-BUCKET-NAME>` and `<YOUR-QUEUE-ARN>` with your actual bucket and queue values:
```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "S3ObjectAccess",
      "Effect": "Allow",
      "Action": ["s3:PutObject", "s3:GetObject", "s3:DeleteObject"],
      "Resource": "arn:aws:s3:::<YOUR-BUCKET-NAME>/*"
    },
    {
      "Sid": "S3ListBucket",
      "Effect": "Allow",
      "Action": ["s3:ListBucket"],
      "Resource": "arn:aws:s3:::<YOUR-BUCKET-NAME>"
    },
    {
      "Sid": "SQSAccess",
      "Effect": "Allow",
      "Action": [
        "sqs:SendMessage",
        "sqs:ReceiveMessage",
        "sqs:DeleteMessage",
        "sqs:GetQueueAttributes"
      ],
      "Resource": "<YOUR-QUEUE-ARN>"
    }
  ]
}
```
3. Click **Next** → Name it `imageproc-policy` → click **Create policy**.

### 3c. Create IAM Role for EC2
1. In IAM, click **Roles** → **Create role**.
2. **Trusted entity type**: AWS service → **Use case**: **EC2** → click **Next**.
3. Search for and select `imageproc-policy` → click **Next**.
4. **Role name**: `imageproc-ec2-role` → click **Create role**.

---

## Step 4 — Security Group (Firewall)

1. Search for **EC2** → left menu **Security Groups** → **Create security group**.
2. **Name**: `imageproc-sg`. **Description**: `HTTP and SSH access for image processor`.
3. Under **Inbound rules**, add two rules:
   - **SSH**: Port `22`, Source: **My IP** (so only you can SSH).
   - **HTTP**: Port `80`, Source: **Anywhere-IPv4 (0.0.0.0/0)** (for public web access).
4. Click **Create security group**.

---

## Step 5 — Launch EC2 Instance

1. In EC2, click **Launch instances**.
2. **Name**: `imageproc`.
3. **Application and OS Images**: **Ubuntu Server 24.04 LTS**.
4. **Instance type**: `t3.small` (2 vCPU, 2 GB RAM).
5. **Key pair**: Select or create `imageproc-key` (download and save `imageproc-key.pem`).
6. **Network settings**: Choose **Select existing security group** → select `imageproc-sg`.
7. **Configure storage**: 20 GiB gp3.
8. **Advanced details**:
   - Scroll to **IAM instance profile** → select `imageproc-ec2-role`.
   *(Crucial: Without this, EC2 cannot access S3 or SQS).*
9. Click **Launch instance**. Once online, copy its **Public IPv4 address**.

---

## Step 6 — Connect, Deploy, and Start

1. SSH into the instance:
```bash
chmod 400 deploy/imageproc-key.pem
ssh -i deploy/imageproc-key.pem ubuntu@<your-ec2-ip>
```

2. Transfer the application code to the server:
```bash
# From your local machine:
tar czf /tmp/app.tgz --exclude venv --exclude .env --exclude jobs.db --exclude '__pycache__' .
scp -i deploy/imageproc-key.pem /tmp/app.tgz ubuntu@<your-ec2-ip>:~/app.tgz
```

3. On the EC2 server, unpack and run setup:
```bash
mkdir -p ~/image-processor
tar xzf app.tgz -C ~/image-processor
cd ~/image-processor
bash deploy/setup.sh
```

4. Configure environment variables in `~/image-processor/.env`:
```bash
nano .env
```
Set:
```ini
BUCKET_NAME=<your-bucket-name>
AWS_REGION=ap-southeast-2
QUEUE_URL=<your-sqs-queue-url>
```
Save with `Ctrl+O`, `Enter`, and exit with `Ctrl+X`.

5. Restart services:
```bash
sudo systemctl restart imageproc
sudo systemctl restart nginx
```

6. Open `http://<your-ec2-ip>` in your web browser. Upload an image, choose a tool, and verify live processing!

---

## Step 7 — Clean Teardown

When finished with your lab:
- Terminate the EC2 instance.
- Delete the SQS queue.
- Empty and delete the S3 bucket.
- Delete the IAM role and policy.
