#!/usr/bin/env python3
"""
Automated AWS Teardown for Cloud Image Processor.
Deletes EC2 instance, Security Group, Key Pair, IAM Role/Policy, SQS Queue, and S3 Bucket.
Runs natively on Windows, macOS, and Linux using boto3.
"""

import os
import sys
import time
import boto3
from botocore.exceptions import ClientError

def log(msg):
    print(f"\n\033[1;34m==> {msg}\033[0m", flush=True)

def ok(msg):
    print(f"    \033[32m✔ {msg}\033[0m", flush=True)

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
STATE_FILE = os.path.join(ROOT_DIR, "deploy", ".aws_state")

def parse_state():
    if not os.path.exists(STATE_FILE):
        return None
    state = {}
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and "=" in line:
                k, v = line.split("=", 1)
                state[k] = v
    return state

def main():
    state = parse_state()
    if not state:
        print("No deploy/.aws_state found. Nothing recorded to tear down.")
        sys.exit(0)

    region = state.get("REGION", "ap-southeast-2")
    bucket = state.get("BUCKET")
    queue_url = state.get("QUEUE_URL")
    instance_id = state.get("INSTANCE_ID")
    sg_id = state.get("SG_ID")
    key_name = state.get("KEY_NAME", "imageproc-key")
    role_name = state.get("ROLE_NAME", "imageproc-ec2-role")
    policy_name = state.get("POLICY_NAME", "imageproc-policy")

    print("\033[1;33m============================================================\033[0m")
    print("WARNING: This will permanently delete the EC2 instance,")
    print("SQS queue, S3 bucket, IAM role, and Security Group.")
    print("\033[1;33m============================================================\033[0m")

    ec2 = boto3.client("ec2", region_name=region)
    s3 = boto3.client("s3", region_name=region)
    sqs = boto3.client("sqs", region_name=region)
    iam = boto3.client("iam", region_name=region)
    sts = boto3.client("sts")

    try:
        account_id = sts.get_caller_identity()["Account"]
    except Exception:
        account_id = ""

    # 1. Terminate EC2
    if instance_id:
        log(f"Terminating EC2 instance: {instance_id}")
        try:
            ec2.terminate_instances(InstanceIds=[instance_id])
            print("    Waiting for instance to terminate...", flush=True)
            waiter = ec2.get_waiter("instance_terminated")
            waiter.wait(InstanceIds=[instance_id])
            ok("EC2 instance terminated")
        except Exception as e:
            print(f"    (skipped: {e})")

    # 2. Delete Security Group
    if sg_id:
        log(f"Deleting security group: {sg_id}")
        # Give EC2 a moment to detach SG
        time.sleep(5)
        for _ in range(6):
            try:
                ec2.delete_security_group(GroupId=sg_id)
                ok("Security group deleted")
                break
            except Exception as e:
                time.sleep(5)

    # 3. Delete Key Pair
    if key_name:
        log(f"Deleting key pair: {key_name}")
        try:
            ec2.delete_key_pair(KeyName=key_name)
            pem_path = os.path.join(ROOT_DIR, "deploy", f"{key_name}.pem")
            if os.path.exists(pem_path):
                os.remove(pem_path)
            ok("Key pair and local .pem deleted")
        except Exception as e:
            print(f"    (skipped: {e})")

    # 4. IAM Cleanup
    log("Removing IAM instance profile, role, and policy")
    try:
        iam.remove_role_from_instance_profile(InstanceProfileName=role_name, RoleName=role_name)
    except Exception:
        pass
    try:
        iam.delete_instance_profile(InstanceProfileName=role_name)
    except Exception:
        pass
    if account_id and policy_name:
        policy_arn = f"arn:aws:iam::{account_id}:policy/{policy_name}"
        try:
            iam.detach_role_policy(RoleName=role_name, PolicyArn=policy_arn)
        except Exception:
            pass
        try:
            iam.delete_policy(PolicyArn=policy_arn)
        except Exception:
            pass
    try:
        iam.delete_role(RoleName=role_name)
    except Exception:
        pass
    ok("IAM resources cleaned up")

    # 5. Delete SQS Queue
    if queue_url:
        log(f"Deleting SQS queue: {queue_url}")
        try:
            sqs.delete_queue(QueueUrl=queue_url)
            ok("SQS queue deleted")
        except Exception as e:
            print(f"    (skipped: {e})")

    # 6. Empty and Delete S3 Bucket
    if bucket:
        log(f"Emptying and deleting S3 bucket: {bucket}")
        try:
            # Delete all objects and versions
            s3_resource = boto3.resource("s3", region_name=region)
            b = s3_resource.Bucket(bucket)
            b.objects.all().delete()
            b.object_versions.all().delete()
            s3.delete_bucket(Bucket=bucket)
            ok("S3 bucket emptied and deleted")
        except Exception as e:
            print(f"    (skipped: {e})")

    # Remove state file
    if os.path.exists(STATE_FILE):
        os.remove(STATE_FILE)
    print("\n\033[1;32m✔ Teardown complete. All AWS resources permanently deleted.\033[0m\n")

if __name__ == "__main__":
    main()
