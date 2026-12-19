"""Cloudflare R2 (S3-Compatible) Storage Client for LucidTrend.

Provides async operations for uploading, downloading, and managing media assets
in Cloudflare R2 buckets. Uses aioboto3 for non-blocking I/O.
"""

import asyncio
import concurrent.futures
import os
import logging
import mimetypes
from typing import Optional, BinaryIO, Tuple
from contextlib import asynccontextmanager
from dataclasses import dataclass

import aioboto3
from botocore.config import Config as BotoConfig
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)


@dataclass
class R2Config:
    """R2 connection configuration from environment variables."""
    endpoint_url: str
    access_key_id: str
    secret_access_key: str
    bucket_name: str
    public_url: str
    enabled: bool = True

    @classmethod
    def from_env(cls) -> "R2Config":
        """Load configuration from environment variables."""
        enabled = os.getenv("R2_ENABLED", "true").lower() == "true"
        url = os.getenv("R2_PUBLIC_URL", "").rstrip("/")
        if url and not url.startswith("http://") and not url.startswith("https://"):
            url = f"https://{url}"
        return cls(
            endpoint_url=os.getenv("R2_ENDPOINT", ""),
            access_key_id=os.getenv("R2_ACCESS_KEY_ID", ""),
            secret_access_key=os.getenv("R2_SECRET_ACCESS_KEY", ""),
            bucket_name=os.getenv("R2_BUCKET_NAME", "newsmacro-media"),
            public_url=url,
            enabled=enabled,
        )

    def is_valid(self) -> bool:
        """Check if all required configuration is present."""
        if not self.enabled:
            return False
        return all([
            self.endpoint_url,
            self.access_key_id,
            self.secret_access_key,
            self.bucket_name,
            self.public_url,
        ])


