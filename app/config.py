from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "RAG Service"
    database_url: str = ""

    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    aws_region: str = "us-east-1"
    s3_bucket: str = ""

    bedrock_embed_model: str = "amazon.titan-embed-text-v2:0"
    bedrock_chat_model: str = "amazon.nova-lite-v1:0"
    embed_dim: int = 1024

    max_upload_mb: int = 10

    # On-demand ingestion: when cluster + task definition are set, every upload starts a one-off Fargate
    # task (`python -m worker.ingest --doc <id>`). Leave empty locally and run the worker by hand instead.
    ingest_run_cluster: str = ""
    ingest_run_taskdef: str = ""          # task definition family, e.g. "atlas-worker" (latest revision)
    ingest_run_container: str = "worker"  # container name inside that task definition
    ingest_run_subnets: str = ""          # comma-separated subnet ids
    ingest_run_security_groups: str = ""  # comma-separated security group ids
    ingest_run_public_ip: bool = True     # True when the subnets are public (no NAT)

    # "dev" = identity from X-* headers (INSECURE, local only). "cognito" = verified Cognito ID token.
    auth_mode: str = "dev"
    cognito_user_pool_id: str = ""
    cognito_client_id: str = ""
    cognito_region: str = ""  # defaults to aws_region
    # LOCAL TESTING: show the temporary password in the API response instead of emailing the invitee.
    invite_show_password: bool = False
    retrieval_top_k: int = 8
    retrieval_min_score: float = 0.2
    retrieval_diversity_ratio: float = 0.6   # add another document's best chunk if score >= ratio * top score
    retrieval_extra_docs: int = 3            # at most this many extra chunks beyond top_k for that
    generation_temperature: float = 0.0      # answers are factual lookups: no randomness, so results are repeatable
    retrieval_hybrid: bool = True           # also run keyword (full-text) search and fuse it with vector search
    retrieval_kw_min_score: float = 0.08   # a keyword-matched chunk may pass the cutoff if its cosine is >= this
    retrieval_rrf_k: int = 60                # reciprocal-rank-fusion constant
    history_turns: int = 6


settings = Settings()
if not settings.cognito_region:
    settings.cognito_region = settings.aws_region
