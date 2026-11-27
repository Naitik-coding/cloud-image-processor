# Viva Questions & Answers (Cloud Computing Lab)

Clear, precise answers to the 20 most frequent questions an examiner will ask about this cloud project.

---

### 1. What does this system do in one sentence?
A user uploads an image directly to **AWS S3**, a background worker on an **EC2** instance processes it using **Pillow** via an **SQS** queue, and the user downloads the result directly from S3 using a pre-signed URL while watching live status.

---

### 2. What are the three tools provided by the application?
1. **Convert format**: Converts images between JPG, PNG, WebP, BMP, TIFF, and GIF (compositing transparency onto solid white for JPG/BMP).
2. **Compress**: Shrinks file size using quality presets (High 85, Balanced 70, Small 50) while keeping the same format, with an ironclad guarantee to never return a file larger than the input.
3. **Convert to PDF**: Generates a single-page PDF with options for `Fit to image` or centered on a standard `A4` page at 150 DPI (1240 × 1754 px).

---

### 3. Why use Amazon S3 instead of saving uploaded files on the EC2 server disk?
- **Durability and Availability**: S3 offers 99.999999999% (11 9s) data durability, redundantly storing objects across multiple availability zones.
- **Offloading Server Compute/Disk**: Image bytes never consume EC2 EBS storage or server network bandwidth during upload/download.
- **Scalability**: S3 scales elastically to store petabytes without server disk capacity limits.

---

### 4. What is an S3 pre-signed URL and why is it used here?
A pre-signed URL is a cryptographically signed, time-limited URL that grants temporary permission to perform a specific action (`PUT` or `GET`) on a specific S3 object.
- **Security**: The S3 bucket remains completely private (`Block all public access = ON`).
- **Direct Transfers**: The client browser uploads and downloads directly to/from S3, so server CPU and memory are never consumed transferring image binaries.

---

### 5. Why do we use an IAM role instead of AWS access keys?
- **Security Best Practice**: An IAM role attached to the EC2 instance (instance profile) issues temporary, auto-rotating credentials via the AWS Security Token Service (STS).
- **Zero Key Leakage**: No secret access keys exist in code, configuration files, Git history, or on the server filesystem.
- **Portability**: Boto3 automatically uses the IAM role on EC2 and falls back to `aws configure` during local development without code modifications.

---

### 6. Why use Amazon SQS instead of an in-memory queue?
- **Durability across Restarts**: If the EC2 server or Flask application restarts, in-memory queues lose all pending jobs. SQS persists jobs in AWS managed storage until explicitly deleted.
- **Loose Coupling**: SQS completely decouples the web tier (which accepts requests) from the worker tier (which processes images).

---

### 7. Did you choose an SQS Standard or FIFO queue, and why?
An **SQS Standard Queue**.
- Image processing jobs are independent of each other; strict arrival ordering is unnecessary.
- Standard queues provide nearly unlimited throughput and cost less.
- The worker application code handles rare duplicate deliveries idempotently by checking the SQLite job status.

---

### 8. What is the SQS Visibility Timeout, and why did you set it to 300 seconds?
When a worker receives a message, SQS hides it from other consumers for the duration of the visibility timeout.
- We set it to **300 seconds (5 minutes)**. Because image processing takes 1–5 seconds, 300 seconds provides plenty of processing buffer.
- If the EC2 instance or worker process crashes during processing, SQS automatically makes the message visible again after 300 seconds so another worker can retry it.

---

### 9. What happens if the server crashes while an image is being processed?
Because the worker deletes the SQS message only **after** successful upload and completion, an in-flight job message is not deleted if the server crashes. After the 300s visibility timeout expires, SQS makes the job visible again, allowing the restarted worker to process it automatically.

---

### 10. Why is there only one worker thread processing one job at a time?
Image manipulation (especially compression and format conversion) can cause temporary spikes in CPU and RAM usage. On a cost-effective small EC2 instance (`t3.small`), processing one job at a time prevents CPU throttling, out-of-memory (OOM) crashes, and keeps the web interface responsive.

---

### 11. How does the live progress bar work?
The worker writes milestone progress percentages to the SQLite database during processing:
- `10%`: Download started from S3.
- `40%`: Download complete; image opened and validated.
- `80%`: Pillow operation complete; uploading result to S3.
- `100%`: Upload complete; status set to `COMPLETED`.
The browser polls `/api/jobs/<id>` every 2 seconds to update the UI progress bar.

---

