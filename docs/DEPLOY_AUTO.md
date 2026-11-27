# Automated Deployment (One-Command Provisioning)

This script automates the complete AWS infrastructure setup and deployment for the **Cloud Image Processor** using the AWS CLI and bash.

---

## Prerequisites (3 Minutes)

### 1. Install AWS CLI
Verify that the AWS CLI is installed on your computer:
```bash
aws --version
```
If not installed, download it from <https://aws.amazon.com/cli/>.

### 2. Configure AWS Credentials
Run `aws configure` in your terminal:
```bash
aws configure
```
Enter your AWS Access Key, Secret Key, default region name, and output format:
- **AWS Access Key ID**: *(paste your key)*
- **AWS Secret Access Key**: *(paste your secret key)*
- **Default region name**: `ap-southeast-2`
- **Default output format**: `json`

> **Security Note:** Keys stay on your local computer in `~/.aws/credentials`. They are NEVER pushed to GitHub, never stored in the project repository, and never uploaded to EC2.

---

## 3. Run the Automated Provisioner

From inside the `image-processor/` project directory:
```bash
bash deploy/aws_provision.sh
```

### What `aws_provision.sh` Does Automatically:
1. Verifies local AWS CLI authentication via `aws sts get-caller-identity`.
2. Creates a private S3 bucket (`imageproc-<accountid>-<random>`) with:
   - Block Public Access = ON.
   - CORS rules for `PUT`, `GET`, `HEAD` methods.
   - 1-day auto-delete lifecycle rule to prevent storage costs.
3. Creates an **SQS Standard Queue** (`imageproc-jobs`) with a **300 s** visibility timeout.
4. Generates a least-privilege IAM policy and role (`imageproc-ec2-role`) with an instance profile granting access strictly to this bucket and queue.
5. Configures a security group (`imageproc-sg`) opening port 80 to the web and port 22 to your IP.
6. Generates an SSH key pair (`imageproc-key`) and saves it to `deploy/imageproc-key.pem`.
7. Launches an Ubuntu 24.04 LTS EC2 instance (`t3.small`) with the IAM role attached.
8. Packages the code into a tarball, transfers it via SCP, runs `deploy/setup.sh`, writes `~/.env`, and starts `imageproc.service` + Nginx.
9. Prints the public URL:
   ```
   DONE. Open your Cloud Image Processor: http://<your-ec2-ip>
   ```

---

## Updating Application Code

If you make local changes to `app.py`, `worker.py`, or frontend files, redeploy in 30 seconds without rebuilding AWS infrastructure:
```bash
bash deploy/finish_deploy.sh
```

---

## Diagnostics & Health Verification

To verify that your bucket CORS, environment variables, systemd service, and pre-signed upload preflight requests are working properly:
```bash
bash deploy/diagnose.sh
```

---

## Complete Teardown (Stop All Billing)

When your lab evaluation or demo is complete, run the teardown script to permanently delete every resource created:
```bash
bash deploy/aws_teardown.sh
```
Type `yes` when prompted. The script terminates the EC2 instance, deletes the security group, deletes the key pair, deletes the IAM role/policy, deletes the SQS queue, and empties and deletes the S3 bucket.