class R2Client:
    """Async Cloudflare R2 client with connection pooling and singleton pattern."""

    _instance: Optional["R2Client"] = None
    _session: Optional[aioboto3.Session] = None
    _config: Optional[R2Config] = None

    def __new__(cls) -> "R2Client":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if self._config is None:
            self._config = R2Config.from_env()
            self._session = aioboto3.Session()
            logger.info(f"[R2Client] Initialized (enabled={self._config.enabled}, valid={self._config.is_valid()})")

    @property
    def config(self) -> R2Config:
        return self._config

    @property
    def is_available(self) -> bool:
        """Check if R2 client is configured and enabled."""
        return self._config.enabled and self._config.is_valid()

    def _get_client_config(self) -> BotoConfig:
        """Create boto3 config optimized for R2."""
        return BotoConfig(
            retries={"max_attempts": 3, "mode": "adaptive"},
            max_pool_connections=50,
            connect_timeout=30,
            read_timeout=60,
        )

    @asynccontextmanager
    async def _client(self):
        """Async context manager for R2 S3 client."""
        if not self.is_available:
            raise RuntimeError("R2 client not configured. Check environment variables.")

        async with self._session.client(
            "s3",
            endpoint_url=self._config.endpoint_url,
            aws_access_key_id=self._config.access_key_id,
            aws_secret_access_key=self._config.secret_access_key,
            config=self._get_client_config(),
        ) as client:
            yield client

    def _guess_content_type(self, key: str, data: bytes = None) -> str:
        """Guess MIME type from file extension or data signature."""
        # Try from extension first
        mime_type, _ = mimetypes.guess_type(key)
        if mime_type:
            return mime_type

        # Fallback: detect from data signature
        if data:
            if data.startswith(b"\xff\xd8\xff"):
                return "image/jpeg"
            elif data.startswith(b"\x89PNG\r\n\x1a\n"):
                return "image/png"
            elif data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
                return "image/gif"
            elif data.startswith(b"RIFF") and b"WAVE" in data[:12]:
                return "audio/wav"
            elif data.startswith(b"ID3") or data.startswith(b"\xff\xfb") or data.startswith(b"\xff\xf3"):
                return "audio/mpeg"
            elif data.startswith(b"OggS"):
                return "audio/ogg"

        # Default fallbacks by extension
        ext = key.lower().split(".")[-1] if "." in key else ""
        if ext in ("jpg", "jpeg"):
            return "image/jpeg"
        elif ext == "png":
            return "image/png"
        elif ext == "gif":
            return "image/gif"
        elif ext == "webp":
            return "image/webp"
        elif ext == "mp3":
            return "audio/mpeg"
        elif ext in ("m4a", "mp4"):
            return "audio/mp4"
        elif ext == "wav":
            return "audio/wav"
        elif ext == "ogg":
            return "audio/ogg"

        return "application/octet-stream"

    def _build_public_url(self, key: str) -> str:
        """Construct public CDN URL for an object key."""
        return f"{self._config.public_url}/{key}"

    async def upload_bytes(
        self,
        data: bytes,
        key: str,
        content_type: Optional[str] = None,
        metadata: Optional[dict] = None,
        cache_control: str = "public, max-age=31536000, immutable",
    ) -> str:
        """Upload bytes to R2 and return public URL.

        Args:
            data: Binary data to upload
            key: Object key (path in bucket), e.g., "images/post_123.jpg"
            content_type: MIME type (auto-detected if not provided)
            metadata: Optional custom metadata

        Returns:
            Public CDN URL of the uploaded object

        Raises:
            RuntimeError: If R2 is not configured
            Exception: On upload failure
        """
        if not self.is_available:
            raise RuntimeError("R2 client not available. Check configuration.")

        if content_type is None:
            content_type = self._guess_content_type(key, data)

        extra_args = {"ContentType": content_type, "CacheControl": cache_control}
        if metadata:
            extra_args["Metadata"] = metadata

        try:
            async with self._client() as client:
                await client.put_object(
                    Bucket=self._config.bucket_name,
                    Key=key,
                    Body=data,
                    **extra_args,
                )

            public_url = self._build_public_url(key)
            logger.info(f"[R2Client] Uploaded {len(data)} bytes to {key} ({content_type}) -> {public_url}")
            return public_url

        except Exception as e:
            logger.error(f"[R2Client] Upload failed for {key}: {e}")
            raise

    async def upload_fileobj(
        self,
        fileobj: BinaryIO,
        key: str,
        content_type: Optional[str] = None,
        metadata: Optional[dict] = None,
        cache_control: str = "public, max-age=31536000, immutable",
    ) -> str:
        """Upload a file-like object to R2 and return public URL."""
        if not self.is_available:
            raise RuntimeError("R2 client not available. Check configuration.")

        if content_type is None:
            content_type = self._guess_content_type(key)

        extra_args = {"ContentType": content_type, "CacheControl": cache_control}
        if metadata:
            extra_args["Metadata"] = metadata

        try:
            async with self._client() as client:
                await client.upload_fileobj(
                    Fileobj=fileobj,
                    Bucket=self._config.bucket_name,
                    Key=key,
                    ExtraArgs=extra_args,
                )

            public_url = self._build_public_url(key)
            logger.info(f"[R2Client] Uploaded fileobj to {key} ({content_type}) -> {public_url}")
            return public_url

        except Exception as e:
            logger.error(f"[R2Client] Upload fileobj failed for {key}: {e}")
            raise

    async def delete_object(self, key: str) -> bool:
        """Delete an object from R2.

        Args:
            key: Object key to delete

        Returns:
            True if deleted, False if not found
        """
        if not self.is_available:
            raise RuntimeError("R2 client not available. Check configuration.")

        try:
            async with self._client() as client:
                await client.delete_object(
                    Bucket=self._config.bucket_name,
                    Key=key,
                )
            logger.info(f"[R2Client] Deleted object: {key}")
            return True
        except Exception as e:
            logger.error(f"[R2Client] Delete failed for {key}: {e}")
            return False

    async def delete_objects(self, keys: list[str]) -> dict:
        """Delete multiple objects from R2 in batches of up to 1000 keys."""
        if not self.is_available:
            raise RuntimeError("R2 client not available. Check configuration.")

        if not keys:
            return {"deleted": 0, "errors": 0}

        total_deleted = 0
        total_errors = 0
        try:
            async with self._client() as client:
                for i in range(0, len(keys), 1000):
                    batch = keys[i : i + 1000]
                    response = await client.delete_objects(
                        Bucket=self._config.bucket_name,
                        Delete={"Objects": [{"Key": k} for k in batch]},
                    )
                    total_deleted += len(response.get("Deleted", []))
                    total_errors += len(response.get("Errors", []))

            logger.info(f"[R2Client] Batch delete: {total_deleted} deleted, {total_errors} errors")
            return {"deleted": total_deleted, "errors": total_errors}

        except Exception as e:
            logger.error(f"[R2Client] Batch delete failed: {e}")
            return {"deleted": total_deleted, "errors": len(keys) - total_deleted}

    async def generate_presigned_url(
        self,
        key: str,
        expiration: int = 3600,
        method: str = "get_object",
    ) -> str:
        """Generate a presigned URL for temporary access.

        Args:
            key: Object key
            expiration: URL validity in seconds (default 1 hour)
            method: S3 operation ("get_object" or "put_object")

        Returns:
            Presigned URL string
        """
        if not self.is_available:
            raise RuntimeError("R2 client not available. Check configuration.")

        try:
            async with self._client() as client:
                url = await client.generate_presigned_url(
                    ClientMethod=method,
                    Params={"Bucket": self._config.bucket_name, "Key": key},
                    ExpiresIn=expiration,
                )
            return url
        except Exception as e:
            logger.error(f"[R2Client] Presigned URL generation failed for {key}: {e}")
            raise

    async def download_bytes(self, key: str) -> Optional[bytes]:
        """Download object bytes from R2, returning None if not found."""
        if not self.is_available:
            return None
        try:
            async with self._client() as client:
                resp = await client.get_object(Bucket=self._config.bucket_name, Key=key)
                async with resp["Body"] as stream:
                    return await stream.read()
        except Exception:
            return None

    @staticmethod
    def _run_sync(coro):
        """Run an async R2 coroutine safely from synchronous code."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop and loop.is_running():
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(asyncio.run, coro).result(timeout=25)
        return asyncio.run(coro)

    def download_bytes_sync(self, key: str) -> Optional[bytes]:
        """Synchronous wrapper around download_bytes."""
        return self._run_sync(self.download_bytes(key))

    def upload_bytes_sync(
        self,
        data: bytes,
        key: str,
        content_type: Optional[str] = None,
        cache_control: str = "public, max-age=31536000, immutable",
    ) -> str:
        """Synchronous wrapper around upload_bytes."""
        return self._run_sync(
            self.upload_bytes(data, key, content_type=content_type, cache_control=cache_control)
        )

    async def object_exists(self, key: str) -> bool:
        """Check if an object exists in R2."""
        if not self.is_available:
            return False

        try:
            async with self._client() as client:
                await client.head_object(Bucket=self._config.bucket_name, Key=key)
            return True
        except Exception:
            return False

    async def list_objects(self, prefix: str = "", max_keys: Optional[int] = None) -> list[str]:
        """List object keys with a given prefix."""
        if not self.is_available:
            return []

        keys = []
        try:
            async with self._client() as client:
                paginator = client.get_paginator("list_objects_v2")
                paginate_kwargs = {"Bucket": self._config.bucket_name, "Prefix": prefix}
                if max_keys is not None:
                    paginate_kwargs["PaginationConfig"] = {"MaxItems": max_keys}
                async for page in paginator.paginate(**paginate_kwargs):
                    for obj in page.get("Contents", []):
                        keys.append(obj["Key"])
        except Exception as e:
            logger.error(f"[R2Client] List objects failed for prefix {prefix}: {e}")

        return keys


# Convenience functions for common key patterns
def image_key(post_id: str, ext: str = "jpg") -> str:
    """Generate R2 key for article image."""
    return f"images/{post_id}.{ext}"


def thumbnail_key(post_id: str, ext: str = "jpg") -> str:
    """Generate R2 key for article thumbnail (aliases to image_key to consolidate R2 storage)."""
    return image_key(post_id, ext)


def audio_key(post_id: str, ext: str = "m4a") -> str:
    """Generate R2 key for article audio."""
    return f"audio/{post_id}.{ext}"


def shorts_image_key(short_id: str, ext: str = "jpg") -> str:
    """Generate R2 key for shorts image."""
    return f"shorts/images/{short_id}.{ext}"


def post_asset_keys(post_id: str) -> list[str]:
    """Return all R2 object keys associated with a post ID."""
    return [
        f"images/{post_id}.jpg",
        f"images/{post_id}.webp",
        f"images/{post_id}_shorts.jpg",
        f"images/{post_id}-ig.jpg",
        f"audio/{post_id}.m4a",
    ]


def short_asset_keys(short_id: str) -> list[str]:
    """Return all R2 object keys associated with a short ID."""
    return [
        f"shorts/images/{short_id}.jpg",
        f"shorts/images/{short_id}.webp",
        f"shorts/images/{short_id}_shorts.jpg",
    ]


# Global singleton instance getter
def get_r2_client() -> R2Client:
    """Get the global R2 client instance."""
    return R2Client()