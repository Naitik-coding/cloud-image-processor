"""
AWS S3 integration utilities for the Cloud Image Processor.

Uses the default boto3 credential chain:
- On EC2, automatically leverages the attached IAM role instance profile.
- On local laptop development, uses credentials from `aws configure`.
- No credentials or access keys are ever stored in code or configuration files.

The browser uploads directly to S3 via pre-signed PUT URLs and downloads
via pre-signed GET URLs, keeping server bandwidth usage minimal.
"""

import logging
from typing import Optional
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

import config

log = logging.getLogger("imageproc.s3")

# Initialize S3 client with Signature Version 4 and virtual addressing
_s3 = boto3.client(
    "s3",
    region_name=config.AWS_REGION,
    endpoint_url=f"https://s3.{config.AWS_REGION}.amazonaws.com",
    config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
)


def presigned_put_url(key: str, content_type: str) -> str:
    """
    Generate a pre-signed S3 PUT URL for direct browser upload.
    Valid for 1 hour (config.PRESIGN_PUT_EXPIRY).
    """
    return _s3.generate_presigned_url(
        "put_object",
        Params={
            "Bucket": config.BUCKET_NAME,
            "Key": key,
            "ContentType": content_type,
        },
        ExpiresIn=config.PRESIGN_PUT_EXPIRY,
    )


def presigned_get_url(key: str, download_name: str) -> str:
    """
    Generate a short-lived pre-signed S3 GET URL for direct download.
    Valid for 15 minutes (config.PRESIGN_GET_EXPIRY).
    Sets Content-Disposition header so browser downloads with the proper filename.
    """
    return _s3.generate_presigned_url(
        "get_object",
        Params={
            "Bucket": config.BUCKET_NAME,
            "Key": key,
            "ResponseContentDisposition": f'attachment; filename="{download_name}"',
        },
        ExpiresIn=config.PRESIGN_GET_EXPIRY,
    )


def head_object(key: str) -> bool:
    """
    Verify if an object exists in S3 before queuing a job.
    Returns True if object exists, False otherwise.
    """
    if not config.BUCKET_NAME:
        return True  # If bucket is not set (e.g. mock/local dev), skip check
    try:
        _s3.head_object(Bucket=config.BUCKET_NAME, Key=key)
        return True
    except ClientError as e:
        error_code = e.response.get("Error", {}).get("Code")
        if error_code in ("404", "NoSuchKey"):
            return False
        log.warning("head_object check encountered client error: %s", e)
        # In case of other errors (e.g. testing with mocked credentials), return False
        return False
    except Exception as e:
        log.warning("head_object check encountered exception: %s", e)
        return False


def download(key: str, dest_path: str) -> None:
    """Download an object from S3 to a local file path."""
    _s3.download_file(config.BUCKET_NAME, key, dest_path)


def upload(src_path: str, key: str, content_type: Optional[str] = None) -> None:
    """Upload a local file to S3 with an optional ContentType header."""
    extra = {"ContentType": content_type} if content_type else None
    _s3.upload_file(src_path, config.BUCKET_NAME, key, ExtraArgs=extra)
