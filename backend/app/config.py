from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    app_env: str = "development"
    database_url: str = "postgresql+asyncpg://user:pass@localhost:5432/rag_manuals"
    redis_url: str = "redis://localhost:6379/0"
    qdrant_url: str = "http://localhost:6333"
    qdrant_collection: str = "manual_chunks"
    embedding_model: str = "nomic-ai/nomic-embed-text-v1.5"
    qdrant_vector_size: int = 768
    minio_endpoint: str = "localhost:9000"
    minio_access_key: str = "minioadmin"
    minio_secret_key: str = "minioadmin"
    minio_bucket_images: str = "manual-images"
    minio_bucket_temp: str = "manual-temp"
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model_captioning: str = "qwen/qwen2.5-vl-72b-instruct"
    openrouter_model_generation: str = "openai/gpt-4o"
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "http://localhost:3000"
    nextauth_secret: str = ""
    max_documents_per_user: int = 3
    max_pages_per_document: int = 10
    max_file_size_mb: int = 100
    max_uploads_per_hour: int = 5
    retrieval_top_k: int = 8
    celery_result_db: int = 1
    langfuse_task_error_enabled: bool = True

    class Config:
        env_file = ".env"
        extra = "ignore"


settings = Settings()
