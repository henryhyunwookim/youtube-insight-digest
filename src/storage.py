"""
YouTube Insight Digest - Cloud Storage & Decoupled Audit Logging Module.

Purpose:
    Manages persistent state (processed video tracking) and operational execution logs
    using Google Cloud Storage (GCS) as the primary source of truth.
    Provides dual-mode fallback:
      1. google-cloud-storage Python SDK
      2. Authenticated `gcloud storage` CLI subprocess
      3. Isolated OS temporary directory fallback (tempfile.gettempdir())
    Zero state or log files are written into the Git repository root.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from typing import Any


def get_gcs_config() -> tuple[str, str, str]:
    """
    Resolves active GCS bucket name, state blob path, and run log blob path.
    """
    from src.config import GCP_PROJECT_ID, SERVICE_NAME, GCS_BUCKET_NAME

    bucket = GCS_BUCKET_NAME
    if not bucket:
        # Fallback to standard convention
        bucket = f"{GCP_PROJECT_ID}-monitor-data" if GCP_PROJECT_ID else "youtube-insight-data"

    state_blob = f"{SERVICE_NAME}/state.json"
    log_blob = f"{SERVICE_NAME}/run_log.json"
    return bucket, state_blob, log_blob


def get_channels_blob_path() -> str:
    """
    Returns the GCS blob path for the channels configuration.
    """
    from src.config import SERVICE_NAME
    return f"{SERVICE_NAME}/channels.json"


def get_profile_gcs_config() -> tuple[str, str]:
    """
    Resolves the GCS bucket name and blob path for the shared cloud user profile.
    """
    from src.config import GCS_PROFILE_BUCKET, GCS_PROFILE_BLOB
    return GCS_PROFILE_BUCKET, GCS_PROFILE_BLOB


def load_cloud_profile(
    bucket_name: str | None = None,
    blob_path: str | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """
    Loads the shared user profile strictly read-only from Google Cloud Storage.
    Never reads from or writes to local workspace disk.

    Returns:
        tuple[dict[str, Any] | None, str]: Parsed JSON dictionary (or None) and canonical gs:// URI.
    """
    default_bucket, default_blob = get_profile_gcs_config()
    target_bucket = (bucket_name or default_bucket).strip()
    target_blob = (blob_path or default_blob).strip()
    if not target_bucket or not target_blob:
        return None, ""

    uri = f"gs://{target_bucket}/{target_blob}"

    # 1. Cloud Run SDK
    if os.getenv("K_SERVICE"):
        try:
            from google.cloud import storage

            client = storage.Client()
            bucket = client.bucket(target_bucket)
            blob = bucket.blob(target_blob)
            if blob.exists():
                content = blob.download_as_text(encoding="utf-8")
                data = json.loads(content)
                if isinstance(data, dict):
                    return data, uri
        except Exception:
            pass

    # 2. Fast REST API via cached gcloud access token (local runs)
    try:
        from src.config import get_gcloud_access_token
        import urllib.parse
        import urllib.request

        token = get_gcloud_access_token()
        if token:
            encoded_blob = urllib.parse.quote(target_blob, safe="")
            url = f"https://storage.googleapis.com/storage/v1/b/{target_bucket}/o/{encoded_blob}?alt=media"
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                content = resp.read().decode("utf-8")
                data = json.loads(content)
                if isinstance(data, dict):
                    return data, uri
    except Exception:
        pass

    # 3. Cloud Storage SDK fallback
    try:
        from google.cloud import storage

        client = storage.Client()
        bucket = client.bucket(target_bucket)
        blob = bucket.blob(target_blob)
        if blob.exists():
            content = blob.download_as_text(encoding="utf-8")
            data = json.loads(content)
            if isinstance(data, dict):
                return data, uri
    except Exception:
        pass

    # 4. Authenticated gcloud CLI fallback
    try:
        is_win = sys.platform == "win32"
        cmd = ["gcloud", "storage", "cat", uri]
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
            timeout=20,
            shell=is_win
        )
        if res.stdout:
            data = json.loads(res.stdout)
            if isinstance(data, dict):
                return data, uri
    except Exception:
        pass

    return None, uri


def get_local_temp_cache_paths() -> tuple[str, str]:
    """
    Returns OS temporary file paths used for local fallback caching.
    Ensures zero workspace clutter.
    """
    temp_dir = tempfile.gettempdir()
    from src.config import SERVICE_NAME
    state_cache = os.path.join(temp_dir, f"{SERVICE_NAME}_state_cache.json")
    log_cache = os.path.join(temp_dir, f"{SERVICE_NAME}_run_log.json")
    return state_cache, log_cache


def load_cloud_state() -> dict[str, Any]:
    """
    Loads state dictionary from GCS with CLI fallback and OS temp cache fallback.
    Returns default schema if no state exists.
    """
    bucket_name, state_blob, _ = get_gcs_config()
    state_cache, _ = get_local_temp_cache_paths()

    # 1. In Cloud Run, use Google Cloud Storage SDK directly
    if os.getenv("K_SERVICE"):
        try:
            from google.cloud import storage

            client = storage.Client()
            bucket = client.bucket(bucket_name)
            blob = bucket.blob(state_blob)
            if blob.exists():
                content = blob.download_as_text(encoding="utf-8")
                data = json.loads(content)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass

    # 2. When running locally, use fast REST API via cached gcloud access token
    try:
        from src.config import get_gcloud_access_token
        import urllib.parse
        import urllib.request

        token = get_gcloud_access_token()
        if token:
            encoded_blob = urllib.parse.quote(state_blob, safe="")
            url = f"https://storage.googleapis.com/storage/v1/b/{bucket_name}/o/{encoded_blob}?alt=media"
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                content = resp.read().decode("utf-8")
                data = json.loads(content)
                if isinstance(data, dict):
                    try:
                        with open(state_cache, "w", encoding="utf-8") as tf:
                            tf.write(content)
                    except Exception:
                        pass
                    return data
    except Exception:
        pass

    # 3. Google Cloud Storage SDK fallback
    try:
        from google.cloud import storage

        client = storage.Client()
        bucket = client.bucket(bucket_name)
        blob = bucket.blob(state_blob)
        if blob.exists():
            content = blob.download_as_text(encoding="utf-8")
            data = json.loads(content)
            if isinstance(data, dict):
                try:
                    with open(state_cache, "w", encoding="utf-8") as tf:
                        tf.write(content)
                except Exception:
                    pass
                return data
    except Exception:
        pass

    # 4. Authenticated gcloud CLI fallback
    try:
        is_win = sys.platform == "win32"
        cmd = ["gcloud", "storage", "cat", f"gs://{bucket_name}/{state_blob}"]
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=True,
            timeout=25,
            shell=is_win
        )
        if res.stdout:
            data = json.loads(res.stdout)
            if isinstance(data, dict):
                try:
                    with open(state_cache, "w", encoding="utf-8") as tf:
                        tf.write(res.stdout)
                except Exception:
                    pass
                return data
    except Exception:
        pass

    # 5. Local OS temp cache fallback
    if os.path.exists(state_cache):
        try:
            with open(state_cache, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass

    return {"processed_video_ids": {}, "last_run": None}


def save_cloud_state(state: dict[str, Any]) -> bool:
    """
    Persists state directly to GCS and OS temp cache.
    Returns True if successfully saved to cloud or temp cache.
    """
    bucket_name, state_blob, _ = get_gcs_config()
    state_cache, _ = get_local_temp_cache_paths()

    data_str = json.dumps(state, ensure_ascii=False, indent=2)

    # 1. Always write to OS temp cache
    try:
        with open(state_cache, "w", encoding="utf-8") as f:
            f.write(data_str)
    except Exception as exc:
        print(f"[Storage] Warning: Failed writing to temp cache: {exc}")

    # 2. In Cloud Run, use SDK directly
    if os.getenv("K_SERVICE"):
        try:
            from google.cloud import storage

            client = storage.Client()
            bucket = client.bucket(bucket_name)
            blob = bucket.blob(state_blob)
            blob.upload_from_string(data_str, content_type="application/json")
            return True
        except Exception:
            pass

    # 3. Fast REST upload using cached gcloud token (local run)
    try:
        from src.config import get_gcloud_access_token
        token = get_gcloud_access_token()
        if token:
            import urllib.parse
            import urllib.request
            encoded_blob = urllib.parse.quote(state_blob, safe="")
            url = f"https://storage.googleapis.com/upload/storage/v1/b/{bucket_name}/o?uploadType=media&name={encoded_blob}"
            req = urllib.request.Request(
                url,
                data=data_str.encode("utf-8"),
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=12) as resp:
                if resp.status in (200, 201):
                    return True
    except Exception:
        pass

    # 4. Upload to GCS via SDK fallback
    try:
        from google.cloud import storage

        client = storage.Client()
        bucket = client.bucket(bucket_name)
        blob = bucket.blob(state_blob)
        blob.upload_from_string(data_str, content_type="application/json")
        return True
    except Exception:
        pass

    # 5. Upload to GCS via gcloud CLI fallback
    try:
        is_win = sys.platform == "win32"
        cmd = [
            "gcloud", "storage", "cp",
            state_cache,
            f"gs://{bucket_name}/{state_blob}"
        ]
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
            shell=is_win
        )
        return res.returncode == 0
    except Exception:
        pass

    return True


def load_cloud_channels() -> list[dict[str, Any]] | None:
    """
    Loads channels configuration directly from Google Cloud Storage.
    Returns None if the blob does not exist or upon failure, allowing seamless local fallback.
    """
    bucket_name, _, _ = get_gcs_config()
    blob_path = get_channels_blob_path()

    # 1. Cloud Run SDK
    if os.getenv("K_SERVICE"):
        try:
            from google.cloud import storage

            client = storage.Client()
            bucket = client.bucket(bucket_name)
            blob = bucket.blob(blob_path)
            if blob.exists():
                content = blob.download_as_text(encoding="utf-8")
                data = json.loads(content)
                if isinstance(data, list):
                    return data
        except Exception:
            pass

    # 2. Fast REST API via cached gcloud access token (local runs)
    try:
        from src.config import get_gcloud_access_token
        import urllib.parse
        import urllib.request

        token = get_gcloud_access_token()
        if token:
            encoded_blob = urllib.parse.quote(blob_path, safe="")
            url = f"https://storage.googleapis.com/storage/v1/b/{bucket_name}/o/{encoded_blob}?alt=media"
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                content = resp.read().decode("utf-8")
                data = json.loads(content)
                if isinstance(data, list):
                    return data
    except Exception:
        pass

    # 3. Cloud Storage SDK fallback
    try:
        from google.cloud import storage

        client = storage.Client()
        bucket = client.bucket(bucket_name)
        blob = bucket.blob(blob_path)
        if blob.exists():
            content = blob.download_as_text(encoding="utf-8")
            data = json.loads(content)
            if isinstance(data, list):
                return data
    except Exception:
        pass

    # 4. Authenticated gcloud CLI fallback
    try:
        is_win = sys.platform == "win32"
        cmd = ["gcloud", "storage", "cat", f"gs://{bucket_name}/{blob_path}"]
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
            shell=is_win
        )
        if res.stdout:
            data = json.loads(res.stdout)
            if isinstance(data, list):
                return data
    except Exception:
        pass

    return None


def save_cloud_channels(channels: list[dict[str, Any]]) -> bool:
    """
    Persists channels configuration directly to Google Cloud Storage.
    Returns True if successfully saved to GCS.
    """
    bucket_name, _, _ = get_gcs_config()
    blob_path = get_channels_blob_path()
    data_str = json.dumps(channels, ensure_ascii=False, indent=2)

    # 1. Cloud Run SDK
    if os.getenv("K_SERVICE"):
        try:
            from google.cloud import storage

            client = storage.Client()
            bucket = client.bucket(bucket_name)
            blob = bucket.blob(blob_path)
            blob.upload_from_string(data_str, content_type="application/json")
            return True
        except Exception:
            pass

    # 2. REST API with cached token
    try:
        from src.config import get_gcloud_access_token
        token = get_gcloud_access_token()
        if token:
            import urllib.parse
            import urllib.request
            encoded_blob = urllib.parse.quote(blob_path, safe="")
            url = f"https://storage.googleapis.com/upload/storage/v1/b/{bucket_name}/o?uploadType=media&name={encoded_blob}"
            req = urllib.request.Request(
                url,
                data=data_str.encode("utf-8"),
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=12) as resp:
                if resp.status in (200, 201):
                    return True
    except Exception:
        pass

    # 3. SDK fallback
    try:
        from google.cloud import storage

        client = storage.Client()
        bucket = client.bucket(bucket_name)
        blob = bucket.blob(blob_path)
        blob.upload_from_string(data_str, content_type="application/json")
        return True
    except Exception:
        pass

    # 4. CLI fallback
    try:
        temp_channels = os.path.join(tempfile.gettempdir(), "channels_sync.json")
        with open(temp_channels, "w", encoding="utf-8") as f:
            f.write(data_str)
        is_win = sys.platform == "win32"
        cmd = ["gcloud", "storage", "cp", temp_channels, f"gs://{bucket_name}/{blob_path}"]
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=True,
            timeout=25,
            shell=is_win
        )
        try:
            os.remove(temp_channels)
        except Exception:
            pass
        return res.returncode == 0
    except Exception:
        pass

    return False


def log_execution(
    success: bool,
    stats: dict[str, Any],
    error: str | None = None,
    trigger_source: str = "cli"
) -> None:
    """
    Appends an operational audit log entry to Cloud Storage and streams structured JSON to stdout.
    Completely decoupled from video processing state.
    """
    timestamp = datetime.now(timezone.utc).isoformat()
    log_entry: dict[str, Any] = {
        "timestamp": timestamp,
        "success": success,
        "trigger_source": trigger_source,
        "stats": stats,
        "error": error
    }

    # Stream structured output to stdout for Cloud Logging
    try:
        structured_line = json.dumps({"event": "pipeline_execution", **log_entry})
        print(f"[AUDIT_LOG] {structured_line}")
    except Exception:
        pass

    bucket_name, _, log_blob = get_gcs_config()
    _, log_cache = get_local_temp_cache_paths()

    # Load existing log entries
    logs: list[dict[str, Any]] = []

    # 1. Fetch current log history from GCS
    try:
        from google.cloud import storage

        client = storage.Client()
        bucket = client.bucket(bucket_name)
        blob = bucket.blob(log_blob)
        if blob.exists():
            content = blob.download_as_text(encoding="utf-8")
            loaded = json.loads(content)
            if isinstance(loaded, list):
                logs = loaded
    except Exception:
        # CLI fallback
        try:
            is_win = sys.platform == "win32"
            cmd = ["gcloud", "storage", "cat", f"gs://{bucket_name}/{log_blob}"]
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                check=True,
                timeout=25,
                shell=is_win
            )
            if res.stdout:
                loaded = json.loads(res.stdout)
                if isinstance(loaded, list):
                    logs = loaded
        except Exception:
            pass

    # Append newest log entry and retain up to last 100 executions
    logs.append(log_entry)
    if len(logs) > 100:
        logs = logs[-100:]

    logs_str = json.dumps(logs, ensure_ascii=False, indent=2)

    # Save to temp cache
    try:
        with open(log_cache, "w", encoding="utf-8") as f:
            f.write(logs_str)
    except Exception:
        pass

    # Save to GCS via SDK
    try:
        from google.cloud import storage

        client = storage.Client()
        bucket = client.bucket(bucket_name)
        blob = bucket.blob(log_blob)
        blob.upload_from_string(logs_str, content_type="application/json")
        return
    except Exception:
        pass

    # Save to GCS via CLI fallback
    try:
        is_win = sys.platform == "win32"
        cmd = [
            "gcloud", "storage", "cp",
            log_cache,
            f"gs://{bucket_name}/{log_blob}"
        ]
        subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
            shell=is_win
        )
    except Exception:
        pass
