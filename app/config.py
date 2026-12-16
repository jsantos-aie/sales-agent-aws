import os
from urllib.parse import quote_plus
from dotenv import load_dotenv
load_dotenv()

GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")
DB_USER = os.getenv("DB_USER")
DB_PASSWORD = os.getenv("DB_PASSWORD")
DB_HOST = os.getenv("DB_HOST")
DB_PORT = os.getenv("DB_PORT")
DB_NAME = os.getenv("DB_NAME")
SUPABASE_ID = os.getenv("SUPABASE_ID")
GEMINI_MODEL = "gemini-2.5-flash"


DATABASE_URL = f"postgresql://{DB_USER}.{SUPABASE_ID}:{quote_plus(DB_PASSWORD)}@{DB_HOST}:{DB_PORT}/{DB_NAME}"


POOL_MIN_SIZE = 1
POOL_MAX_SIZE = 10

LLM_TIMEOUT_S = int(os.getenv("LLM_TIMEOUT_S", "10"))
LLM_MAX_RETRIES = int(os.getenv("LLM_MAX_RETRIES", "1"))


WHATSAPP_APP_SECRET = os.getenv("WHATSAPP_APP_SECRET", "")
CHAT_TOKEN = os.getenv("CHAT_TOKEN", "")