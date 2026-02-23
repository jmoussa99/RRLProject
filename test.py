import os


# Environment variables loading removed as requested
from azure.ai.inference import ChatCompletionsClient
from azure.ai.inference.models import SystemMessage, UserMessage
from azure.core.credentials import AzureKeyCredential



# Use provided endpoint and key
endpoint = "https://custom-rag-resource.cognitiveservices.azure.com/openai/deployments/gpt-4o"
key = "2XEkd6w3s2G58SrqvI9Vp8vaqrIQq7MpKsXrVAEpN4PChI5lZUmuJQQJ99CAACHYHv6XJ3w3AAAAACOGZHle"
print(f"Endpoint: {endpoint}")
print(f"Key present: {bool(key)}")

try:
    client = ChatCompletionsClient(
        endpoint=endpoint,
        credential=AzureKeyCredential(key),
    )
except Exception as e:
    print(f"Failed to initialize client: {e}")
    exit(1)

# Define agents (System Prompts)
agents = {
    "Agent_A": "You are Agent A. When you receive a message, append ' -> Pong A' to strictly the end of the content and return it. Do not add anything else.",
    "Agent_B": "You are Agent B. When you receive a message, append ' -> Pong B' to strictly the end of the content and return it. Do not add anything else.",
    "Agent_C": "You are Agent C. When you receive a message, append ' -> Pong C' to strictly the end of the content and return it. Do not add anything else.",
    "Agent_D": "You are Agent D. When you receive a message, append ' -> Pong D' to strictly the end of the content and return it. Do not add anything else."
}

current_message = "Ping"
print("-" * 50)
print(f"Starting Chain with: '{current_message}'")
print("-" * 50)

# Workflow: A -> B -> C -> D
for agent_name, prompt in agents.items():
    print(f"Processing: {agent_name}...")
    try:
        response = client.complete(
            messages=[
                SystemMessage(content=prompt),
                UserMessage(content=current_message),
            ],
            max_tokens=100,
            temperature=0.1, # Low temp for deterministic appending
            top_p=1.0,
        )
        
        result = response.choices[0].message.content
        print(f"[{agent_name} Output]: {result}")
        print("-" * 20)
        current_message = result # Pass output to next agent
        
    except Exception as e:
        print(f"Error calling {agent_name}: {e}")
        break

print("-" * 50)
print("Chain Complete.")