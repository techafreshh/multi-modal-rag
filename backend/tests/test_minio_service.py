from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest
from minio.error import S3Error

from app.services.minio_service import MinIOService


class TestConnect:
    @patch("app.services.minio_service.Minio")
    def test_connect_initializes_client_and_buckets(self, MockMinio):
        mock_client = MagicMock()
        mock_client.bucket_exists.return_value = True
        MockMinio.return_value = mock_client

        service = MinIOService()
        service.connect()

        MockMinio.assert_called_once_with(
            endpoint="localhost:9000",
            access_key="minioadmin",
            secret_key="minioadmin",
            secure=False,
        )
        assert mock_client.bucket_exists.call_count == 2
        assert service._ready is True

    @patch("app.services.minio_service.Minio")
    def test_connect_creates_missing_bucket(self, MockMinio):
        mock_client = MagicMock()
        mock_client.bucket_exists.side_effect = [False, True]
        MockMinio.return_value = mock_client

        service = MinIOService()
        service.connect()

        assert mock_client.make_bucket.call_count == 1
        mock_client.make_bucket.assert_called_once_with("manual-temp")

    @patch("app.services.minio_service.Minio")
    def test_connect_raises_on_s3_error(self, MockMinio):
        mock_response = MagicMock()
        MockMinio.side_effect = S3Error(
            response=mock_response,
            code="AccessDenied",
            message="Access Denied.",
            resource=None,
            request_id=None,
            host_id=None,
        )

        service = MinIOService()
        with pytest.raises(RuntimeError, match="Failed to connect to MinIO"):
            service.connect()


class TestUploadFile:
    @patch("app.services.minio_service.Minio")
    def test_upload_calls_put_object(self, MockMinio):
        mock_client = MagicMock()
        mock_client.bucket_exists.return_value = True
        MockMinio.return_value = mock_client

        service = MinIOService()
        service.connect()

        data = b"test pdf content"
        service.upload_file("manual-temp", "doc123/test.pdf", data, len(data))

        mock_client.put_object.assert_called_once()
        call_kwargs = mock_client.put_object.call_args
        assert call_kwargs.kwargs["bucket_name"] == "manual-temp"
        assert call_kwargs.kwargs["object_name"] == "doc123/test.pdf"
        assert call_kwargs.kwargs["length"] == len(data)


class TestGetPresignedUrl:
    @patch("app.services.minio_service.Minio")
    def test_returns_presigned_url(self, MockMinio):
        mock_client = MagicMock()
        mock_client.bucket_exists.return_value = True
        mock_client.presigned_get_object.return_value = "http://minio:9000/bucket/path?signature=abc"
        MockMinio.return_value = mock_client

        service = MinIOService()
        service.connect()

        url = service.get_presigned_url("manual-images", "doc123/image.png")

        mock_client.presigned_get_object.assert_called_once_with(
            bucket_name="manual-images",
            object_name="doc123/image.png",
            expires=900,
        )
        assert url == "http://minio:9000/bucket/path?signature=abc"


class TestDeleteObjectsByPrefix:
    @patch("app.services.minio_service.Minio")
    def test_deletes_all_objects_under_prefix(self, MockMinio):
        mock_client = MagicMock()
        mock_client.bucket_exists.return_value = True

        obj1 = MagicMock()
        obj1.object_name = "doc123/img1.png"
        obj2 = MagicMock()
        obj2.object_name = "doc123/img2.png"
        mock_client.list_objects.return_value = [obj1, obj2]

        MockMinio.return_value = mock_client

        service = MinIOService()
        service.connect()

        count = service.delete_objects_by_prefix("manual-images", "doc123/")

        assert count == 2
        assert mock_client.remove_object.call_count == 2

    @patch("app.services.minio_service.Minio")
    def test_returns_zero_for_empty_prefix(self, MockMinio):
        mock_client = MagicMock()
        mock_client.bucket_exists.return_value = True
        mock_client.list_objects.return_value = []
        MockMinio.return_value = mock_client

        service = MinIOService()
        service.connect()

        count = service.delete_objects_by_prefix("manual-images", "nonexistent/")

        assert count == 0
        mock_client.remove_object.assert_not_called()


class TestEnsureConnected:
    def test_raises_when_not_ready(self):
        service = MinIOService()
        service._ready = False
        service._client = None
        with pytest.raises(RuntimeError, match="MinIO client not connected"):
            service._ensure_connected()


class TestDisconnect:
    def test_disconnect_clears_state(self):
        service = MinIOService()
        service._client = MagicMock()
        service._ready = True

        service.disconnect()

        assert service._ready is False
        assert service._client is None