### 12. How does image compression work for JPEG, WebP, and PNG?
- **JPEG**: Uses discrete cosine transform (DCT) lossy compression with configurable quality factors (`quality=q, optimize=True, progressive=True`).
- **WebP**: Uses predictive coding and entropy compression (`method=6`).
- **PNG**: PNG is inherently lossless. For "Balanced" and "Small" presets, we apply **adaptive palette quantization** (`Image.quantize(colors=256)`) to reduce color depth to an 8-bit palette, producing significant file size reductions while retaining visual clarity.

---

### 13. What is the "guaranteed non-expansion" rule for compression?
Sometimes compressing an already highly compressed image can result in a larger file due to compression metadata or re-quantization. The application checks the resulting file size against the input file size. If `output_size >= input_size`, the original bytes are returned unchanged and the user is informed that the image was "Already optimised".

---

### 14. Why must transparent images (RGBA) be composited on white when converting to JPG or BMP?
JPEG and BMP formats do not support alpha (transparency) channels. If an RGBA image is converted directly to RGB without compositing, transparent pixels can appear black or corrupted. Our `remove_alpha_channel` function composites the transparent layer over a pure white background (`(255, 255, 255)`) before saving.

---

### 15. How do you defend against malicious files or "Decompression Bombs"?
1. **Size Limit**: Enforced at 25 MB on both client and server before processing.
2. **Extension Whitelisting**: Strictly restricts uploads to `jpg, jpeg, png, webp, bmp, tiff, tif, gif`.
3. **Decompression Bomb Protection**: We configure `Image.MAX_IMAGE_PIXELS = 100_000_000` (~100 megapixels) to block ZIP bomb / decompression bomb DOS attacks.
4. **Filename Sanitization**: Strip directory traversal paths and restrict characters to `[A-Za-z0-9._-]`.

---

### 16. Why use Nginx in front of Gunicorn?
- **Reverse Proxy**: Nginx binds to public port 80 and securely forwards requests to gunicorn on port 8000.
- **Request Buffering & Protection**: Shields gunicorn from slow-client attacks and limits payload size via `client_max_body_size 10m`.
- **Production Standard**: Nginx provides robust connection handling and request logging.

---

### 17. Why run Gunicorn with `--workers 1 --threads 4`?
- **1 Worker Process**: Ensures all requests share the same local SQLite write lock, in-memory queue fallback, and single worker thread.
- **4 Threads**: Allows the Flask web API to handle concurrent status polling and upload requests while an image is being processed.

---

### 18. How do you control AWS costs for this lab project?
1. **S3 Lifecycle Rule**: Auto-expires and permanently deletes objects after 1 day.
2. **Instance Sizing**: Uses `t3.small` (costing ~$0.02 per hour).
3. **Automated Teardown**: `deploy/aws_teardown.sh` deletes all instances, queues, buckets, and roles in one command after the demo.
4. **CloudWatch Budget Alert**: Notifies if spending exceeds the monthly threshold.

---

### 19. How would you scale this architecture to handle 50,000 images per hour?
1. **Stateless Web Tier**: Run multiple Flask web instances behind an AWS Application Load Balancer (ALB).
2. **Auto Scaling Worker Fleet**: Run workers in an EC2 Auto Scaling Group or AWS Fargate (ECS) container tasks, scaling up based on SQS queue depth (`ApproximateNumberOfMessagesVisible`).
3. **Amazon DynamoDB**: Replace the local SQLite database with DynamoDB for distributed, multi-region job status tracking.

---

### 20. What specific flaws in the reference video transcoder did you identify and fix?
1. **Duplicate Processing**: The reference worker only skipped `COMPLETED` jobs. Our worker also skips jobs that are `PROCESSING` or `FAILED`, and reduces the visibility timeout from 900s to 300s.
2. **Unsafe Clear Endpoint**: The reference `/api/jobs/clear` wiped all rows (including active ones). Our implementation deletes **only `COMPLETED` and `FAILED`** jobs.
3. **Start Route Validation**: The reference had no state check or S3 file verification. Our `/start` validates input state (`UPLOADED` or `FAILED`), verifies file existence in S3 using `head_object`, and validates all operation parameters against whitelists.
4. **Functional Retry**: The reference "Retry" button merely reloaded the webpage (`location.reload()`). Our Retry re-triggers `/start` for failed jobs and resumes polling.
5. **Debug Reloader Guard**: Guarded worker startup with `WERKZEUG_RUN_MAIN` so the worker thread doesn't start twice in debug mode.
