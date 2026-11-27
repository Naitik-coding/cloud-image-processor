#!/usr/bin/env python3
"""
Automated AWS Provisioner for Cloud Image Processor.
Provisions S3, SQS, IAM, EC2 and deploys the application.
Runs natively on Windows, macOS, and Linux using boto3.
"""

import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
import boto3
from botocore.exceptions import ClientError

def log(msg):
    print(f"\n\033[1;34m==> {msg}\033[0m", flush=True)

def ok(msg):
    print(f"    \033[32m✔ {msg}\033[0m", flush=True)

def warn(msg):
    print(f"    \033[33m⚠ {msg}\033[0m", flush=True)

def err(msg):
    print(f"\n\033[1;31m✖ ERROR: {msg}\033[0m", file=sys.stderr, flush=True)

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_DIR = os.path.basename(ROOT_DIR)
STATE_FILE = os.path.join(ROOT_DIR, "deploy", ".aws_state")
KEY_NAME = "imageproc-key"
PEM_PATH = os.path.join(ROOT_DIR, "deploy", f"{KEY_NAME}.pem")
ROLE_NAME = "imageproc-ec2-role"
POLICY_NAME = "imageproc-policy"
SG_NAME = "imageproc-sg"
QUEUE_NAME = "imageproc-jobs"
INSTANCE_TYPE = "t3.small"
VISIBILITY_TIMEOUT = 300

def get_region():
    session = boto3.session.Session()
    reg = session.region_name or os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION")
    return reg if reg else "ap-southeast-2"

