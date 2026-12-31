from app.services.llm import response

output = response(
    "You are a helpful assistant.",
    "Who will win the 2027 ODI World Cup based on current team form? Answer briefly."  
)
print(output)