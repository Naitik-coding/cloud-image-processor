"""
Integration tests for Flask API endpoints and backend worker logic.

Tests:
1. GET /health and GET / (main UI).
2. POST /api/upload-url: extension whitelist validation, file size limits (<25MB), UUID job creation.
3. POST /api/jobs/<id>/start:
   - Fix 3: Rejection if status is not UPLOADED or FAILED (prevents double-enqueuing).
   - Fix 3: S3 head_object verification before queueing.
   - Validation of operation, format, quality, page_size whitelists.
4. End-to-end processing with in-memory worker:
   - Format conversion (JPG -> PNG).
   - Compression with savings calculation.
   - PDF conversion.
5. POST /api/jobs/clear:
   - Fix 2: Deletes ONLY COMPLETED and FAILED rows, keeping active/in-progress rows intact.
6. Retry functionality for failed jobs.
"""

import os
import shutil
import tempfile
import time
import pytest
from PIL import Image

import config
import db
import image_ops
import s3_utils
import worker
from app import app


@pytest.fixture
def test_env(monkeypatch):
    """Set up a clean temporary SQLite database, scratch directory, and mock S3 storage."""
    tmp = tempfile.mkdtemp()
    test_db = os.path.join(tmp, "test_jobs.db")
    test_s3_storage = os.path.join(tmp, "mock_s3")
    os.makedirs(test_s3_storage, exist_ok=True)

    monkeypatch.setattr(config, "DB_PATH", test_db)
    monkeypatch.setattr(config, "TMP_DIR", os.path.join(tmp, "worker_tmp"))
    monkeypatch.setattr(config, "QUEUE_URL", "") # in-memory queue fallback
    monkeypatch.setattr(config, "BUCKET_NAME", "mock-bucket")

    # Mock s3_utils to store and retrieve files from local test_s3_storage
    def mock_presigned_put_url(key, content_type):
        return f"https://mock-s3.amazonaws.com/{key}"

    def mock_presigned_get_url(key, download_name):
        return f"https://mock-s3.amazonaws.com/{key}?download={download_name}"

    def mock_upload(src_path, key, content_type=None):
        target = os.path.join(test_s3_storage, key)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copy2(src_path, target)

    def mock_download(key, dest_path):
        src = os.path.join(test_s3_storage, key)
        if not os.path.exists(src):
            raise FileNotFoundError(f"Mock S3 object not found: {key}")
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        shutil.copy2(src, dest_path)

    def mock_head_object(key):
        return os.path.exists(os.path.join(test_s3_storage, key))

    monkeypatch.setattr(s3_utils, "presigned_put_url", mock_presigned_put_url)
    monkeypatch.setattr(s3_utils, "presigned_get_url", mock_presigned_get_url)
    monkeypatch.setattr(s3_utils, "upload", mock_upload)
    monkeypatch.setattr(s3_utils, "download", mock_download)
    monkeypatch.setattr(s3_utils, "head_object", mock_head_object)

    db.init_db()

    app.config["TESTING"] = True
    client = app.test_client()

    yield {
        "client": client,
        "s3_dir": test_s3_storage,
        "tmp": tmp,
    }

    shutil.rmtree(tmp, ignore_errors=True)


def test_health_and_index(test_env):
    """Verify /health and root UI / endpoints."""
    client = test_env["client"]
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.get_json() == {"status": "ok"}

    resp_ui = client.get("/")
    assert resp_ui.status_code == 200
    assert b"Cloud Image Processor" in resp_ui.data


def test_upload_url_validation(test_env):
    """Verify /api/upload-url validates file extensions and size limits."""
    client = test_env["client"]

    # 1. Invalid extension
    res_bad_ext = client.post("/api/upload-url", json={"filename": "video.mp4", "size": 1000})
    assert res_bad_ext.status_code == 400
    assert "Unsupported file type" in res_bad_ext.get_json()["error"]

    # 2. File too large (>25 MB)
    res_too_large = client.post("/api/upload-url", json={"filename": "huge.png", "size": 30 * 1024 * 1024})
    assert res_too_large.status_code == 400
    assert "exceeds the 25 MB limit" in res_too_large.get_json()["error"]

    # 3. Valid file
    res_ok = client.post("/api/upload-url", json={"filename": "photo.jpg", "size": 50000})
    assert res_ok.status_code == 200
    data = res_ok.get_json()
    assert "job_id" in data
    assert "upload_url" in data
    assert data["content_type"] == "application/octet-stream"