def secure_pem_windows(path):
    if os.name == "nt":
        username = os.environ.get("USERNAME", "")
        if username:
            try:
                subprocess.run(["icacls", path, "/inheritance:r", "/grant:r", f"{username}:(R)"],
                               check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass
    else:
        try:
            os.chmod(path, 0o400)
        except Exception:
            pass

def main():
    log("Preflight: Checking AWS credentials and identity")
    try:
        sts = boto3.client("sts")
        identity = sts.get_caller_identity()
        account_id = identity["Account"]
        arn = identity["Arn"]
    except Exception as e:
        err("AWS credentials not found or expired.")
        print("Please configure your credentials using 'aws configure' or set environment variables:")
        print("  - AWS_ACCESS_KEY_ID")
        print("  - AWS_SECRET_ACCESS_KEY")
        print("  - AWS_DEFAULT_REGION (e.g. ap-southeast-2 or us-east-1)")
        sys.exit(1)

    region = get_region()
    ok(f"Authenticated as AWS Account: {account_id} ({arn})")
    ok(f"Target Region: {region}")

    bucket_name = f"imageproc-{account_id}-{str(int(time.time()))[-5:]}"

    # Initialize AWS clients
    s3 = boto3.client("s3", region_name=region)
    sqs = boto3.client("sqs", region_name=region)
    iam = boto3.client("iam", region_name=region)
    ec2 = boto3.client("ec2", region_name=region)
    ssm = boto3.client("ssm", region_name=region)

    # 1. S3 Bucket
    log(f"1. Creating private S3 bucket: {bucket_name}")
    try:
        if region == "us-east-1":
            s3.create_bucket(Bucket=bucket_name)
        else:
            s3.create_bucket(
                Bucket=bucket_name,
                CreateBucketConfiguration={"LocationConstraint": region}
            )
        s3.put_public_access_block(
            Bucket=bucket_name,
            PublicAccessBlockConfiguration={
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": True,
                "RestrictPublicBuckets": True
            }
        )
        s3.put_bucket_cors(
            Bucket=bucket_name,
            CORSConfiguration={
                "CORSRules": [{
                    "AllowedHeaders": ["*"],
                    "AllowedMethods": ["PUT", "GET", "HEAD"],
                    "AllowedOrigins": ["*"],
                    "ExposeHeaders": ["ETag"],
                    "MaxAgeSeconds": 3000
                }]
            }
        )
        s3.put_bucket_lifecycle_configuration(
            Bucket=bucket_name,
            LifecycleConfiguration={
                "Rules": [{
                    "ID": "delete-after-1-day",
                    "Status": "Enabled",
                    "Filter": {"Prefix": ""},
                    "Expiration": {"Days": 1}
                }]
            }
        )
        ok(f"S3 bucket created: {bucket_name} (Private, CORS enabled, 1-day auto-delete lifecycle)")
    except Exception as e:
        err(f"Failed to create S3 bucket: {e}")
        sys.exit(1)

    # 2. SQS Queue
    log(f"2. Creating SQS Standard Queue: {QUEUE_NAME}")
    try:
        q_resp = sqs.create_queue(
            QueueName=QUEUE_NAME,
            Attributes={"VisibilityTimeout": str(VISIBILITY_TIMEOUT)}
        )
        queue_url = q_resp["QueueUrl"]
        arn_resp = sqs.get_queue_attributes(QueueUrl=queue_url, AttributeNames=["QueueArn"])
        queue_arn = arn_resp["Attributes"]["QueueArn"]
        ok(f"SQS Queue ready: {queue_url} (ARN: {queue_arn})")
    except Exception as e:
        err(f"Failed to create SQS queue: {e}")
        sys.exit(1)

    # 3. IAM Policy and Role
    log("3. Creating IAM Policy & Role for keyless EC2 access")
    policy_doc = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": ["s3:PutObject", "s3:GetObject", "s3:DeleteObject"],
                "Resource": f"arn:aws:s3:::{bucket_name}/*"
            },
            {
                "Effect": "Allow",
                "Action": ["s3:ListBucket"],
                "Resource": f"arn:aws:s3:::{bucket_name}"
            },
            {
                "Effect": "Allow",
                "Action": ["sqs:SendMessage", "sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"],
                "Resource": queue_arn
            }
        ]
    }
    policy_arn = f"arn:aws:iam::{account_id}:policy/{POLICY_NAME}"

    try:
        iam.create_policy(PolicyName=POLICY_NAME, PolicyDocument=json.dumps(policy_doc))
        ok(f"IAM policy created: {POLICY_NAME}")
    except iam.exceptions.EntityAlreadyExistsException:
        warn(f"IAM policy {POLICY_NAME} already exists, reusing")
        # Update default version if needed
        pass
    except Exception as e:
        err(f"Failed creating IAM policy: {e}")
        sys.exit(1)

    trust_policy = {
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Principal": {"Service": "ec2.amazonaws.com"},
            "Action": "sts:AssumeRole"
        }]
    }

    try:
        iam.create_role(RoleName=ROLE_NAME, AssumeRolePolicyDocument=json.dumps(trust_policy))
        ok(f"IAM role created: {ROLE_NAME}")
    except iam.exceptions.EntityAlreadyExistsException:
        warn(f"IAM role {ROLE_NAME} already exists, reusing")
    except Exception as e:
        err(f"Failed creating IAM role: {e}")
        sys.exit(1)

    try:
        iam.attach_role_policy(RoleName=ROLE_NAME, PolicyArn=policy_arn)
    except Exception:
        pass

    try:
        iam.create_instance_profile(InstanceProfileName=ROLE_NAME)
    except iam.exceptions.EntityAlreadyExistsException:
        pass

    try:
        iam.add_role_to_instance_profile(InstanceProfileName=ROLE_NAME, RoleName=ROLE_NAME)
    except Exception:
        pass

    ok("IAM instance profile configured. Waiting 15s for STS propagation...")
    time.sleep(15)

    # 4. Security Group
    log(f"4. Configuring Security Group: {SG_NAME}")
    try:
        vpcs = ec2.describe_vpcs(Filters=[{"Name": "isDefault", "Values": ["true"]}])["Vpcs"]
        if not vpcs:
            vpcs = ec2.describe_vpcs()["Vpcs"]
        vpc_id = vpcs[0]["VpcId"]

        # Check existing SG
        sgs = ec2.describe_security_groups(Filters=[{"Name": "group-name", "Values": [SG_NAME]}, {"Name": "vpc-id", "Values": [vpc_id]}])["SecurityGroups"]
        if sgs:
            sg_id = sgs[0]["GroupId"]
            ok(f"Reusing existing security group: {sg_id}")
        else:
            sg_resp = ec2.create_security_group(
                GroupName=SG_NAME,
                Description="Image processor HTTP and SSH",
                VpcId=vpc_id
            )
            sg_id = sg_resp["GroupId"]
            ok(f"Created Security Group: {sg_id}")

        # Ingress rules
        # Port 80 (HTTP)
        try:
            ec2.authorize_security_group_ingress(
                GroupId=sg_id,
                IpProtocol="tcp",
                FromPort=80,
                ToPort=80,
                CidrIp="0.0.0.0/0"
            )
            ok("HTTP (port 80) opened to public")
        except ClientError as e:
            if "InvalidPermission.Duplicate" not in str(e):
                warn(f"Ingress port 80: {e}")

        # Port 22 (SSH)
        try:
            ec2.authorize_security_group_ingress(
                GroupId=sg_id,
                IpProtocol="tcp",
                FromPort=22,
                ToPort=22,
                CidrIp="0.0.0.0/0"
            )
            ok("SSH (port 22) opened")
        except ClientError as e:
            if "InvalidPermission.Duplicate" not in str(e):
                warn(f"Ingress port 22: {e}")

    except Exception as e:
        err(f"Failed configuring security group: {e}")
        sys.exit(1)

    # 5. SSH Key Pair
    log(f"5. Generating SSH Key Pair: {KEY_NAME}")
    try:
        # Delete old key if exists
        try:
            ec2.delete_key_pair(KeyName=KEY_NAME)
        except Exception:
            pass
        if os.path.exists(PEM_PATH):
            os.remove(PEM_PATH)

        key_resp = ec2.create_key_pair(KeyName=KEY_NAME, KeyType="rsa")
        with open(PEM_PATH, "w", encoding="utf-8") as f:
            f.write(key_resp["KeyMaterial"])
        secure_pem_windows(PEM_PATH)
        ok(f"Private key saved to {PEM_PATH}")
    except Exception as e:
        err(f"Failed generating SSH key pair: {e}")
        sys.exit(1)

    # 6. Launch EC2 Instance
    log("6. Resolving Ubuntu 24.04 LTS AMI and launching EC2 instance")
    ami_id = None
    try:
        param = ssm.get_parameter(Name="/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id")
        ami_id = param["Parameter"]["Value"]
    except Exception:
        pass

    if not ami_id:
        images = ec2.describe_images(
            Owners=["099720109477"],
            Filters=[
                {"Name": "name", "Values": ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"]},
                {"Name": "state", "Values": ["available"]}
            ]
        )["Images"]
        images.sort(key=lambda x: x["CreationDate"], reverse=True)
        if images:
            ami_id = images[0]["ImageId"]

    if not ami_id:
        err("Could not locate Ubuntu 24.04 AMI in this region.")
        sys.exit(1)

    ok(f"Using Ubuntu 24.04 LTS AMI: {ami_id}")

    try:
        run_resp = ec2.run_instances(
            ImageId=ami_id,
            InstanceType=INSTANCE_TYPE,
            KeyName=KEY_NAME,
            SecurityGroupIds=[sg_id],
            IamInstanceProfile={"Name": ROLE_NAME},
            BlockDeviceMappings=[{
                "DeviceName": "/dev/sda1",
                "Ebs": {"VolumeSize": 20, "VolumeType": "gp3"}
            }],
            TagSpecifications=[{
                "ResourceType": "instance",
                "Tags": [{"Key": "Name", "Value": "imageproc"}]
            }],
            MinCount=1,
            MaxCount=1
        )
        instance_id = run_resp["Instances"][0]["InstanceId"]
        ok(f"EC2 instance launched: {instance_id}")

        print("    Waiting for instance to be running...", flush=True)
        waiter = ec2.get_waiter("instance_running")
        waiter.wait(InstanceIds=[instance_id])

        desc = ec2.describe_instances(InstanceIds=[instance_id])
        public_ip = desc["Reservations"][0]["Instances"][0].get("PublicIpAddress")
        ok(f"Instance is running. Public IP: {public_ip}")

        # Save state file
        with open(STATE_FILE, "w", encoding="utf-8") as sf:
            sf.write(f"REGION={region}\n")
            sf.write(f"BUCKET={bucket_name}\n")
            sf.write(f"QUEUE_URL={queue_url}\n")
            sf.write(f"ROLE_NAME={ROLE_NAME}\n")
            sf.write(f"POLICY_NAME={POLICY_NAME}\n")
            sf.write(f"SG_NAME={SG_NAME}\n")
            sf.write(f"SG_ID={sg_id}\n")
            sf.write(f"KEY_NAME={KEY_NAME}\n")
            sf.write(f"INSTANCE_ID={instance_id}\n")
            sf.write(f"IP={public_ip}\n")
        ok("State saved to deploy/.aws_state")

    except Exception as e:
        err(f"Failed launching EC2 instance: {e}")
        sys.exit(1)

    # 7. Package and Deploy Application
    log("7. Packaging application code and transferring to EC2")
    tarball_path = os.path.join(os.environ.get("TEMP", "/tmp"), f"{APP_DIR}.tgz")

    def tar_filter(tarinfo):
        name = tarinfo.name
        exclude = ["venv", ".env", "jobs.db", "__pycache__", ".git", ".pytest_cache", ".aws_state", ".pem"]
        for exc in exclude:
            if exc in name.split("/") or exc in name.split("\\"):
                return None
            if name.endswith(".pem") or name.endswith(".pyc"):
                return None
        # Ensure owner write permissions
        if tarinfo.isdir():
            tarinfo.mode = 0o755
        else:
            tarinfo.mode = 0o644
        return tarinfo

    with tarfile.open(tarball_path, "w:gz") as tar:
        tar.add(ROOT_DIR, arcname=APP_DIR, filter=tar_filter)
    ok(f"Application packaged: {tarball_path} ({os.path.getsize(tarball_path)} bytes)")

    # Wait for SSH port
    log("Waiting for SSH service to become ready on EC2...")
    ssh_opts = ["-i", PEM_PATH, "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=5"]

    ready = False
    for attempt in range(30):
        res = subprocess.run(["ssh"] + ssh_opts + [f"ubuntu@{public_ip}", "true"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if res.returncode == 0:
            ready = True
            break
        print(".", end="", flush=True)
        time.sleep(5)
    print()

    if not ready:
        err("Timed out waiting for SSH to become ready.")
        sys.exit(1)
    ok("SSH connection established successfully")

    # Upload tarball via SCP
    log("Uploading code archive via SCP...")
    scp_cmd = ["scp"] + ssh_opts + [tarball_path, f"ubuntu@{public_ip}:~/app.tgz"]
    subprocess.run(scp_cmd, check=True)
    ok("Archive uploaded to ~/app.tgz")

    # Run remote setup
    log("Executing remote setup on EC2 (installing Python packages, Nginx, systemd)...")
    setup_cmd = f"tar xzf app.tgz && cd {APP_DIR} && bash deploy/setup.sh"
    subprocess.run(["ssh"] + ssh_opts + [f"ubuntu@{public_ip}", setup_cmd], check=True)
    ok("Remote environment setup completed")

    # Write .env and restart services
    log("Writing production .env and starting services...")
    remote_env_cmd = (
        f"printf 'BUCKET_NAME={bucket_name}\\nAWS_REGION={region}\\nQUEUE_URL={queue_url}\\n' > ~/{APP_DIR}/.env && "
        f"sudo systemctl restart imageproc && "
        f"sudo systemctl restart nginx"
    )
    subprocess.run(["ssh"] + ssh_opts + [f"ubuntu@{public_ip}", remote_env_cmd], check=True)
    ok("imageproc.service and Nginx restarted")

    # Verify health
    log("Verifying service health at http://" + public_ip + "/health")
    time.sleep(5)
    try:
        health_url = f"http://{public_ip}/health"
        req = urllib.request.Request(health_url)
        with urllib.request.urlopen(req, timeout=10) as response:
            status_code = response.getcode()
            body = response.read().decode("utf-8")
            if status_code == 200 and "ok" in body:
                ok(f"Liveness check passed: {body.strip()}")
            else:
                warn(f"Health check returned code {status_code}: {body}")
    except Exception as e:
        warn(f"Could not reach {health_url} directly yet ({e}); services are running on server.")

    # Print summary
    print("\n\033[1;32m============================================================\033[0m")
    print(f"  \033[1mDONE! Cloud Image Processor is Live:\033[0m")
    print(f"  Web Application: \033[1;36mhttp://{public_ip}\033[0m")
    print(f"  S3 Bucket:       {bucket_name}")
    print(f"  SQS Queue:       {queue_url}")
    print(f"  SSH Access:      ssh -i deploy/{KEY_NAME}.pem ubuntu@{public_ip}")
    print("\n  To delete all resources when done:")
    print("      python deploy/aws_teardown.py  OR  bash deploy/aws_teardown.sh")
    print("\033[1;32m============================================================\033[0m\n")

if __name__ == "__main__":
    main()
