# Cloud Image Processor

Upload an image → it is stored in **AWS S3** → a single **EC2** server processes it using **Pillow** → the result is uploaded to S3 → you download it with a pre-signed URL, monitoring live progress the entire time.

```
User  →  S3 (input/)  →  SQS queue  →  EC2 running Pillow worker  →  S3 (output/)  →  User
```

Built for a cloud computing lab: clean, simple, fully commented, and structured to demonstrate scalable AWS distributed architecture (S3 + SQS + EC2 + IAM).

---

## Exactly Three Tools (No extra bloat)

1. **Convert format**: Convert between JPG, PNG, WebP, BMP, TIFF, GIF.
   - Transparent RGBA/LA/P images are composited on a solid white background when converting to JPG or BMP (which have no alpha channel).
   - High-quality optimized defaults: JPG quality 92 (optimize=True), WebP quality 90, PNG optimize=True.
2. **Compress**: Shrink file size while preserving the original image format.
   - Presets: **High quality (85)** / **Balanced (70)** / **Small file (50)**.
   - JPG: quality preset, optimize=True, progressive=True.
   - WebP: quality preset, method=6.
   - PNG: optimize=True, plus palette quantization to 256 colors on Balanced/Small.
   - **Guaranteed non-expansion**: If compressed output is equal to or larger than input, the original bytes are returned unchanged and tagged as "Already optimised".
   - Shows size saved (e.g., "Saved 63%") in the UI.
3. **Convert to PDF**: Single image → single-page PDF.
   - **Fit to image**: PDF page dimensions equal the exact image size.
   - **A4**: Image is scaled with aspect ratio preserved and centered with margins on an A4 page at 150 DPI (1240 × 1754 px).
   - Automatically converts to RGB (Pillow PDF does not accept RGBA).

---

## Project Structure

```
image-processor/
├── app.py                # Flask routes + JSON API + startup wiring
├── worker.py             # Background daemon thread: long-polls SQS, runs Pillow
├── image_ops.py          # Pure functions for convert, compress, and to_pdf (unit-testable)
├── s3_utils.py           # Regional S3 client, pre-signed PUT & GET URLs, upload/download
├── sqs_utils.py          # SQS client: send, long-poll receive, delete
├── db.py                 # SQLite job store with thread-safe locking
├── config.py             # Configuration loaded from environment variables
├── templates/index.html  # Responsive single-page UI matching reference styling
├── static/
│   ├── app.js            # Client-side state, direct S3 upload, polling, retry, history
│   └── style.css         # Modern card layout, Inter font, violet/indigo accent
├── tests/
│   ├── test_image_ops.py # Unit tests for format conversions, EXIF, transparency, compression
│   └── test_api.py       # Integration tests for Flask endpoints and worker execution
├── requirements.txt      # Pinned dependencies (Flask, boto3, gunicorn, python-dotenv, Pillow)
├── .env.example          # Template for AWS_REGION, BUCKET_NAME, QUEUE_URL
├── .gitignore            # Ignores .env, *.pem, jobs.db, __pycache__, venv
├── deploy/
│   ├── setup.sh          # Server setup: python3-venv, pip, nginx, systemd (NO ffmpeg)
│   ├── imageproc.service # Systemd unit configuration
│   ├── nginx.conf        # Nginx reverse proxy configuration (10m client_max_body_size)
│   ├── aws_provision.sh  # One-command AWS provisioner
│   ├── aws_teardown.sh   # Clean teardown script to delete all AWS resources
│   ├── finish_deploy.sh  # Fast code-only redeploy script
│   └── diagnose.sh       # S3 CORS and live service verification
└── docs/
    ├── README.md         # Lab summary and usage guide (this file)
    ├── DEPLOYMENT.md     # Step-by-step AWS Console walkthrough
    ├── DEPLOY_AUTO.md    # Automated script deployment guide
    ├── ARCHITECTURE.md   # Architectural diagrams (current EC2 + future Auto Scaling)
    └── VIVA_QA.md        # 20 examiner viva questions and clear answers
```

---

## Run Locally on Your Laptop

You can test the complete app locally without AWS credentials. When `QUEUE_URL` is blank, the worker automatically falls back to an internal in-memory queue.

```bash
# 1. Create and activate Python virtual environment
python3 -m venv venv
source venv/bin/activate  # On Windows: .\venv\Scripts\activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Create .env file
cp .env.example .env

# 4. Run tests
pytest -v tests/

# 5. Start development server
python app.py
```
Open **http://localhost:8000** in your browser.

---

## Deploy to AWS

### Automated Deployment (Recommended)
Configure your AWS credentials locally once with `aws configure` (Region: `ap-southeast-2`), then run:
```bash
bash deploy/aws_provision.sh
```
The script provisions the private S3 bucket, SQS queue, IAM role/instance profile, security group, SSH key pair, and launches an EC2 `t3.small` instance running Ubuntu 24.04 LTS, deploying the application automatically.

When finished, tear down everything to avoid charges:
```bash
bash deploy/aws_teardown.sh
```

For manual step-by-step console deployment instructions, see `docs/DEPLOYMENT.md`.

---

## Cost Control Notes

1. **S3 Lifecycle Rule**: Automatically expires and deletes uploaded and processed images after **1 day**.
2. **EC2 Sizing**: Uses a lightweight `t3.small` instance (~$0.02/hr), keeping compute costs minimal.
3. **IAM Role (Keyless)**: Uses an instance profile attached to the EC2 instance; credentials are auto-rotated by AWS STS without storing keys anywhere.
4. **Immediate Teardown**: Running `bash deploy/aws_teardown.sh` terminates the instance and deletes all resources when your demo/lab evaluation is complete.
