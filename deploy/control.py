#!/usr/bin/env python3
"""
AWS EC2 Cost Control Utility for Cloud Image Processor.
Quickly stop and start your EC2 instance to minimize AWS credit consumption.

Usage:
    python deploy/control.py stop    # Stops instance (compute billing drops to $0.00)
    python deploy/control.py start   # Resumes instance and prints the active URL
    python deploy/control.py status  # Checks current running state and IP
"""

import os
import sys
import time
import boto3

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
STATE_FILE = os.path.join(ROOT_DIR, "deploy", ".aws_state")

def parse_state():
    if not os.path.exists(STATE_FILE):
        print("ERROR: deploy/.aws_state not found. Is the project deployed?")
        sys.exit(1)
    state = {}
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and "=" in line:
                k, v = line.split("=", 1)
                state[k] = v
    return state

def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        for k, v in state.items():
            f.write(f"{k}={v}\n")

def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)

    cmd = sys.argv[1].lower().strip()
    state = parse_state()
    region = state.get("REGION", "ap-south-1")
    instance_id = state.get("INSTANCE_ID")

    if not instance_id:
        print("ERROR: INSTANCE_ID not found in deploy/.aws_state")
        sys.exit(1)

    ec2 = boto3.client("ec2", region_name=region)

    if cmd == "status":
        resp = ec2.describe_instances(InstanceIds=[instance_id])
        inst = resp["Reservations"][0]["Instances"][0]
        cur_state = inst["State"]["Name"]
        ip = inst.get("PublicIpAddress", "None (stopped)")
        print("\n============================================================")
        print(f" EC2 Instance: {instance_id} ({inst.get('InstanceType', 't3.small')})")
        print(f" Status:       {cur_state.upper()}")
        print(f" Public IP:    {ip}")
        if cur_state == "running":
            print(f" Web URL:      http://{ip}")
            print(f" Billing:      ~$0.0208 / hour (~₹1.7 / hr) while running")
        elif cur_state == "stopped":
            print(f" Billing:      COMPUTE IS $0.00 / hour (Stopped, saving credits)")
        print("============================================================\n")

    elif cmd == "stop":
        print(f"\n==> Stopping EC2 instance {instance_id} to minimize credit usage...")
        ec2.stop_instances(InstanceIds=[instance_id])
        print("    Waiting for instance to stop...", flush=True)
        waiter = ec2.get_waiter("instance_stopped")
        waiter.wait(InstanceIds=[instance_id])
        print("\n✔ SUCCESS: Instance stopped successfully!")
        print("✔ Compute billing is now $0.00 / hour.")
        print("✔ Your code, files, and database remain safely saved on disk.")
        print("✔ When you need to demo or test again, run: python deploy/control.py start\n")

    elif cmd == "start":
        print(f"\n==> Starting EC2 instance {instance_id}...")
        ec2.start_instances(InstanceIds=[instance_id])
        print("    Waiting for instance to be running...", flush=True)
        waiter = ec2.get_waiter("instance_running")
        waiter.wait(InstanceIds=[instance_id])

        # Fetch new IP
        resp = ec2.describe_instances(InstanceIds=[instance_id])
        inst = resp["Reservations"][0]["Instances"][0]
        new_ip = inst.get("PublicIpAddress")
        state["IP"] = new_ip
        save_state(state)

        print("\n✔ SUCCESS: Instance is online!")
        print(f"✔ Web Application: http://{new_ip}")
        print(f"✔ SSH Access:      ssh -i deploy/{state.get('KEY_NAME', 'imageproc-key')}.pem ubuntu@{new_ip}\n")

    elif cmd == "teardown":
        print("\nTo permanently delete all resources and stop 100% of charges:")
        print("    python deploy/aws_teardown.py\n")

    else:
        print(f"Unknown command '{cmd}'. Use: stop, start, status, or teardown.")

if __name__ == "__main__":
    main()
