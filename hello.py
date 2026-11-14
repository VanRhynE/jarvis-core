from langchain_ollama import ChatOllama

llm = ChatOllama(model="qwen3:8b", reasoning=False)

reply = llm.invoke("In two sentences, what is a multi-agent system?")
print(reply.content)