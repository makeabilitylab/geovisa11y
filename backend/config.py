# config.py
import os
from dotenv import load_dotenv

# Load environment variables from .env file in project root
load_dotenv(dotenv_path='../.env', override=True)

class Config:
    DEBUG = False
    CORS_ORIGINS = os.getenv('CORS_ORIGINS', 'http://localhost:3000').split(',')
    DATABASE_PATH = 'database/spatial-db.db'
    OPENAI_API_KEY = os.getenv('OPENAI_API_KEY')
    OPENAI_MODEL = os.getenv('OPENAI_MODEL') or 'gpt-6-luna'
    OPENAI_TRANSCRIBE_MODEL = os.getenv('OPENAI_TRANSCRIBE_MODEL') or 'gpt-transcribe'
    # 'classic' is the original chain of model calls, 'interpreter' reads each question once
    QUESTION_PIPELINE = os.getenv('QUESTION_PIPELINE') or 'classic'

class ProductionConfig(Config):
    DEBUG = False

class DevelopmentConfig(Config):
    DEBUG = os.getenv('FLASK_DEBUG', 'false').lower() == 'true'