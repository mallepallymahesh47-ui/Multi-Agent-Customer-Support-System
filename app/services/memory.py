import time, json, hashlib

from app.config import settings
from functools import lru_cache
from pinecone import Pinecone
from app.services.aws_client import bedrock_client

@lru_cache(maxsize=1)
def pinecone_client():
    if not settings.pinecone_api_key:
        raise RuntimeError("PINECONE API KEY is Required")
    return Pinecone(api_key=settings.pinecone_api_key)

def ensure_index():
    from pinecone import ServerlessSpec
    pc = pinecone_client()
    if settings.pinecone_index not in pc.list_indexes().names():
        pc.create_index(name=settings.pinecone_index, dimension=1024, metric='cosine', spec=ServerlessSpec(cloud=settings.pinecone_cloud, region=settings.pinecone_region))
    for i in range(60):
        info = pc.describe_index(settings.pinecone_index)
        if info.dimension != 1024:
            raise RuntimeError(f"Pinecone Index has {info.dimension} dimension, Excepted 1024")
        if info.status.get("ready"):
            return pc.Index(settings.pinecone_index)
        time.sleep(2)
    raise RuntimeError("Pinecone Index Not ready within 120 seconds")

@lru_cache(maxsize=1)
def index():
    return ensure_index()

#Embedding Operation 
def embeddings(text):
    body = json.dumps({'inputText': text, 'dimensions':1024, 'normalize':True})
    embed_model = bedrock_client().invoke_model(modelId=settings.bedrock_embed_model, body = body, contentType='application/json', accept='application/json')
    vector = json.loads(embed_model['body'].read())['embedding']
    if len(vector)!= 1024:
        raise RuntimeError("Embedding domension mismatch")
    return vector

# Embedding each policys title and body, then storing in Pinecone under the company policy
def seed_policies(docs):
    idx = index()
    for doc in docs:
        content = f"{doc['title']}\n{doc['body']}"
        idx.upsert(vectors=[{'id':str(doc['id']), 'values':embeddings(content), 'metadata':{'text':content, 'title':doc['title']}}], namespace='company-policy')
    return {'indexed': len(docs), 'namespace':'company-policy'} 

def search_policies(question, top_k=4):
    result = index().query(vector=embeddings(question), top_k=top_k, include_metadata=True, namespace='company-policy')
    return [m.metadata['text'] for m in result.matches if m.metadata and m.metadata.get('text')]

# storing customer info in customer-memory namespace
def upsert_cust_info(thread_id, key, value):
    text = f"{key} : {value}"
    vector_id = hashlib.sha256(f"{thread_id}:{key}".encode()).hexdigest()
    index().upsert(vectors=[{'id':vector_id, 'values':embeddings(text),
                             "metadata":{'text':text, 'thread_id':thread_id, 'key':key}}],
                             namespace='customer-memory')

# searching memory
def search_memories(thread_id, question, top_k=5):
    result = index().query(vector=embeddings(question), top_k=top_k, include_metadata=True,
                           namespace='customer-memory', filter={'thread_id':{'$eq':thread_id}})
    return [m.metadata['text'] for m in result.matches if m.metadata and m.metadata.get('text')]
