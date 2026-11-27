"""
Central configuration for the Cloud Image Processor.

All settings are read from environment variables or safe defaults.
No AWS credentials are stored here or anywhere in the code;
boto3 uses the IAM role attached to EC2 or default local CLI configuration.
"""

import os
from dotenv import load_dotenv

# Load key=value pairs from a local .env file if present
load_dotenv()

# --- AWS Configuration -------------------------------------------------
# Consistent default region across scripts, configs, and documentation
AWS_REGION = os.getenv("AWS_REGION", "ap-south-1")
BUCKET_NAME = os.getenv("BUCKET_NAME", "")
QUEUE_URL = os.getenv("QUEUE_URL", "")

# SQS Queue Settings:
# Long-poll up to 20 seconds to reduce empty API calls and costs
SQS_WAIT_SECONDS = 20
# Visibility timeout of 300 seconds (5 min) is ideal for image operations (which take < 5s)
# If the EC2 instance or worker crashes mid-job, SQS will re-deliver the job after 300s.
SQS_VISIBILITY_TIMEOUT = 300

# --- Upload Limits & Rules ---------------------------------------------
MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB max limit
ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "webp", "bmp", "tiff", "tif", "gif"}

# --- Tool Operations & Options Whitelists ------------------------------
OPERATIONS = {"convert", "compress", "pdf"}
CONVERT_FORMATS = {"jpg", "png", "webp", "bmp", "tiff", "gif"}
COMPRESS_PRESETS = {"high", "balanced", "small"}
PDF_PAGE_SIZES = {"fit", "a4"}

# Pre-signed URL expiration lifetimes
PRESIGN_PUT_EXPIRY = 60 * 60  # 1 hour to upload the file to S3
PRESIGN_GET_EXPIRY = 15 * 60  # 15 minutes to download processed result

# --- Storage & Database ------------------------------------------------
RECENT_JOBS_LIMIT = 20
DB_PATH = os.getenv("DB_PATH", os.path.join(os.path.dirname(__file__), "jobs.db"))

# Scratch directory for Pillow processing
DEFAULT_TMP = "/tmp/imageproc" if os.name != "nt" else os.path.join(os.path.dirname(__file__), "tmp")
TMP_DIR = os.getenv("TMP_DIR", DEFAULT_TMP)
