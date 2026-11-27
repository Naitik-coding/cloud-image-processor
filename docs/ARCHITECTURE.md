# Architecture

## 1. Current Architecture (What We Built)

The Cloud Image Processor decouples the web tier from image processing using an asynchronous message queue. Large binary image bytes **never pass through the Flask web server**; instead, the browser transfers files directly to and from **AWS S3** using pre-signed URLs.

```mermaid
flowchart LR
    U["User's Browser"]
    subgraph AWS["AWS Cloud (Region: ap-southeast-2)"]
      direction LR
      S3I[("S3 Bucket<br/>input/")]
      Q[["SQS Standard Queue<br/>imageproc-jobs"]]
      EC2["EC2 Instance (t3.small)<br/>Nginx (port 80)<br/>gunicorn (1 worker, 4 threads)<br/>Flask API + Pillow Worker Thread"]
      S3O[("S3 Bucket<br/>output/")]
    end

    U -- "1. Request pre-signed PUT URL" --> EC2
    U -- "2. PUT image bytes directly" --> S3I
    U -- "3. POST /start (operation & options)" --> EC2
    EC2 -- "4. Enqueue job_id" --> Q
    Q -- "5. Long-poll receive" --> EC2
    EC2 -- "6. Download input image" --> S3I
    EC2 -- "7. Pillow Image Operation" --> EC2
    EC2 -- "8. Upload processed result" --> S3O
    EC2 -- "9. Delete SQS message" --> Q
    U -- "10. Poll status every 2s" --> EC2
    U -- "11. GET result via pre-signed URL" --> S3O
```

### Architectural Highlights

1. **Direct-to-S3 Transfers (Pre-signed URLs)**:
   - When a user uploads a 25 MB image, the browser requests a pre-signed S3 PUT URL from Flask (`/api/upload-url`).
   - The browser uploads the bytes directly to S3 via HTTP PUT with progress tracking.
   - Flask never buffers or touches image bytes on upload or download. This keeps server memory, bandwidth, and CPU minimal.
2. **Decoupled Job Queue (SQS Standard)**:
   - Web routes are lightweight and return instantly (<50 ms). The `/start` route verifies the file in S3, records options in SQLite, and drops a small JSON message (`{"job_id": "..."}`) into Amazon SQS.
   - If the server reboots or encounters traffic bursts, jobs remain safely buffered in the SQS queue.
3. **Single Serialized Worker Thread**:
   - Inside the gunicorn process, one dedicated background daemon thread pulls jobs from SQS using long-polling (`WaitTimeSeconds=20`).
   - The worker executes Pillow operations **one at a time**, preventing CPU and memory contention on small instances.
   - If `QUEUE_URL` is unconfigured (local laptop development), the worker transparently falls back to an in-memory Python `queue.Queue`.
4. **Keyless Least-Privilege IAM Access**:
   - The EC2 instance accesses S3 and SQS via an **IAM role instance profile**.
   - No AWS access keys or secrets exist anywhere in code, Git history, `.env`, or on the server filesystem.
   - Boto3 retrieves temporary, automatically rotated STS credentials via the instance metadata service.
5. **Nginx Reverse Proxy & Gunicorn**:
   - Nginx handles incoming HTTP traffic on port 80, buffering requests, terminating slow connections, and forwarding to gunicorn on `127.0.0.1:8000`.
   - Gunicorn runs with `--workers 1 --threads 4`: 1 worker process ensures a single unified in-memory queue fallback and SQLite lock, while 4 threads keep the web API responsive while a job is running.

---

## 2. Future Production Architecture (Scaling to Millions of Images)

For high-volume production with hundreds or thousands of concurrent image processing requests, the architecture evolves naturally because the queue-based decoupling is already in place.

```mermaid
flowchart LR
    U["User's Browser"]
    S3I[("S3 input/")]
    ALB["Application Load Balancer (ALB)"]
    subgraph WebFleet["Web Tier (Auto Scaling Group)"]
      W1["Flask Web Server 1"]
      W2["Flask Web Server 2"]
    end
    Q[["Amazon SQS Queue"]]
    subgraph WorkerFleet["Worker Fleet (Auto Scaling Group)"]
      WK1["Pillow Worker 1"]
      WK2["Pillow Worker 2"]
      WK3["Pillow Worker N..."]
    end
    S3O[("S3 output/")]
    DDB[("Amazon DynamoDB<br/>Job Status Store")]

    U -- "Direct Upload (Pre-signed PUT)" --> S3I
    U -- "API Requests" --> ALB --> WebFleet
    WebFleet -- "Enqueue Job" --> Q
    Q --> WorkerFleet
    WorkerFleet -- "Read Input" --> S3I
    WorkerFleet -- "Pillow Processing" --> WorkerFleet
    WorkerFleet -- "Write Output" --> S3O
    WorkerFleet -- "Update Status" --> DDB
    WebFleet -- "Read Status" --> DDB
    U -- "Direct Download (Pre-signed GET)" --> S3O
```

### Migration Path:
1. **Stateless Web Fleet**: Web servers run behind an Application Load Balancer (ALB) and scale horizontally based on request count.
2. **Auto Scaling Worker Fleet**: A separate Auto Scaling group of compute-optimized worker instances (or AWS Fargate ECS tasks) scales up and down based on the `ApproximateNumberOfMessagesVisible` CloudWatch metric from SQS.
3. **Managed Distributed Database (DynamoDB)**: SQLite is replaced with Amazon DynamoDB so multiple distributed web and worker nodes can read and write job statuses concurrently with single-digit millisecond latency.
4. **Event-Driven Processing**: S3 bucket notification events can push messages directly into SQS when uploads complete, eliminating the manual `/start` call.
