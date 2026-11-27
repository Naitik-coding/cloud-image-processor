"""
Flask application for the Cloud Image Processor.

Serves the responsive single-page web interface and the REST API.
Images are uploaded directly to S3 via pre-signed PUT URLs, so Flask
never handles image bytes, preserving server memory and CPU.
"""

import logging
import os
import uuid
from typing import Dict, Any

from flask import Flask, jsonify, render_template, request

import config
import db
import image_ops
import s3_utils
import worker

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("imageproc.app")

app = Flask(__name__)

# Initialize database schema
db.init_db()

# Guard against starting worker twice under Flask debug reloader
if not app.debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
    worker.start_worker()


def _public_job(job: Dict[str, Any]) -> Dict[str, Any]:
    """Shape a database row into the safe subset needed by the frontend."""
    took = None
    if job.get("started_at") and job.get("finished_at"):
        took = round(job["finished_at"] - job["started_at"], 1)

    # Calculate compression savings if applicable
    saved_percent = None
    in_size = job.get("input_size") or 0
    out_size = job.get("output_size") or 0
    if job.get("operation") == "compress" and in_size > 0 and out_size > 0:
        if in_size > out_size:
            saved_percent = round(((in_size - out_size) / in_size) * 100, 1)
        else:
            saved_percent = 0.0

    return {
        "id": job["id"],
        "original_name": job["original_name"],
        "operation": job.get("operation"),
        "format": job.get("format"),
        "quality": job.get("quality"),
        "page_size": job.get("page_size"),
        "input_size": in_size,
        "output_size": out_size,
        "saved_percent": saved_percent,
        "status": job["status"],
        "progress": job.get("progress") or 0,
        "error": job.get("error"),
        "took_seconds": took,
    }


@app.get("/")
def index():
    """Render the main single-page UI."""
    return render_template("index.html")


@app.get("/health")
def health():
    """Liveness health-check endpoint for monitoring and test verification."""
    return jsonify(status="ok")


@app.post("/api/upload-url")
def upload_url():
    """
    Validate requested file metadata, create a job record in SQLite,
    and return a pre-signed S3 PUT URL for direct browser-to-S3 upload.
    """
    data = request.get_json(force=True, silent=True) or {}
    raw_name = data.get("filename")
    filename = image_ops.sanitize_filename(raw_name)
    content_type = data.get("content_type") or "application/octet-stream"
    size = int(data.get("size") or 0)

    ext = image_ops.get_extension(filename)
    if ext not in config.ALLOWED_EXTENSIONS:
        return jsonify(error=f"Unsupported file type (.{ext}). Allowed: {', '.join(sorted(config.ALLOWED_EXTENSIONS))}"), 400

    if size <= 0 or size > config.MAX_UPLOAD_BYTES:
        return jsonify(error="File is empty or exceeds the 25 MB limit."), 400

    job_id = str(uuid.uuid4())
    input_key = f"input/{job_id}/{filename}"
    db.create_job(job_id, filename, input_key, input_size=size)

    url = s3_utils.presigned_put_url(input_key, content_type)
    return jsonify(job_id=job_id, upload_url=url, content_type=content_type)


@app.post("/api/jobs/<job_id>/start")
def start_job(job_id):
    """
    Validate chosen tool and parameters, verify object existence in S3,
    and enqueue the job for background execution.
    """
    job = db.get_job(job_id)
    if not job:
        return jsonify(error="Job not found."), 404

    # Fix: Prevent double-enqueuing or starting invalid jobs.
    # Allow starting if status is UPLOADED, or if FAILED (enabling retry)
    if job["status"] not in ("UPLOADED", "FAILED"):
        return jsonify(error=f"Job cannot be started in status '{job['status']}'."), 400

    # Fix: Verify the uploaded file actually exists in S3 before enqueuing
    if not s3_utils.head_object(job["input_key"]):
        return jsonify(error="Uploaded image was not found in storage. Please re-upload."), 400

    data = request.get_json(force=True, silent=True) or {}
    operation = (data.get("operation") or "convert").lower()

    if operation not in config.OPERATIONS:
        return jsonify(error=f"Invalid operation '{operation}'. Must be one of {sorted(config.OPERATIONS)}"), 400

    fmt = None
    quality = None
    page_size = None

    if operation == "convert":
        fmt = (data.get("format") or "png").lower().lstrip(".")
        if fmt == "jpeg":
            fmt = "jpg"
        if fmt not in config.CONVERT_FORMATS:
            return jsonify(error=f"Invalid format '{fmt}'. Must be one of {sorted(config.CONVERT_FORMATS)}"), 400

    elif operation == "compress":
        quality = (data.get("quality") or "balanced").lower()
        if quality not in config.COMPRESS_PRESETS:
            return jsonify(error=f"Invalid quality '{quality}'. Must be one of {sorted(config.COMPRESS_PRESETS)}"), 400

    elif operation == "pdf":
        page_size = (data.get("page_size") or "fit").lower()
        if page_size not in config.PDF_PAGE_SIZES:
            return jsonify(error=f"Invalid page size '{page_size}'. Must be one of {sorted(config.PDF_PAGE_SIZES)}"), 400

    # Update job configuration and enqueue
    db.update_job(
        job_id,
        operation=operation,
        format=fmt,
        quality=quality,
        page_size=page_size,
        status="QUEUED",
        progress=0,
        error=None,
    )
    worker.enqueue(job_id)
    return jsonify(ok=True, job_id=job_id)


@app.get("/api/jobs/<job_id>")
def job_status(job_id):
    """Return status and progress for polling."""
    job = db.get_job(job_id)
    if not job:
        return jsonify(error="Job not found."), 404
    return jsonify(_public_job(job))


@app.get("/api/jobs")
def jobs_list():
    """Return recent jobs."""
    return jsonify(jobs=[_public_job(j) for j in db.recent_jobs()])


@app.post("/api/jobs/clear")
def clear_jobs():
    """
    Clear COMPLETED and FAILED jobs from database.
    Fix: Active jobs (UPLOADED, QUEUED, PROCESSING) are retained.
    """
    count = db.clear_jobs()
    return jsonify(ok=True, cleared=count)


@app.get("/api/jobs/<job_id>/download")
def job_download(job_id):
    """Generate a pre-signed GET URL for downloading the processed result."""
    job = db.get_job(job_id)
    if not job or job["status"] != "COMPLETED" or not job["output_key"]:
        return jsonify(error="Processed file is not ready."), 404

    download_name = os.path.basename(job["output_key"])
    url = s3_utils.presigned_get_url(job["output_key"], download_name)
    return jsonify(download_url=url)


if __name__ == "__main__":
    # Local development server
    app.run(host="0.0.0.0", port=8000, debug=True)
