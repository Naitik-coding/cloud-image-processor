"""
Background worker for the Cloud Image Processor.

Runs a single background thread that processes jobs ONE AT A TIME.
Because image processing can spike CPU/memory usage, processing one job
at a time keeps the system reliable and stable on a small EC2 instance.

Queue handling:
- Uses Amazon SQS when QUEUE_URL is configured (standard queue on AWS).
- Falls back to an in-memory queue when QUEUE_URL is blank (local development).

Fixes vs Reference:
- Handles duplicate SQS delivery: skips jobs that are already COMPLETED, PROCESSING, or FAILED.
- SQS visibility timeout is 300 seconds (5 min): plenty of time for image jobs (<5s),
  ensuring rapid failover if an EC2 instance crashes.
"""

import logging
import os
import queue
import shutil
import threading
import time
import traceback
from typing import Optional

import config
import db
import image_ops
import s3_utils
import sqs_utils

log = logging.getLogger("imageproc.worker")

# Local fallback queue when no SQS queue is configured
_job_queue: "queue.Queue[str]" = queue.Queue()
_started = False
_start_lock = threading.Lock()


def enqueue(job_id: str) -> None:
    """Mark a job QUEUED and hand it to SQS or the in-memory fallback queue."""
    db.update_job(job_id, status="QUEUED", progress=0)
    if config.QUEUE_URL:
        sqs_utils.send(job_id)
    else:
        _job_queue.put(job_id)


def start_worker() -> None:
    """Start the background worker thread (idempotent, safe to call multiple times)."""
    global _started
    with _start_lock:
        if _started:
            return
        os.makedirs(config.TMP_DIR, exist_ok=True)
        target = _sqs_loop if config.QUEUE_URL else _memory_loop
        thread = threading.Thread(target=target, name="imageproc-worker", daemon=True)
        thread.start()
        _started = True
        log.info("Image processor worker started (%s)", "SQS" if config.QUEUE_URL else "in-memory")


def _run_job(job_id: str) -> None:
    """Safely process a single job, catching any exception and recording it in SQLite."""
    try:
        _process(job_id)
    except Exception as exc:
        log.exception("Job %s crashed during processing", job_id)
        err_msg = str(exc) or "Image processing failed."
        tb_tail = traceback.format_exc()[-1000:]
        db.update_job(
            job_id,
            status="FAILED",
            error=err_msg,
            log=tb_tail,
            finished_at=time.time(),
        )


def _sqs_loop() -> None:
    """Continuously long-poll SQS for pending image jobs."""
    while True:
        try:
            item = sqs_utils.receive()
        except Exception:
            log.exception("SQS receive encountered an error; retrying in 5s")
            time.sleep(5)
            continue

        if item is None:
            continue  # Long-poll returned empty; poll again

        receipt_handle, job_id = item
        _run_job(job_id)

        # Delete message upon completion. If server died before this, SQS makes the
        # message visible again after the visibility timeout (300s).
        try:
            sqs_utils.delete(receipt_handle)
        except Exception:
            log.exception("Could not delete SQS message for job %s", job_id)


def _memory_loop() -> None:
    """Local fallback worker loop when running without SQS."""
    while True:
        job_id = _job_queue.get()
        try:
            _run_job(job_id)
        finally:
            _job_queue.task_done()


def _process(job_id: str) -> None:
    """Download input from S3, execute the requested Pillow operation, and upload output to S3."""
    job = db.get_job(job_id)
    if not job:
        log.warning("Job %s not found in database; skipping", job_id)
        return

    # SQS has at-least-once delivery; skip if already completed, processing, or failed
    if job["status"] in ("COMPLETED", "PROCESSING", "FAILED"):
        log.info("Job %s is already in status '%s'; skipping duplicate execution", job_id, job["status"])
        return

    # Update state to PROCESSING with 10% progress (download starting)
    db.update_job(job_id, status="PROCESSING", progress=10, started_at=time.time())

    operation = job.get("operation") or "convert"
    original_name = job.get("original_name") or "image"
    base_name = os.path.splitext(original_name)[0]

    work_dir = os.path.join(config.TMP_DIR, job_id)
    os.makedirs(work_dir, exist_ok=True)
    in_path = os.path.join(work_dir, "input")

    try:
        # Step 1: Download from S3 (10% -> 40%)
        s3_utils.download(job["input_key"], in_path)
        actual_input_size = os.path.getsize(in_path)
        db.update_job(job_id, input_size=actual_input_size, progress=40)

        # Step 2: Perform Image Operation with Pillow (40% -> 80%)
        content_type = "application/octet-stream"

        if operation == "convert":
            fmt = (job.get("format") or "png").lower()
            out_name = f"{base_name}_converted.{fmt}"
            out_path = os.path.join(work_dir, out_name)
            res = image_ops.convert_format(in_path, out_path, fmt)
            content_type = image_ops.CONTENT_TYPES.get(fmt, "image/png")
            out_size = res["output_size"]

        elif operation == "compress":
            ext = image_ops.get_extension(original_name)
            out_name = f"{base_name}_compressed.{ext}"
            out_path = os.path.join(work_dir, out_name)
            quality = (job.get("quality") or "balanced").lower()
            res = image_ops.compress_image(in_path, out_path, quality, format_hint=ext)
            content_type = image_ops.CONTENT_TYPES.get(ext, "image/jpeg")
            out_size = res["output_size"]

        elif operation == "pdf":
            out_name = f"{base_name}.pdf"
            out_path = os.path.join(work_dir, out_name)
            page_size = (job.get("page_size") or "fit").lower()
            res = image_ops.convert_to_pdf(in_path, out_path, page_size)
            content_type = "application/pdf"
            out_size = res["output_size"]

        else:
            raise ValueError(f"Unknown operation: '{operation}'")

        db.update_job(job_id, progress=80)

        # Step 3: Upload output to S3 (80% -> 100%)
        output_key = f"output/{job_id}/{out_name}"
        s3_utils.upload(out_path, output_key, content_type)

        # Step 4: Mark COMPLETED in DB
        db.update_job(
            job_id,
            status="COMPLETED",
            progress=100,
            output_key=output_key,
            output_size=out_size,
            finished_at=time.time(),
        )
        log.info("Job %s completed successfully -> %s (%d bytes)", job_id, output_key, out_size)

    finally:
        # Clean up local scratch workspace
        shutil.rmtree(work_dir, ignore_errors=True)
