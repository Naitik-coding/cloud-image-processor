import io
import urllib.request
import json
import time
from PIL import Image

base_url = "http://15.207.54.1"
print(f"Testing live Cloud Image Processor at: {base_url}")

# 1. Generate a real 100x100 red PNG image
buf = io.BytesIO()
img = Image.new("RGB", (100, 100), (255, 60, 60))
img.save(buf, format="PNG")
real_png = buf.getvalue()

# 2. Request presigned upload URL
req = urllib.request.Request(
    f"{base_url}/api/upload-url",
    data=json.dumps({"filename": "sample_red.png", "content_type": "image/png", "size": len(real_png)}).encode("utf-8"),
    headers={"Content-Type": "application/json"}
)
res = json.loads(urllib.request.urlopen(req).read().decode("utf-8"))
job_id = res["job_id"]
upload_url = res["upload_url"]
print(f"1. Pre-signed S3 Upload URL generated for job: {job_id}")

# 3. Upload directly to S3 via pre-signed URL
put_req = urllib.request.Request(upload_url, data=real_png, headers={"Content-Type": "image/png"}, method="PUT")
with urllib.request.urlopen(put_req) as resp:
    print(f"2. Uploaded {len(real_png)} bytes directly to S3. HTTP Status: {resp.status}")

# 4. Start job (enqueues in SQS)
start_req = urllib.request.Request(
    f"{base_url}/api/jobs/{job_id}/start",
    data=json.dumps({"operation": "convert", "format": "jpg"}).encode("utf-8"),
    headers={"Content-Type": "application/json"}
)
start_res = json.loads(urllib.request.urlopen(start_req).read().decode("utf-8"))
print(f"3. Job enqueued to Amazon SQS: {start_res}")

# 5. Poll status until completed
for i in range(15):
    time.sleep(1.5)
    status_res = json.loads(urllib.request.urlopen(f"{base_url}/api/jobs/{job_id}").read().decode("utf-8"))
    st = status_res.get("status")
    prog = status_res.get("progress")
    print(f"   Poll {i+1}: status={st} progress={prog}%")
    if st == "COMPLETED":
        took = status_res.get("took_seconds")
        out_size = status_res.get("output_size")
        print(f"\n4. SQS Worker processed job in {took}s! Output size: {out_size} bytes")
        dl_res = json.loads(urllib.request.urlopen(f"{base_url}/api/jobs/{job_id}/download").read().decode("utf-8"))
        print(f"5. Pre-signed S3 Download URL: {dl_res.get('download_url')[:80]}...")
        print("\n=======================================================")
        print(" VERIFIED: EC2 + SQS + S3 FULL PIPELINE IS OPERATIONAL ")
        print("=======================================================")
        break
    elif st == "FAILED":
        print(f"FAILED: {status_res.get('error')}")
        break
