import os
from dotenv import load_dotenv

# Add references
from azure.ai.agents import AgentsClient
from azure.ai.agents.models import ConnectedAgentTool, MessageRole, ListSortOrder, ToolSet, FunctionTool
from azure.identity import DefaultAzureCredential
from azure.ai.agents import tool  # <-- decorator for discoverable function tools


# Clear the console
os.system('cls' if os.name=='nt' else 'clear')

# Load environment variables from .env file
load_dotenv()
project_endpoint = os.getenv("PROJECT_ENDPOINT")
model_deployment = os.getenv("MODEL_DEPLOYMENT_NAME")
#open_ai_endpoint = os.getenv("OPEN_AI_ENDPOINT")
#open_ai_key = os.getenv("OPEN_AI_KEY")
chat_model = os.getenv("CHAT_MODEL")
embedding_model = os.getenv("EMBEDDING_MODEL")
search_url = os.getenv("SEARCH_ENDPOINT")
search_key = os.getenv("SEARCH_KEY")
index_name = os.getenv("INDEX_NAME")
SEARCH_API_VER = '2023-11-01'
#api_key = os.environ["AZURE_AI_API_KEY"]   # your key

# Connect to the agents client
agents_client = AgentsClient(
    endpoint=project_endpoint,  
    credential=DefaultAzureCredential(
        exclude_environment_credential=True, 
        exclude_managed_identity_credential=True

    )
)


# ------------------------------------------------------------------------
# FunctionTool: Azure AI Search query + parse to citations
# ------------------------------------------------------------------------
#def ai_search(query: str, top_k: int = 5, use_semantic: bool = False):
    """
    Calls Azure AI Search REST API and returns parsed citations:
      {"query": str, "citations": [{"title":..., "snippet":..., "uri":..., "score":...}, ...]}
    """
    if not (search_url and search_key and index_name):
        return {"error": "SEARCH_ENDPOINT / SEARCH_KEY / INDEX_NAME env not set"}

    url = f"{search_url}/indexes/{index_name}/docs/search?api-version={SEARCH_API_VER}"
    headers = {"Content-Type": "application/json", "api-key": search_key}

    body = {"search": query, "top": top_k}
    if use_semantic:
        body["queryType"] = "semantic"
        body["semanticConfiguration"] = "default"

    resp = requests.post(url, headers=headers, json=body, timeout=30)
    if resp.status_code != 200:
        return {"error": f"Search failed: {resp.status_code}", "details": resp.text}

    items = resp.json().get("value", [])
    citations = []
    for r in items:
        # Try common field names; adjust to your index schema
        title = r.get("title") or r.get("document_title") or r.get("name") or "Untitled"
        text  = r.get("body")  or r.get("content") or r.get("chunk") or r.get("text") or ""
        uri   = r.get("source_uri") or r.get("url") or r.get("link") or ""
        score = r.get("@search.score")

        snippet = (text[:400] + "…") if len(text) > 400 else text
        citations.append({"title": title, "snippet": snippet, "uri": uri, "score": score})

    return {"query": query, "citations": citations}

#search_tool = FunctionTool(
    function=ai_search,
    description="Query Azure AI Search and return citations (title, snippet, uri, score)."
)


with agents_client:

    # Extract clauses from raw legal text (the LLM proposes a structured set of clauses)
    clause_extractor_name = "clause_extractor_group11"
    clause_extractor_instructions = """   
        You extract key clauses from a legal document and return them in a compact list.
        Use clause types such as: Indemnity, Liability, Termination, Data Protection,
        Confidentiality, IP, Payment. Respond as short bullet points per clause."""
    clause_extractor_agent = agents_client.create_agent(
    model=model_deployment,
    name=clause_extractor_name,
    instructions=clause_extractor_instructions
    )


    # Compliance checker uses the function tool for deterministic flags; the LLM formats and explains
    compliance_checker_name = "compliance_checker_group11"
    compliance_checker_instructions = """      
        You review the extracted clauses and flag compliance issues with brief rationales.
        Focus on: unlimited indemnity, missing DPA, weak liability caps, unilateral termination,
        confidentiality gaps, IP ownership ambiguity, payment risk. Keep output concise.
        """
    compliance_checker_agent = agents_client.create_agent(
    model=model_deployment,
    name=compliance_checker_name,
    instructions=compliance_checker_instructions
    )

    # RAG Summarizer grounds the output with citations from Azure AI Search
    rag_summarizer_name = "rag_summarizer_agent_chai"
    rag_summarizer_instructions = """
    You produce a grounded summary and include citations (titles/links) for each factual statement.
    If citations are not available, say 'No citation available' next to that point.
    Keep the summary brief, organized by clause type.
    """
    rag_summarizer_agent = agents_client.create_agent(
    model=model_deployment,
    name=rag_summarizer_name,
    instructions=rag_summarizer_instructions,
    tools=[search_tool.definitions[0]]  # <-- attach the search tool to this agent
    )


    # Create connected agent tools for the support agents
    
# --- Tools (RAG & telemetry) ---
    #rag_tool = Tool(
    #name="ai_search_rag",
    #description="Retrieve and cite content from Azure AI Search",
#)



    clause_extractor_tool = ConnectedAgentTool(
    id=clause_extractor_agent.id, 
    name=clause_extractor_name, 
    description="Extract key clauses from the document"
    )
    compliance_checker_tool = ConnectedAgentTool(
    id=compliance_checker_agent.id, 
    name=compliance_checker_name, 
    description="Flag compliance issues and risks"
    )
    rag_summarizer_tool = ConnectedAgentTool(
    id=rag_summarizer_agent.id, 
    name=rag_summarizer_name, 
    description="Provide grounded summary with citations"
    )

    

   # 4) Triage/Orchestrator Agent — uses the connected tools only
    triage_agent_name = "triage-agent_chai"
    triage_agent_instructions = """
    Review the provided legal document. Use the connected tools in this order:
    1) Extractor tool to identify clauses.
    2) Compliance tool to flag issues on those clauses.
    3) RAG tool to produce a grounded summary with citations.
    Return a short, structured output:
    - Clauses (bulleted)
    - Compliance Issues (bulleted with severity words: High/Medium/Low)
    - Grounded Summary (bulleted with citations)
    Keep everything concise.
    """
    triage_agent = agents_client.create_agent(
    model=model_deployment,
    name=triage_agent_name,
    instructions=triage_agent_instructions,
    tools=[
    clause_extractor_tool.definitions[0],
    compliance_checker_tool.definitions[0],
     rag_summarizer_tool.definitions[0]
    ]
    )

    

    # Use the agents to triage a support issue
    print("Creating agent thread.")
    thread = agents_client.threads.create() 
    # Create the legal assistant prompt
    prompt = input("\nHow can I help you today?: ")
    # Send a prompt to the agent
    message = agents_client.messages.create(
    thread_id=thread.id,
    role=MessageRole.USER,
    content=prompt,
    ) 
    # Run the thread usng the primary agent
    print("\nProcessing agent thread. Please wait.")
    run = agents_client.runs.create_and_process(thread_id=thread.id, 
    agent_id=triage_agent.id)
    
    if run.status == "failed":
        print(f"Run failed: {run.last_error}")
    # Fetch and display messages
    messages = agents_client.messages.list(thread_id=thread.id, 
    order=ListSortOrder.ASCENDING)
    for message in messages:
        if message.text_messages:
            last_msg = message.text_messages[-1]
            print(f"{message.role}:\n{last_msg.text.value}\n")


    # Clean up