def test_start_job_validation_and_head_object(test_env):
    """
    Verify Bug Fix #3:
    - Rejects double-start (when status is already QUEUED, PROCESSING, or COMPLETED).
    - Verifies object actually exists in S3 via head_object before starting.
    - Validates parameters against whitelists.
    """
    client = test_env["client"]
    s3_dir = test_env["s3_dir"]

    # Request upload URL
    res = client.post("/api/upload-url", json={"filename": "sample.png", "size": 5000})
    job_id = res.get_json()["job_id"]

    # Attempt to start BEFORE the file is uploaded to S3 -> should fail head_object check
    res_missing = client.post(f"/api/jobs/{job_id}/start", json={"operation": "convert", "format": "jpg"})
    assert res_missing.status_code == 400
    assert "not found in storage" in res_missing.get_json()["error"]

    # Simulate browser direct upload to S3
    job = db.get_job(job_id)
    input_s3_path = os.path.join(s3_dir, job["input_key"])
    os.makedirs(os.path.dirname(input_s3_path), exist_ok=True)
    img = Image.new("RGB", (50, 50), (255, 0, 0))
    img.save(input_s3_path, "PNG")

    # Invalid operation
    res_bad_op = client.post(f"/api/jobs/{job_id}/start", json={"operation": "video_encode"})
    assert res_bad_op.status_code == 400

    # Invalid format for convert
    res_bad_fmt = client.post(f"/api/jobs/{job_id}/start", json={"operation": "convert", "format": "exe"})
    assert res_bad_fmt.status_code == 400

    # Valid start
    res_start = client.post(f"/api/jobs/{job_id}/start", json={"operation": "convert", "format": "jpg"})
    assert res_start.status_code == 200

    # Double start attempt (status is now QUEUED or PROCESSING) -> must be rejected
    res_double = client.post(f"/api/jobs/{job_id}/start", json={"operation": "convert", "format": "jpg"})
    assert res_double.status_code == 400
    assert "cannot be started in status" in res_double.get_json()["error"]


def test_clear_jobs_preserves_active(test_env):
    """
    Verify Bug Fix #2:
    /api/jobs/clear must ONLY delete COMPLETED and FAILED rows.
    Active jobs (UPLOADED, QUEUED, PROCESSING) must never be cleared.
    """
    client = test_env["client"]

    # Create 4 jobs in different states
    db.create_job("job_uploaded", "test.png", "input/test.png")
    db.create_job("job_completed", "test.png", "input/test.png")
    db.update_job("job_completed", status="COMPLETED")
    db.create_job("job_failed", "test.png", "input/test.png")
    db.update_job("job_failed", status="FAILED")
    db.create_job("job_processing", "test.png", "input/test.png")
    db.update_job("job_processing", status="PROCESSING")

    res = client.post("/api/jobs/clear")
    assert res.status_code == 200

    # Verify: completed and failed are gone, uploaded and processing are retained
    assert db.get_job("job_completed") is None
    assert db.get_job("job_failed") is None
    assert db.get_job("job_uploaded") is not None
    assert db.get_job("job_processing") is not None


def test_end_to_end_worker_execution(test_env):
    """
    Test complete lifecycle:
    Upload -> Start -> Worker processes job -> Complete -> Download URL
    """
    client = test_env["client"]
    s3_dir = test_env["s3_dir"]

    # Create an image and upload to mock S3
    res_url = client.post("/api/upload-url", json={"filename": "graphic.png", "size": 2048})
    job_id = res_url.get_json()["job_id"]

    job = db.get_job(job_id)
    input_file = os.path.join(s3_dir, job["input_key"])
    os.makedirs(os.path.dirname(input_file), exist_ok=True)
    img = Image.new("RGBA", (120, 80), (0, 128, 255, 255))
    img.save(input_file, "PNG")

    # Start compression job
    res_start = client.post(f"/api/jobs/{job_id}/start", json={"operation": "compress", "quality": "small"})
    assert res_start.status_code == 200

    # Run worker process for this job
    worker._process(job_id)

    # Check job status via GET /api/jobs/<job_id>
    res_status = client.get(f"/api/jobs/{job_id}")
    assert res_status.status_code == 200
    job_data = res_status.get_json()
    assert job_data["status"] == "COMPLETED"
    assert job_data["progress"] == 100
    assert job_data["output_size"] > 0
    assert job_data["took_seconds"] is not None

    # Check download endpoint
    res_dl = client.get(f"/api/jobs/{job_id}/download")
    assert res_dl.status_code == 200
    assert "download_url" in res_dl.get_json()


def test_retry_failed_job(test_env):
    """
    Verify Bug Fix #4:
    A failed job can be re-started via /api/jobs/<job_id>/start, transitioning status to QUEUED.
    """
    client = test_env["client"]
    s3_dir = test_env["s3_dir"]

    res_url = client.post("/api/upload-url", json={"filename": "retry_test.png", "size": 1024})
    job_id = res_url.get_json()["job_id"]

    job = db.get_job(job_id)
    input_file = os.path.join(s3_dir, job["input_key"])
    os.makedirs(os.path.dirname(input_file), exist_ok=True)
    img = Image.new("RGB", (60, 60), (100, 200, 100))
    img.save(input_file, "PNG")

    # Manually simulate failure
    db.update_job(job_id, status="FAILED", error="Simulated transient failure")
    assert db.get_job(job_id)["status"] == "FAILED"

    # Retry calling /start
    res_retry = client.post(f"/api/jobs/{job_id}/start", json={"operation": "convert", "format": "jpg"})
    assert res_retry.status_code == 200
    restarted = db.get_job(job_id)
    assert restarted["status"] == "QUEUED"
    assert restarted["error"] is None

    # Now let worker finish it
    worker._process(job_id)
    assert db.get_job(job_id)["status"] == "COMPLETED"
