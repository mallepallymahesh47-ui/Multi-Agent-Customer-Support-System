from app.config import settings
from langchain_aws import ChatBedrock
from app.services.aws_client import bedrock_client

from langchain_core.messages import HumanMessage, SystemMessage
from functools import lru_cache

# lru Saves it in memory
@lru_cache(maxsize=1)
def llm_model():
    return ChatBedrock(model_id=settings.bedrock_chat_model, region=settings.aws_region, client=bedrock_client(), temperature=0 )

def response(user, system):
    output = llm_model().invoke([SystemMessage(content=system), HumanMessage(content=user)])
    if isinstance(output, str):
        return output
    if isinstance(output, list):
        return ' '.join(x.get('text', '') for x in output if isinstance(x, dict)).strip()
    return str(output)