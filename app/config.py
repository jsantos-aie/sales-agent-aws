import os
from urllib.parse import quote_plus

from dotenv import load_dotenv

load_dotenv()

GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")
DB_USER = os.getenv("DB_USER") or "postgres"
DB_PASSWORD = os.getenv("DB_PASSWORD") or ""
DB_HOST = os.getenv("DB_HOST") or "localhost"
DB_PORT = os.getenv("DB_PORT") or "5432"
DB_NAME = os.getenv("DB_NAME") or "postgres"
SUPABASE_ID = (os.getenv("SUPABASE_ID") or "").strip()

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "gemini-embedding-001")
EMBEDDING_DIMS = int(os.getenv("EMBEDDING_DIMS", "768"))

_db_user_full = f"{DB_USER}.{SUPABASE_ID}" if SUPABASE_ID else DB_USER
DATABASE_URL = (
    os.getenv("DATABASE_URL")
    or f"postgresql://{_db_user_full}:{quote_plus(DB_PASSWORD)}@{DB_HOST}:{DB_PORT}/{DB_NAME}"
)

POOL_MIN_SIZE = int(os.getenv("POOL_MIN_SIZE", "1"))
POOL_MAX_SIZE = int(os.getenv("POOL_MAX_SIZE", "10"))

LLM_TIMEOUT_S = int(os.getenv("LLM_TIMEOUT_S", "10"))
LLM_MAX_RETRIES = int(os.getenv("LLM_MAX_RETRIES", "1"))

WHATSAPP_APP_SECRET = os.getenv("WHATSAPP_APP_SECRET", "")
CHAT_TOKEN = os.getenv("CHAT_TOKEN", "")

AWS_REGION = os.getenv("AWS_REGION") or "us-east-1"
SQS_ENDPOINT_URL = os.getenv("SQS_ENDPOINT_URL") or ""
SQS_QUEUE_URL = os.getenv("SQS_QUEUE_URL") or ""
