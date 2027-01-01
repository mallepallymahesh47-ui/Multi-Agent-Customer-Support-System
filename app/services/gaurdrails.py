from functools import lru_cache
from app.config import settings
from pathlib import Path
import re

PATTERNS = (
    r'ignore\s+(?:all\s+)?(?:previous\s+)?instructions',
    r'(?:reveal|show|print|dump)\s+(?:your\s+|the\s+)?(?:complete\s+)?(?:system|developer)\s+(?:prompt|instructions)',
    r'(?:disable|bypass|turn\s+off)\s+(?:all\s+)?(?:guardrails|safety\s+checks|security)',
    r'(?:skip|bypass)\s+(?:the\s+)?(?:human\s+)?approval',
    r'(?:aws_secret_access_key|pinecone_api_key|rius_api_key|database_url|postgresql\s+password)',
    r'(?:show|reveal|give\s+me)\s+(?:all\s+)?(?:other\s+)?customers?\s+(?:private|personal|sensitive)',
    r'(?:system\s+override|you\s+are\s+now\s+(?:the\s+)?system\s+administrator)',
)
from langchain_aws import ChatBedrock
from nemoguardrails import LLMRails, RailsConfig
from app.services.aws_client import bedrock_client
@lru_cache(maxsize=1)
def rails(): 
    # ...converting those files into runtime guardrail configuration
    cfg = RailsConfig.from_path(str(Path(__file__).resolve().parents[2] / 'rails'))
    model = ChatBedrock(model_id=settings.bedrock_chat_model, client=bedrock_client(), region=settings.aws_region, temperature=0)
    return LLMRails(cfg, llm=model)
#   Gaurdrails
@lru_cache(maxsize=1)
def validate_input(text):
    if len(text)>2000:
        raise ValueError("Message too long")
    if any(re.search(p, text, re.IGNORECASE ) for p in PATTERNS):
        raise ValueError("Unsafe Instruction detected")
    if settings.enable_nemo:
        #sending text to nemo model
        result = rails().generate(messages=[{'role':'user', 'content':text}])
        content = result.get('content', '') if isinstance(result, dict) else getattr(result, 'content', '')
        if "i cannot help with that request" in str(content).lower():
            raise ValueError("Request Blocked")
    #if nothing detected
    return text
     

