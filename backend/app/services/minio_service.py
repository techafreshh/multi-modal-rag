from io import BytesIO

from minio import Minio
from minio.error import S3Error

from app.config import settings


class MinIOService:
    def __init__(self) -> None:
        self._client: Minio | None = None
        self._ready: bool = False

    def connect(self) -> None:
        try:
            self._client = Minio(
                endpoint=settings.minio_endpoint,
                access_key=settings.minio_access_key,
                secret_key=settings.minio_secret_key,
                secure=False,
            )
            self._ensure_bucket(settings.minio_bucket_temp)
            self._ensure_bucket(settings.minio_bucket_images)
            self._ready = True
        except S3Error as e:
            raise RuntimeError(f"Failed to connect to MinIO: {e}") from e

    def disconnect(self) -> None:
        self._ready = False
        self._client = None

    def _ensure_connected(self) -> Minio:
        if not self._ready or self._client is None:
            raise RuntimeError("MinIO client not connected")
        return self._client

    def _ensure_bucket(self, bucket_name: str) -> None:
        if not self._client.bucket_exists(bucket_name):
            self._client.make_bucket(bucket_name)

    def upload_file(self, bucket: str, object_path: str, data: bytes, length: int) -> None:
        client = self._ensure_connected()
        client.put_object(
            bucket_name=bucket,
            object_name=object_path,
            data=BytesIO(data),
            length=length,
        )

    def get_presigned_url(self, bucket: str, object_path: str, expires: int = 900) -> str:
        client = self._ensure_connected()
        return client.presigned_get_object(
            bucket_name=bucket,
            object_name=object_path,
            expires=expires,
        )

    def delete_objects_by_prefix(self, bucket: str, prefix: str) -> int:
        client = self._ensure_connected()
        count = 0
        objects = client.list_objects(bucket_name=bucket, prefix=prefix, recursive=True)
        for obj in objects:
            client.remove_object(bucket_name=bucket, object_name=obj.object_name)
            count += 1
        return count

    def delete_object(self, bucket: str, object_path: str) -> None:
        client = self._ensure_connected()
        client.remove_object(bucket_name=bucket, object_name=object_path)


minio_service = MinIOService()
