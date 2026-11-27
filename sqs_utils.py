"""
AWS SQS integration utilities for the Cloud Image Processor.

Uses Amazon SQS (Standard queue) to decouple the web tier from the processing worker.
- Standard queue provides high throughput and at-least-once delivery.
- Uses long-polling (20s) to minimize empty response charges.
- Sets visibility timeout to 300s (5 min), ideal for fast image jobs.
- Safe keyless authentication via default AWS credential chain (EC2 IAM role).
"""

import json
import logging
from typing import Optional, Tuple
import boto3

import config

log = logging.getLogger("imageproc.sqs")

_sqs = boto3.client("sqs", region_name=config.AWS_REGION)


def send(job_id: str) -> None:
    """Send a job message to the SQS queue."""
    _sqs.send_message(
        QueueUrl=config.QUEUE_URL,
        MessageBody=json.dumps({"job_id": job_id}),
    )


def receive() -> Optional[Tuple[str, str]]:
    """
    Long-poll SQS for the next job message.

    Returns:
        (receipt_handle, job_id) if a message is received, or None on poll timeout.
    """
    resp = _sqs.receive_message(
        QueueUrl=config.QUEUE_URL,
        MaxNumberOfMessages=1,
        WaitTimeSeconds=config.SQS_WAIT_SECONDS,
        VisibilityTimeout=config.SQS_VISIBILITY_TIMEOUT,
    )
    messages = resp.get("Messages", [])
    if not messages:
        return None
    msg = messages[0]
    receipt_handle = msg["ReceiptHandle"]
    body = json.loads(msg["Body"])
    return receipt_handle, body["job_id"]


def delete(receipt_handle: str) -> None:
    """Delete a completed message from SQS to prevent redelivery."""
    _sqs.delete_message(QueueUrl=config.QUEUE_URL, ReceiptHandle=receipt_handle)
